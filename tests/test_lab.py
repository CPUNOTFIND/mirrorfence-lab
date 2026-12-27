"""Real SQLite, HTTP and process-isolation tests with only fictional product fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4
import base64
import http.client
import json
import socket
import subprocess
import sys
import unittest

from mirrorfence.lab import Lab,LabError,Run
from mirrorfence.scenarios import SCENARIOS,sp,wc,T1,T2,T3,mirror
from mirrorfence.server import Server
from mirrorfence.store import Store,receive
from mirrorfence.wire import KeyRing,make_wire,hmac_text,signature_header

ROOT=Path(__file__).resolve().parents[1]


def applied(store,ring,step,*,mode="normal"):
    hdr,raw=make_wire(step,ring)
    return receive(store,ring,step,hdr,raw,uuid4().hex,mode)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(prefix="mirrorfence-test-")
        self.path=Path(self.tmp.name)/"test.sqlite3"
        self.store=Store(self.path)
        self.ring=KeyRing()

    def tearDown(self):
        self.tmp.cleanup()

    def check_state(self,claims,mirror_count,reviews=0):
        _,mir,rev,n,distinct=self.store.snapshot()
        self.assertEqual((n,distinct,len(mir),len(rev)),(claims,claims,mirror_count,reviews))
        return mir

    def test_signed_raw_bytes_before_parse(self):
        scenario=SCENARIOS["raw-hmac"]
        for step,expected in zip(scenario.steps,("rejected_signature","rejected_signature","rejected_contract","applied")):
            r=applied(self.store,self.ring,step)
            self.assertEqual(r["outcome"],expected)
            self.assertEqual(r["committed"],expected=="applied")
        self.check_state(1,1)

    def test_body_hmac_does_not_authenticate_metadata(self):
        st=sp("headers","Header binding")
        hdr,raw=make_wire(st,self.ring)
        hdr["X-Shopify-Shop-Domain"]="other.invalid"
        r=receive(self.store,self.ring,st,hdr,raw,uuid4().hex)
        self.assertEqual(r["signature"],"current")
        self.assertEqual(r["outcome"],"rejected_contract")
        self.check_state(0,0)

    def test_cross_tenant_key_does_not_verify(self):
        a=sp("north-key","North",tenant="north")
        b=replace(a,id="south",tenant="south")
        hdr,raw=make_wire(a,self.ring)
        r=receive(self.store,self.ring,b,hdr,raw,uuid4().hex)
        self.assertEqual(r["outcome"],"rejected_signature")
        self.check_state(0,0)
        self.assertEqual(applied(self.store,self.ring,b)["outcome"],"applied")
        self.assertEqual(applied(self.store,self.ring,a)["outcome"],"applied")
        self.check_state(2,2)

    def test_woo_actual_signature_header_and_duplicate_same_body(self):
        st=wc("woo","Woo fixture")
        hdr,raw=make_wire(st,self.ring)
        self.assertIn("X-WC-Webhook-Signature",hdr)
        self.assertNotIn("X-Shopify-Hmac-Sha256",hdr)
        self.assertIn("date_modified_gmt",json.loads(raw))
        self.assertEqual(applied(self.store,self.ring,st)["outcome"],"applied")
        self.assertEqual(applied(self.store,self.ring,st)["outcome"],"duplicate")
        self.check_state(1,1)

    def test_rotation_current_previous_and_unknown_key(self):
        st=sp("rotation","Previous",signature="previous")
        self.assertEqual(applied(self.store,self.ring,st)["signature"],"previous")
        r=applied(self.store,self.ring,replace(st,signature="current"))
        self.assertEqual((r["outcome"],r["signature"]),("duplicate","current"))
        hdr,raw=make_wire(st,self.ring)
        hdr[signature_header(st.provider)]=hmac_text(raw,b"fictional-unregistered-key")
        r=receive(self.store,self.ring,st,hdr,raw,uuid4().hex)
        self.assertEqual(r["outcome"],"rejected_signature")
        self.check_state(1,1)

    def test_delivery_collision_does_not_write_second_snapshot(self):
        st=sp("collision","First valid")
        first=applied(self.store,self.ring,st)
        r=applied(self.store,self.ring,replace(st,title="different product snapshot"))
        self.assertEqual(r["outcome"],"collision")
        self.assertEqual(r["http_status"],409)
        self.assertFalse(r["committed"])
        self.assertEqual(r["mirror_after"],first["mirror_after"])
        self.check_state(1,1)

    def test_equal_timestamp_ambiguity_and_newer_recovers(self):
        a=sp("same-a","A",time=T2,title="A")
        b=sp("same-b","B",time=T2,title="B")
        c=sp("newer","C",time=T3,title="C")
        self.assertEqual(applied(self.store,self.ring,a)["outcome"],"applied")
        self.assertEqual(applied(self.store,self.ring,b)["outcome"],"conflict")
        row=self.check_state(2,1)[0]
        self.assertEqual((row["state"],row["title"],row["status"]),("conflict",None,None))
        self.assertEqual(applied(self.store,self.ring,c)["outcome"],"applied")
        self.assertEqual(self.check_state(3,1),[mirror(c)])

    def test_subsecond_timestamp_and_offset_compare_temporally(self):
        newer=sp("fraction","Fractional",time="2026-01-01T10:00:00.000001Z")
        older=sp("offset","Equivalent older second",time="2026-01-01T18:00:00+08:00")
        self.assertEqual(applied(self.store,self.ring,newer)["outcome"],"applied")
        self.assertEqual(applied(self.store,self.ring,older)["outcome"],"stale")
        self.assertEqual(self.check_state(2,1)[0]["source_time"],"2026-01-01T10:00:00.000001Z")

    def test_duplicate_correlation_id_not_delivery_deduplication(self):
        sc=SCENARIOS["event-correlation"]
        self.assertEqual(sc.steps[0].event_id,sc.steps[1].event_id)
        self.assertNotEqual(sc.steps[0].delivery_id,sc.steps[1].delivery_id)
        self.assertEqual(applied(self.store,self.ring,sc.steps[0])["outcome"],"applied")
        self.assertEqual(applied(self.store,self.ring,sc.steps[1])["outcome"],"equal")
        self.check_state(2,1)

    def test_actual_rollback_preserves_previous_snapshot_even_after_write(self):
        base=sp("base","Base",time=T1,title="Old")
        retry=sp("rollback","New",time=T2,title="New",fault="rollback",expected="rolled_back")
        applied(self.store,self.ring,base)
        result=applied(self.store,self.ring,retry)
        self.assertEqual(result["outcome"],"rolled_back")
        self.assertFalse(result["committed"])
        # Reopen the real SQLite database to exclude any in-memory artifact.
        self.store=Store(self.path)
        self.assertEqual(self.check_state(1,1),[mirror(base)])
        self.assertEqual(applied(self.store,self.ring,retry,mode="retry")["outcome"],"applied")
        self.assertEqual(self.check_state(2,1),[mirror(retry)])

    def test_versionless_delete_never_mutates_product_and_retry_is_claimed(self):
        sc=SCENARIOS["delete-review"]
        applied(self.store,self.ring,sc.steps[0])
        r=applied(self.store,self.ring,sc.steps[1])
        self.assertEqual(r["outcome"],"reconcile_required")
        self.assertEqual(self.check_state(2,1,1),[mirror(sc.steps[0])])
        r=applied(self.store,self.ring,sc.steps[1])
        self.assertEqual(r["outcome"],"duplicate")
        self.check_state(2,1,1)

    def test_same_delivery_concurrent_threads_one_durable_claim(self):
        st=sp("concurrent","Concurrent delivery")
        with ThreadPoolExecutor(max_workers=8) as pool:
            receipts=list(pool.map(lambda _:applied(self.store,self.ring,st),range(12)))
        self.assertEqual(sum(x["outcome"]=="applied" for x in receipts),1)
        self.assertEqual(sum(x["outcome"]=="duplicate" for x in receipts),11)
        self.assertEqual(self.check_state(1,1),[mirror(st)])

    def test_no_raw_bytes_or_signature_values_in_receipt_database(self):
        st=sp("privacy","Synthetic")
        hdr,raw=make_wire(st,self.ring)
        r=receive(self.store,self.ring,st,hdr,raw,uuid4().hex)
        output=json.dumps(r,ensure_ascii=False)
        self.assertNotIn(hdr["X-Shopify-Hmac-Sha256"],output)
        self.assertNotIn(raw.decode(),output)
        for current,previous in [self.ring.get("shopify","north")]:
            self.assertNotIn(base64.b64encode(current).decode(),output)
            self.assertNotIn(base64.b64encode(previous).decode(),output)
        with closing(self.store.connect()) as conn:
            columns={table:[str(x[1]) for x in conn.execute("PRAGMA table_info("+table+")")]
                     for table in ("claims","mirror","attempts")}
        self.assertNotIn("body",columns["claims"])
        self.assertNotIn("signature",columns["claims"])


class ProcessDeathTests(unittest.TestCase):
    def test_real_process_exit_before_and_after_commit_leaves_correct_durable_state(self):
        # Only the child process created by this test exits. Intercept the
        # explicit production COMMIT call in a connection subclass, after the
        # actual SQL writes, with no production crash switches exposed.
        child = r"""
import os,sqlite3,sys
from pathlib import Path
from uuid import uuid4
from mirrorfence.store import Store,receive
from mirrorfence.scenarios import sp
from mirrorfence.wire import KeyRing,make_wire
path=Path(sys.argv[1]);when=sys.argv[2];db=Store(path)
class ExitConnection(sqlite3.Connection):
 def execute(self,sql,parameters=()):
  if sql=="COMMIT" and when=="before":
   os._exit(71)
  value=super().execute(sql,parameters)
  if sql=="COMMIT" and when=="after":
   os._exit(72)
  return value
def connect():
 c=sqlite3.connect(path,timeout=5,isolation_level=None,factory=ExitConnection)
 c.row_factory=sqlite3.Row
 return c
db.connect=connect
step=sp("child-exit","Process exit",title="Committed fixture")
r=KeyRing();hdr,raw=make_wire(step,r)
receive(db,r,step,hdr,raw,uuid4().hex)
raise AssertionError("Expected injected child exit")
"""
        for when,status in (("before",71),("after",72)):
            with self.subTest(when=when),TemporaryDirectory(prefix="mf-crash-") as d:
                path=Path(d)/"crash.sqlite3"
                proc=subprocess.run([sys.executable,"-B","-c",child,str(path),when],
                                    cwd=ROOT,capture_output=True,timeout=15)
                self.assertEqual(proc.returncode,status,proc.stderr.decode(errors="replace"))
                reopened=Store(path)
                timeline,rows,reviews,claims,_=reopened.snapshot()
                self.assertEqual(timeline,[]) # child exited before diagnostic receipt
                self.assertEqual(claims,0 if when=="before" else 1)
                self.assertEqual(len(rows),0 if when=="before" else 1)
                # New in-memory key ring and brand-new DB connection, same
                # fictional delivery ID/body. No process-local dedupe state.
                s=sp("child-exit","Process exit",title="Committed fixture")
                self.assertEqual(applied(reopened,KeyRing(),s)["outcome"],
                                 "applied" if when=="before" else "duplicate")
                self.assertEqual(reopened.snapshot()[3],1)


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=Server(0)
        cls.worker=Thread(target=cls.server.serve_forever,daemon=True)
        cls.worker.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.worker.join(timeout=5)
        cls.server.server_close()

    def request(self,path,method="GET",payload=None,headers=None):
        body=None if payload is None else json.dumps(payload).encode()
        h={} if headers is None else dict(headers)
        if body is not None:
            h.setdefault("Content-Type","application/json")
        conn=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=10)
        try:
            conn.request(method,path,body=body,headers=h)
            response=conn.getresponse()
            content=response.read()
            return response.status,dict(response.headers),content
        finally:
            conn.close()
    def json_request(self,*args,**kwargs):
        status,h,body=self.request(*args,**kwargs)
        return status,h,json.loads(body)
    def state(self):
        return self.json_request("/api/state")[2]
    def post(self,path,payload,headers=None):
        return self.json_request(path,"POST",payload,headers or {"X-MirrorFence-Lab":"synthetic"})
    def load(self,scenario):
        x=self.state()
        status,_,st=self.post("/api/load",{"scenario_id":scenario,"run_id":x["run_id"],"expected_revision":x["revision"]})
        self.assertEqual(status,200)
        return st
    def run_scenario(self,st):
        return self.post("/api/run",{"run_id":st["run_id"],"expected_revision":st["revision"]})

    def test_all_real_loopback_default_scenarios(self):
        for scenario in SCENARIOS.values():
            with self.subTest(scenario=scenario.id):
                st=self.load(scenario.id)
                self.assertEqual(st["revision"],0)
                status,_,out=self.run_scenario(st)
                self.assertEqual(status,200)
                self.assertEqual([a["outcome"] for a in out["timeline"]],[x.expected for x in scenario.steps])
                self.assertEqual(out["mirror"],list(scenario.expected_mirror))
                self.assertEqual(out["stats"]["claims"],scenario.expected_claims)
                self.assertEqual(out["stats"]["reviews"],scenario.expected_reviews)
                self.assertTrue(out["complete"])
                self.assertFalse(any(i["status"]=="fail" for i in out["invariants"]))
                # Re-running remaining when complete does not redeliver.
                again=self.run_scenario(out)[2]
                self.assertEqual(again["revision"],out["revision"])

    def test_real_lost_ack_is_not_http_503_or_fake_success(self):
        st=self.load("lost-ack")
        first=st["steps"][0]["id"]
        status,_,out=self.post("/api/step",{"run_id":st["run_id"],"expected_revision":0,"step_id":first,"mode":"normal"})
        self.assertEqual(status,200) # control ack, not the receiver ack
        self.assertIsNone(out["timeline"][0]["http_status"])
        self.assertEqual(out["timeline"][0]["outcome"],"ack_lost")
        self.assertEqual(out["stats"]["claims"],1)
        _,_,retry=self.post("/api/step",{"run_id":st["run_id"],"expected_revision":1,"step_id":first,"mode":"retry"})
        self.assertEqual(retry["timeline"][-1]["outcome"],"duplicate")
        self.assertEqual(retry["stats"]["claims"],1)
        self.assertEqual(retry["mirror"],out["mirror"])

    def test_stale_revision_and_retry_without_prior_attempt(self):
        st=self.load("rollback");step_id=st["steps"][0]["id"]
        body={"run_id":st["run_id"],"expected_revision":0,"step_id":step_id,"mode":"retry"}
        self.assertEqual(self.post("/api/step",body)[0],400)
        body["mode"]="normal"
        first=self.post("/api/step",body)[2]
        self.assertEqual(first["revision"],1)
        status,_,rejected=self.post("/api/step",body)
        self.assertEqual(status,409)
        self.assertEqual(rejected["state"]["revision"],1)
        self.assertEqual(self.state()["revision"],1)

    def test_exploration_actual_permutations_and_does_not_mutate_active_run(self):
        st=self.load("order-lab")
        for ident,size in (("order-lab",24),("same-time",6)):
            status,_,res=self.post("/api/explore",{"scenario_id":ident})
            self.assertEqual(status,200)
            self.assertEqual((res["schedules"],res["passed"],res["failed"]),(size,size,0))
            self.assertEqual(len({tuple(x["order"]) for x in res["examples"]}),size)
            self.assertTrue(all(x["mirror"]==res["expected"] for x in res["examples"]))
        self.assertEqual(self.state()["run_id"],st["run_id"])
        self.assertEqual(self.state()["revision"],0)
        self.assertEqual(self.post("/api/explore",{"scenario_id":"lost-ack"})[0],400)

    def test_forbidden_origins_hosts_and_external_receiver(self):
        st=self.load("lost-ack")
        control={"run_id":st["run_id"],"expected_revision":0}
        self.assertEqual(self.post("/api/run",control,{"X-MirrorFence-Lab":"synthetic","Origin":"https://outside.invalid"})[0],403)
        self.assertEqual(self.post("/api/run",control,{"X-MirrorFence-Lab":"synthetic","Host":"localhost.attacker.invalid"})[0],403)
        self.assertEqual(self.post("/api/run",control,{"Content-Type":"application/json"})[0],403)
        self.assertEqual(self.post("/_lab/delivery",{"id":101,"secret":"synthetic-canary"})[0],403)
        self.assertEqual(self.request("/../../untrusted-fixture.txt")[0],404)
        self.assertEqual(self.state()["revision"],0)

    def test_unknown_control_fields_and_oversized_body(self):
        st=self.load("lost-ack")
        self.assertEqual(self.post("/api/run",{"run_id":st["run_id"],"expected_revision":0,"url":"https://outside.invalid"})[0],400)
        self.assertEqual(self.post("/api/run",{"r":"x"*5000})[0],413)
        self.assertEqual(self.state()["revision"],0)

    def test_report_safe_and_csp_no_cross_origin(self):
        st=self.load("raw-hmac");self.run_scenario(st)
        status,headers,report=self.json_request("/api/report")
        self.assertEqual(status,200)
        self.assertIn("no-store",headers["Cache-Control"])
        self.assertIn("connect-src 'self'",headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin",headers)
        self.assertEqual(report["schema"],"mirrorfence.report.v1")
        raw=json.dumps(report)
        self.assertNotIn("X-Shopify-Hmac-Sha256",raw)
        self.assertNotIn("token",raw.lower())
        self.assertTrue(report["synthetic_only"])

    def test_api_json_duplicate_keys_refused(self):
        st=self.load("lost-ack")
        raw=b'{"scenario_id":"lost-ack","scenario_id":"raw-hmac"}'
        c=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=5)
        try:
            c.request("POST","/api/explore",raw,{"Content-Type":"application/json","X-MirrorFence-Lab":"synthetic"})
            r=c.getresponse();self.assertEqual(r.status,400);r.read()
        finally:c.close()
        self.assertEqual(self.state()["revision"],0)

    def test_two_control_requests_same_revision_only_one_runs(self):
        st=self.load("event-correlation")
        body={"run_id":st["run_id"],"expected_revision":0,"step_id":st["steps"][0]["id"],"mode":"normal"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(lambda _:self.post("/api/step",body)[0],range(2)))
        self.assertEqual(sorted(statuses),[200,409])
        self.assertEqual(self.state()["revision"],1)


class CLITests(unittest.TestCase):
    def test_full_cli_check_all_cases_and_schedules(self):
        cmd=[sys.executable,"-B","-m","mirrorfence","check","--json"]
        proc=subprocess.run(cmd,cwd=ROOT,capture_output=True,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stderr.decode(errors="replace"))
        result=json.loads(proc.stdout)
        self.assertTrue(result["passed"])
        self.assertEqual(len(result["cases"]),11)
        self.assertEqual(sum(x["schedules"] for x in result["explorations"]),30)
        self.assertTrue(all(x["passed"] for x in result["cases"]))



if __name__=="__main__":
    unittest.main()
