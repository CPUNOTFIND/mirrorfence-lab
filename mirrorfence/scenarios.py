"""Fictional product-only scenarios. No imported provider or merchant data."""
from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import NAMESPACE_URL, uuid5
from typing import Literal

T0 = "2026-01-01T10:00:00Z"
T1 = "2026-01-01T10:01:00Z"
T2 = "2026-01-01T10:02:00Z"
T3 = "2026-01-01T10:03:00Z"


def uid(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, "mirrorfence.invalid/fixture/" + label))


@dataclass(frozen=True)
class Step:
    id: str
    label: str
    provider: Literal["shopify", "woocommerce"]
    tenant: Literal["north", "south"]
    topic: str
    delivery_id: str
    event_id: str | None
    product_id: int
    source_time: str | None
    title: str | None
    status: str | None
    fault: Literal["none", "rollback", "lost_ack"] = "none"
    signature: Literal["current", "previous", "tampered", "malformed"] = "current"
    contract: Literal["valid", "missing_field", "duplicate_key"] = "valid"
    expected: str = "applied"

    def public(self) -> dict:
        return {
            "id": self.id, "label": self.label, "provider": self.provider,
            "tenant": self.tenant, "topic": self.topic,
            "delivery_id": self.delivery_id, "event_id": self.event_id,
            "product_id": str(self.product_id), "source_time": self.source_time,
            "fault": self.fault, "signature": self.signature,
        }


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    description: str
    provider: str
    steps: tuple[Step, ...]
    expected_mirror: tuple[dict, ...]
    expected_claims: int
    expected_reviews: int = 0
    explorable: bool = False

    def public(self) -> dict:
        return {
            "id": self.id, "title": self.title, "description": self.description,
            "provider": self.provider, "steps": [s.public() for s in self.steps],
            "explorable": self.explorable,
        }


def sp(id, label, *, tenant="north", product=101, time=T1, title="Canvas tote",
       status="active", delivery=None, event=None, topic="products/update",
       fault="none", signature="current", contract="valid", expected="applied"):
    return Step(id, label, "shopify", tenant, topic, uid(delivery or id),
                uid(event or id + "-event"), product, time, title, status,
                fault, signature, contract, expected)


def wc(id, label, *, tenant="north", product=301, time=T1, title="Studio mug",
       status="publish", delivery="1001", topic="product.updated",
       fault="none", signature="current", contract="valid", expected="applied"):
    return Step(id, label, "woocommerce", tenant, topic, delivery, None,
                product, time, title, status, fault, signature, contract, expected)


def mirror(step: Step, *, conflict=False):
    return {
        "provider": step.provider, "tenant": step.tenant,
        "product_id": str(step.product_id), "source_time": step.source_time,
        "title": None if conflict else step.title,
        "status": None if conflict else step.status,
        "state": "conflict" if conflict else "active",
    }


a = sp("lost-1", "Commit, then connection closes", title="Canvas tote · updated", fault="lost_ack", expected="ack_lost")
b = replace(a, id="lost-2", label="Retry the same signed delivery", fault="none", expected="duplicate")
c = sp("lost-3", "Later product snapshot", time=T2, title="Canvas tote · spring", expected="applied")
LOST = Scenario("lost-ack", "Lost acknowledgement", "The mirror and delivery claim commit together. The actual loopback connection then closes before an HTTP response. A retry must not change the mirror twice.", "shopify", (a,b,c), (mirror(c),), 2)

o1 = sp("order-new", "Newest snapshot arrives first", time=T3, title="Canvas tote v3")
o2 = sp("order-old", "Delayed oldest snapshot", time=T1, title="Canvas tote v1", expected="stale")
o3 = replace(o1, id="order-replay", label="Replay newest delivery ID", expected="duplicate")
o4 = sp("order-mid", "Delayed middle snapshot", time=T2, title="Canvas tote v2", expected="stale")
ORDER = Scenario("order-lab", "Out-of-order deliveries", "Receive four fixture steps in any order. Older signed product snapshots must not overwrite the newest snapshot. Explore every permutation, including replays.", "shopify", (o1,o2,o3,o4), (mirror(o1),), 3, explorable=True)

e1 = sp("equal-left", "Snapshot A at the same time", time=T2, title="Blue tote")
e2 = sp("equal-right", "Different snapshot at identical time", time=T2, title="Red tote", expected="conflict")
e3 = sp("equal-old", "A stale earlier snapshot", time=T1, title="Plain tote", expected="stale")
SAME = Scenario("same-time", "Equal-time conflict", "A timestamp is not a sequence number. Two different snapshots share the same source time; the mirror must flag ambiguity, not pick whichever arrived first. All schedules converge to conflict.", "shopify", (e1,e2,e3), (mirror(e1, conflict=True),), 3, explorable=True)

r1 = sp("rollback-1", "Write state and claim, fail before commit", title="Rollback tote", fault="rollback", expected="rolled_back")
r2 = replace(r1,id="rollback-2",label="Retry after transaction rollback",fault="none",expected="applied")
r3 = replace(r2,id="rollback-3",label="Replay the committed delivery",expected="duplicate")
ROLLBACK = Scenario("rollback", "Transaction rollback", "An injected exception happens after the SQLite writes but before commit. Reopen the database and retry: both the claim and mirror must have rolled back.", "shopify",(r1,r2,r3),(mirror(r2),),1)

d1 = sp("collision-1","First signed delivery",title="Original tote")
d2 = replace(d1,id="collision-2",label="Reuse delivery ID with different signed bytes",title="Unrelated content",expected="collision")
COLLISION = Scenario("delivery-collision","Delivery ID collision","Two valid signatures use the same tenant and delivery ID but different payload bytes. Preserve the original committed claim, reject the collision.", "shopify",(d1,d2),(mirror(d1),),1)

g1 = sp("correlation-1","First subscription delivery",event="merchant-action-1",title="Correlated tote")
g2 = replace(g1,id="correlation-2",label="Another subscription, same event ID",delivery_id=uid("correlation-second"),expected="equal")
CORRELATION = Scenario("event-correlation","Delivery vs. event ID","Classic Shopify webhooks can share an event ID across subscription deliveries. Claim both distinct delivery IDs, but do not change identical product state twice.","shopify",(g1,g2),(mirror(g1),),2)

n1 = sp("tenant-north","North: product 101",title="North tote",delivery="shared-delivery",event="shared-action")
n2 = sp("tenant-south","South: same product and delivery IDs",tenant="south",title="South tote",delivery="shared-delivery",event="shared-action")
TENANT = Scenario("tenant-fence","Tenant isolation","Fictional tenants use independent lab key rings and the mirror/claim key includes provider and tenant. The very same synthetic identifier must not suppress the other tenant.","shopify",(n1,n2),(mirror(n1),mirror(n2)),2)

h1 = sp("hmac-bad","Tamper with raw body whitespace",title="HMAC tote",signature="tampered",expected="rejected_signature")
h2 = replace(h1,id="hmac-malformed",label="Malformed signature header",signature="malformed",expected="rejected_signature")
h3 = replace(h1,id="hmac-json",label="Valid HMAC, duplicate JSON field",signature="current",contract="duplicate_key",expected="rejected_contract")
h4 = replace(h1,id="hmac-good",label="Untampered signed fixture",signature="current",expected="applied")
HMAC = Scenario("raw-hmac","Raw-body verification","A trailing newline changes the signed bytes even when JSON meaning is unchanged. Reject bad HMAC before parsing, and reject malformed signed JSON separately.","shopify",(h1,h2,h3,h4),(mirror(h4),),1)

k1 = sp("rotate-previous","Delivery signed by previous lab key",title="Rotation tote",signature="previous")
k2 = replace(k1,id="rotate-current-retry",label="Retry signed with current lab key",signature="current",expected="duplicate")
k3 = sp("rotate-current-next","Next snapshot with current lab key",time=T2,title="Rotation tote v2")
ROTATION = Scenario("rotation","Key-rotation overlap","A bounded two-key synthetic ring accepts current and previous signatures. The same verified body and delivery ID remain one claim even when the signature changes.","shopify",(k1,k2,k3),(mirror(k3),),2)

w1 = wc("woo-first","Woo product snapshot",time=T2,delivery="7001")
w2 = replace(w1,id="woo-equal",label="New delivery ID, identical resource state",delivery_id="7002",expected="equal")
w3 = wc("woo-old","Delayed Woo product snapshot",time=T1,title="Old mug",delivery="7003",expected="stale")
w4 = wc("woo-next","Newer Woo product snapshot",time=T3,title="Studio mug v3",delivery="7004")
WOO = Scenario("woo-snapshot","WooCommerce snapshot convergence","Verify X-WC-Webhook-Signature against product REST-shaped fixture bytes. Different delivery-log IDs can carry the same snapshot; version fences keep older updates from replacing new data.","woocommerce",(w1,w2,w3,w4),(mirror(w4),),4)

x1 = sp("delete-base","Initial known product",title="Keep until verified")
x2 = sp("delete-unknown-time","Versionless deletion notification",title=None,status=None,time=None,topic="products/delete",expected="reconcile_required")
x3 = sp("delete-later","A later signed product snapshot",time=T2,title="Later product state")
DELETE = Scenario("delete-review","Versionless delete → review","A deletion notification without a reliable signed source time cannot be safely ordered. Record a reconciliation need; do not invent a tombstone or delete the mirror.","shopify",(x1,x2,x3),(mirror(x3),),3,expected_reviews=1)

SCENARIOS = {s.id:s for s in (LOST,ORDER,SAME,ROLLBACK,COLLISION,CORRELATION,TENANT,HMAC,ROTATION,WOO,DELETE)}
DEFAULT = LOST.id
