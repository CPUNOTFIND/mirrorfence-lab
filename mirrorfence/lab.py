"""Bounded scenario runner and state/invariant contract."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, RLock
from uuid import uuid4
import http.client
import json
import secrets

from . import __version__
from .scenarios import DEFAULT, SCENARIOS, Scenario, Step
from .store import MAX_ATTEMPTS, Store, receive
from .wire import KeyRing, make_wire


class LabError(Exception):
    def __init__(self, status: int, message: str, state=None):
        super().__init__(message)
        self.status,self.message,self.state=status,message,state


def sorted_mirror(rows):
    return sorted(rows,key=lambda r:(r["provider"],r["tenant"],r["product_id"]))


class Run:
    def __init__(self, scenario: Scenario):
        self.scenario=scenario
        self.id=str(uuid4())
        self._temp=TemporaryDirectory(prefix="mirrorfence-run-")
        self.store=Store(Path(self._temp.name)/"mirror.sqlite3")

    def close(self):
        self._temp.cleanup()

    def state(self):
        timeline,mirror,reviews,claims,distinct=self.store.snapshot()
        counts=Counter(r["step_id"] for r in timeline)
        outcomes=Counter(r["outcome"] for r in timeline)
        remaining=sum(not counts[s.id] for s in self.scenario.steps)
        complete=remaining==0
        invariant=[]
        def check(id,label,ok,detail,observed=True):
            invariant.append({"id":id,"label":label,
                              "status":"pending" if not observed else "pass" if ok else "fail",
                              "detail":detail})
        check("claim_scope","Claim uniqueness",claims==distinct,
              f"{claims} durable claims; {distinct} distinct provider/tenant/delivery keys.")
        rolled=False; gates=False; consistent=True; accepted_ack=False; ack_consistent=True
        before_claims=0;before_mirror=[]
        for receipt in timeline:
            if receipt["outcome"] in ("rolled_back","rejected_signature","rejected_contract","collision"):
                rolled |= receipt["outcome"]=="rolled_back"
                gates |= receipt["outcome"].startswith("rejected") or receipt["outcome"]=="collision"
                consistent &= (receipt["claims_after"]==before_claims and receipt["mirror_after"]==before_mirror and not receipt["committed"])
            if receipt["outcome"]=="ack_lost":
                accepted_ack=True
                ack_consistent &= receipt["committed"] and receipt["http_status"] is None
            before_claims,before_mirror=receipt["claims_after"],receipt["mirror_after"]
        check("failed_attempts","Rejected, colliding or rolled-back attempts have no state effect",consistent,
              "Observed failure snapshots preserve the previous claim count and product mirror.",rolled or gates)
        check("lost_ack","Lost acknowledgement after durable state",ack_consistent,
              "A missing HTTP acknowledgement is not evidence that the local commit failed.",accepted_ack)
        expected=sorted_mirror(self.scenario.expected_mirror)
        check("final_projection","Final product projection matches scenario oracle",
              sorted_mirror(mirror)==expected,
              "Compare the final product fields and conflict state to the independently declared fixture expectation.",complete)
        check("final_claims","Final delivery claims match scenario oracle",claims==self.scenario.expected_claims,
              f"Expected {self.scenario.expected_claims} distinct handled deliveries; observed {claims}.",complete)
        check("review_queue","Reconciliation items match scenario oracle",len(reviews)==self.scenario.expected_reviews,
              f"Expected {self.scenario.expected_reviews} versionless deletion review item(s); observed {len(reviews)}.",complete)
        actual_order=[r["step_id"] for r in timeline]
        baseline=[s.id for s in self.scenario.steps]
        prefix=actual_order==baseline[:len(actual_order)] and all(r["mode"]=="normal" for r in timeline)
        expected_outcomes=[s.expected for s in self.scenario.steps]
        check("baseline_trace","Built-in schedule receipt classes",all(r["outcome"]==expected_outcomes[i] for i,r in enumerate(timeline)) if prefix else False,
              "Default sequence has expected receipt outcomes. Manual orders/retries are judged by the projection oracle instead.",prefix and bool(timeline))
        return {
            "run_id":self.id,"revision":len(timeline),"scenario_id":self.scenario.id,
            "steps":[{**step.public(),"attempted":counts[step.id]} for step in self.scenario.steps],
            "timeline":timeline,"mirror":mirror,"reviews":reviews,
            "stats":{"attempts":len(timeline),"claims":claims,"mirrors":len(mirror),"reviews":len(reviews),"outcomes":dict(outcomes)},
            "invariants":invariant,"remaining":remaining,"complete":complete,
        }


@dataclass(frozen=True)
class Ticket:
    store: Store
    step: Step
    attempt_key: str
    mode: str


class Lab:
    def __init__(self):
        self.ring=KeyRing()
        self.lock=RLock()
        self.ticket_lock=Lock()
        self.explore_lock=Lock()
        self.tickets: dict[str,Ticket]={}
        self.run=Run(SCENARIOS[DEFAULT])
        self.port=None

    def close(self):
        with self.lock:
            self.run.close()

    @staticmethod
    def catalog():
        return {"version":__version__,"scenarios":[s.public() for s in SCENARIOS.values()]}

    def state(self):
        with self.lock:
            return self.run.state()

    def report(self):
        return {"schema":"mirrorfence.report.v1","synthetic_only":True,
                "scope":"Local product mirror and fixture receipts, not production provider validation.",**self.state()}

    def _guard(self, data, fields):
        if set(data)!=set(fields)|{"run_id","expected_revision"}:
            raise LabError(400,"Unexpected or missing control fields.")
        state=self.run.state()
        if (not isinstance(data.get("run_id"),str) or type(data.get("expected_revision")) is not int or
            data["run_id"]!=self.run.id or data["expected_revision"]!=state["revision"]):
            raise LabError(409,"Run changed. Inspect current state before another action.",state)
        return state

    def load(self,data):
        with self.lock:
            self._guard(data,["scenario_id"])
            ident=data.get("scenario_id")
            if not isinstance(ident,str) or ident not in SCENARIOS:
                raise LabError(400,"Unknown synthetic scenario.")
            fresh=Run(SCENARIOS[ident])
            old=self.run
            self.run=fresh
            old.close()
            return fresh.state()

    def step(self,data):
        with self.lock:
            state=self._guard(data,["step_id","mode"])
            selected=data.get("step_id")
            mode=data.get("mode")
            step=next((s for s in self.run.scenario.steps if s.id==selected),None)
            if step is None or mode not in ("normal","retry"):
                raise LabError(400,"Unknown fixture step or mode.")
            if mode=="retry" and not any(r["step_id"]==step.id for r in state["timeline"]):
                raise LabError(400,"Retry requires an already attempted synthetic fixture.")
            if state["revision"]>=MAX_ATTEMPTS:
                raise LabError(409,"Attempt limit reached. Load a fresh scenario.",state)
            self.deliver(self.run,step,mode)
            return self.run.state()

    def run_remaining(self,data):
        with self.lock:
            state=self._guard(data,[])
            done={r["step_id"] for r in state["timeline"]}
            steps=[s for s in self.run.scenario.steps if s.id not in done]
            if len(steps)+state["revision"]>MAX_ATTEMPTS:
                raise LabError(409,"Attempt limit reached. Load a fresh scenario.",state)
            for step in steps:
                self.deliver(self.run,step,"normal")
            return self.run.state()

    def take_ticket(self, value):
        if not isinstance(value,str) or len(value)>80:
            return None
        with self.ticket_lock:
            return self.tickets.pop(value,None)

    def deliver(self,run,step,mode):
        if self.port is None:
            raise LabError(503,"Loopback driver is not running.")
        headers,raw=make_wire(step,self.ring)
        token=secrets.token_urlsafe(32)
        attempt_key=uuid4().hex
        with self.ticket_lock:
            self.tickets[token]=Ticket(run.store,step,attempt_key,mode)
        headers["Content-Type"]="application/json"
        headers["X-MirrorFence-Ticket"]=token
        # Fixed internal target, no destination, proxy or redirect input.
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=8)
        observed=None
        try:
            conn.request("POST","/_lab/delivery",body=raw,headers=headers)
            try:
                response=conn.getresponse()
                observed=response.status
                response.read(32768)
            except http.client.RemoteDisconnected:
                observed=None
        except (OSError,http.client.HTTPException):
            # There is no automatic retry, because an ACK can be lost after
            # commit. Check the owned receipt rather than resending.
            observed=None
        finally:
            conn.close()
            with self.ticket_lock:
                self.tickets.pop(token,None)
        durable=run.store.attempt(attempt_key)
        if not durable or observed!=durable["http_status"]:
            raise LabError(503,"Loopback outcome could not be verified. Inspect state; no automatic retry.")
        return durable

    def explore(self,data):
        if set(data)!={"scenario_id"}:
            raise LabError(400,"Expected one synthetic scenario ID.")
        ident=data.get("scenario_id")
        if not isinstance(ident,str) or ident not in SCENARIOS or not SCENARIOS[ident].explorable:
            raise LabError(400,"Choose an explorable synthetic scenario.")
        scenario=SCENARIOS[ident]
        if len(scenario.steps)>5:
            raise LabError(400,"Scenario exceeds bounded schedule exploration.")
        if not self.explore_lock.acquire(blocking=False):
            raise LabError(409,"Schedule exploration is already running.",self.state())
        try:
            successes=0;failures=0;examples=[]
            expected=sorted_mirror(scenario.expected_mirror)
            for order in permutations(scenario.steps):
                run=Run(scenario)
                try:
                    # Schedule exploration invokes the identical raw-byte
                    # verifier and SQLite engine, in isolated temp databases.
                    # The UI/CLI scenario runner separately tests real HTTP.
                    for step in order:
                        headers,raw=make_wire(step,self.ring)
                        receive(run.store,self.ring,step,headers,raw,uuid4().hex)
                    _,actual,reviews,claims,_=run.store.snapshot()
                    ok=sorted_mirror(actual)==expected and claims==scenario.expected_claims and len(reviews)==scenario.expected_reviews
                    successes+=int(ok);failures+=int(not ok)
                    examples.append({"order":[s.id for s in order],"passed":ok,"mirror":actual})
                finally:
                    run.close()
            return {"scenario_id":ident,"schedules":successes+failures,"passed":successes,"failed":failures,
                    "expected":expected,"examples":examples}
        finally:
            self.explore_lock.release()
