"""SQLite receipt inbox + product mirror; isolated synthetic runs only."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
from pathlib import Path
import hashlib
import json
import sqlite3
from typing import Any

from .scenarios import Step
from .wire import ContractError, KeyRing, MAX_BODY, parse_snapshot, verify_signature

MAX_ATTEMPTS = 80
SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
 provider TEXT NOT NULL, tenant TEXT NOT NULL, delivery_id TEXT NOT NULL,
 event_id TEXT, topic TEXT NOT NULL, product_id TEXT NOT NULL,
 body_sha256 TEXT NOT NULL, disposition TEXT NOT NULL,
 PRIMARY KEY(provider,tenant,delivery_id)
);
CREATE TABLE IF NOT EXISTS mirror (
 provider TEXT NOT NULL, tenant TEXT NOT NULL, product_id TEXT NOT NULL,
 source_time TEXT NOT NULL, title TEXT, status TEXT,
 state TEXT NOT NULL CHECK(state IN ('active','conflict')),
 CHECK((state='active' AND title IS NOT NULL AND status IS NOT NULL) OR
       (state='conflict' AND title IS NULL AND status IS NULL)),
 PRIMARY KEY(provider,tenant,product_id)
);
CREATE TABLE IF NOT EXISTS reviews (
 provider TEXT NOT NULL, tenant TEXT NOT NULL, product_id TEXT NOT NULL,
 delivery_id TEXT NOT NULL, reason TEXT NOT NULL,
 PRIMARY KEY(provider,tenant,delivery_id)
);
CREATE TABLE IF NOT EXISTS attempts (
 id INTEGER PRIMARY KEY, attempt_key TEXT NOT NULL UNIQUE,
 receipt TEXT NOT NULL
);
"""


class Store:
    """Path is assigned by the lab's private temporary directory, never HTTP input."""
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.executescript(SCHEMA)

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @staticmethod
    def mirror_rows(conn):
        return [dict(x) for x in conn.execute(
            "SELECT provider,tenant,product_id,source_time,title,status,state FROM mirror ORDER BY provider,tenant,product_id")]

    @staticmethod
    def review_rows(conn):
        return [dict(x) for x in conn.execute(
            "SELECT provider,tenant,product_id,reason,delivery_id FROM reviews ORDER BY provider,tenant,product_id,delivery_id")]

    @staticmethod
    def claims_count(conn):
        return conn.execute("SELECT count(*) FROM claims").fetchone()[0]

    def snapshot(self):
        with closing(self.connect()) as conn:
            conn.execute("BEGIN")
            try:
                timeline=[json.loads(x[0]) for x in conn.execute("SELECT receipt FROM attempts ORDER BY id")]
                mirror=self.mirror_rows(conn)
                reviews=self.review_rows(conn)
                claims=self.claims_count(conn)
                distinct=conn.execute(
                    "SELECT count(*) FROM (SELECT provider,tenant,delivery_id FROM claims GROUP BY provider,tenant,delivery_id)").fetchone()[0]
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return timeline,mirror,reviews,claims,distinct

    def attempt(self, attempt_key):
        with closing(self.connect()) as conn:
            row=conn.execute("SELECT receipt FROM attempts WHERE attempt_key=?",(attempt_key,)).fetchone()
        return json.loads(row[0]) if row else None

    def record(self, attempt_key, step, signature, outcome, committed, http_status, detail, mode):
        # This diagnostic receipt is distinct from the atomic business commit.
        # If a process died here, the claim/mirror would still be durable; the
        # attempt log itself is not a production inbox or guaranteed audit sink.
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                ordinal=conn.execute("SELECT coalesce(max(id),0)+1 FROM attempts").fetchone()[0]
                if ordinal>MAX_ATTEMPTS:
                    raise ValueError("Attempt cap reached.")
                out={
                    "id":ordinal,"ordinal":ordinal,"step_id":step.id,"label":step.label,
                    **{k:v for k,v in step.public().items() if k in (
                        "provider","tenant","topic","delivery_id","event_id","product_id","source_time")},
                    "mode":mode,"signature":signature,"http_status":http_status,
                    "outcome":outcome,"committed":committed,"detail":detail,
                    "claims_after":self.claims_count(conn),"mirror_after":self.mirror_rows(conn),
                }
                conn.execute("INSERT INTO attempts(id,attempt_key,receipt) VALUES(?,?,?)",
                             (ordinal,attempt_key,json.dumps(out,ensure_ascii=False,separators=(",",":"))))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return out

    @staticmethod
    def _moment(value):
        return datetime.fromisoformat(value.replace("Z","+00:00"))

    def apply(self, step, snap, raw, fault):
        # No side effects leave the local database. New connection per attempt:
        # retries really inspect durable state, not a process-local seen-ID set.
        h=hashlib.sha256(raw).hexdigest()
        key=(step.provider,step.tenant,step.delivery_id)
        resource=(step.provider,step.tenant,snap.product_id)
        conn=self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            prior=conn.execute(
                "SELECT body_sha256,event_id,topic,product_id FROM claims WHERE provider=? AND tenant=? AND delivery_id=?",key).fetchone()
            if prior:
                if (prior["body_sha256"],prior["event_id"],prior["topic"],prior["product_id"])!=(h,step.event_id,step.topic,snap.product_id):
                    conn.execute("ROLLBACK")
                    return "collision",False,409,"Verified delivery ID already belongs to different body or fixture metadata. No new claim or mirror mutation."
                conn.execute("COMMIT")
                if fault=="lost_ack":
                    return "ack_lost",True,None,"Existing durable claim confirmed (duplicate); the loopback connection will close without acknowledging it."
                return "duplicate",True,200,"Existing durable claim found. This delivery has no new product effect."
            if snap.is_delete:
                outcome="reconcile_required"
                detail="No reliable source version is present in the signed deletion body. A reconciliation item is stored; the mirror is not deleted."
                conn.execute("INSERT INTO reviews(provider,tenant,product_id,delivery_id,reason) VALUES(?,?,?,?,?)",
                             (*resource,step.delivery_id,"versionless_delete"))
            else:
                row=conn.execute(
                    "SELECT source_time,title,status,state FROM mirror WHERE provider=? AND tenant=? AND product_id=?",resource).fetchone()
                newer=row is None or self._moment(snap.time)>self._moment(row["source_time"])
                older=row is not None and self._moment(snap.time)<self._moment(row["source_time"])
                if newer:
                    outcome="applied"
                    detail="Newer signed product snapshot selected. The mirror and delivery claim will commit together."
                    conn.execute("""INSERT INTO mirror(provider,tenant,product_id,source_time,title,status,state)
                        VALUES(?,?,?,?,?,?, 'active')
                        ON CONFLICT(provider,tenant,product_id) DO UPDATE SET
                            source_time=excluded.source_time,title=excluded.title,status=excluded.status,state='active'""",
                                 (*resource,snap.time,snap.title,snap.status))
                elif older:
                    outcome="stale"
                    detail="Source timestamp is older than the durable mirror. Claim this delivery without regressing the product."
                elif row["state"]=="active" and (row["title"],row["status"])==(snap.title,snap.status):
                    outcome="equal"
                    detail="Distinct delivery, same source time and mirrored fields. Claim it without a second product change."
                else:
                    outcome="conflict"
                    detail="Different signed snapshots share the same source time. Clear the effective product value and hold an ambiguous conflict."
                    conn.execute("UPDATE mirror SET title=NULL,status=NULL,state='conflict' WHERE provider=? AND tenant=? AND product_id=?",resource)
            conn.execute("""INSERT INTO claims(provider,tenant,delivery_id,event_id,topic,product_id,body_sha256,disposition)
                         VALUES(?,?,?,?,?,?,?,?)""",(*key,step.event_id,step.topic,snap.product_id,h,outcome))
            if fault=="rollback":
                conn.execute("ROLLBACK")
                return "rolled_back",False,503,"Injected failure after SQLite writes, before COMMIT. The claim and any mirror/review mutation were rolled back."
            conn.execute("COMMIT")
            if fault=="lost_ack":
                return "ack_lost",True,None,"Claim and local effect committed. The actual loopback connection will close without an HTTP response."
            return outcome,True,200,detail
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def receive(store: Store, ring: KeyRing, step: Step, headers: dict, raw: bytes,
            attempt_key: str, mode="normal"):
    if mode not in ("normal","retry"):
        raise ValueError("Unsupported synthetic mode.")
    if not isinstance(raw,bytes) or len(raw)>MAX_BODY:
        raise ValueError("Synthetic body exceeds limit.")
    headers={k.lower():v for k,v in headers.items()}
    verified=verify_signature(raw,headers,step,ring)
    if verified not in ("current","previous"):
        return store.record(attempt_key,step,verified,"rejected_signature",False,401,
                            "Raw-byte HMAC is invalid or malformed. The JSON is not processed and no claim is created.",mode)
    try:
        snap=parse_snapshot(raw,headers,step)
    except ContractError:
        return store.record(attempt_key,step,verified,"rejected_contract",False,400,
                            "HMAC matched, but the signed product fixture or bound route metadata was invalid. No claim is created.",mode)
    fault="none" if mode=="retry" else step.fault
    outcome,committed,http_status,detail=store.apply(step,snap,raw,fault)
    return store.record(attempt_key,step,verified,outcome,committed,http_status,detail,mode)
