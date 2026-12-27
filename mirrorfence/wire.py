"""Classic Shopify and WooCommerce synthetic wire adapters.

HMAC signs the raw body, not the routing headers. The lab binds its expected
metadata and independent fictional tenant keys to a one-time internal ticket.
This is not a production platform authentication or subscription implementation.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets

from .scenarios import Step

MAX_BODY = 8192


class ContractError(ValueError):
    pass


class KeyRing:
    """Generated only for this lab process. Never serialized or displayed."""
    def __init__(self):
        self._keys = {(p,t): (secrets.token_bytes(32),secrets.token_bytes(32))
                      for p in ("shopify","woocommerce") for t in ("north","south")}

    def get(self, provider, tenant):
        return self._keys[(provider,tenant)]


def signature_header(provider):
    return "X-Shopify-Hmac-Sha256" if provider == "shopify" else "X-WC-Webhook-Signature"


def metadata_headers(step: Step):
    if step.provider == "shopify":
        return {
            "X-Shopify-Topic": step.topic,
            "X-Shopify-Shop-Domain": f"fixture-{step.tenant}.invalid",
            "X-Shopify-Webhook-Id": step.delivery_id,
            "X-Shopify-Event-Id": step.event_id,
            "X-Shopify-Api-Version": "2026-10",
        }
    return {
        "X-WC-Webhook-Source": f"https://fixture-{step.tenant}.invalid/",
        "X-WC-Webhook-Topic": step.topic, "X-WC-Webhook-Resource": "product",
        "X-WC-Webhook-Event": step.topic.split(".")[1],
        "X-WC-Webhook-ID": "700",
        "X-WC-Webhook-Delivery-ID": step.delivery_id,
    }


def canonical_time(value):
    if not isinstance(value,str):
        raise ContractError("Source time missing.")
    try:
        t = datetime.fromisoformat(value.replace("Z","+00:00"))
        if t.tzinfo is None:
            raise ValueError
        if not 2000 <= t.year <= 2099:
            raise ValueError
        t = t.astimezone(timezone.utc)
        if t.microsecond:
            return t.isoformat(timespec="microseconds").replace("+00:00","Z")
        return t.isoformat(timespec="seconds").replace("+00:00","Z")
    except (ValueError,OverflowError):
        raise ContractError("Unsupported source timestamp.") from None


def hmac_text(raw: bytes, key: bytes) -> str:
    return base64.b64encode(hmac.digest(key,raw,"sha256")).decode("ascii")


def make_wire(step: Step, ring: KeyRing):
    if step.source_time is None:
        payload = {"id": step.product_id}
    elif step.provider == "shopify":
        payload = {"id":step.product_id,"title":step.title,
                   "updated_at":step.source_time,"status":step.status}
    else:
        payload = {"id":step.product_id,"name":step.title,
                   "date_modified_gmt":step.source_time.removesuffix("Z"),"status":step.status}
    if step.contract == "missing_field":
        payload.pop("status",None)
    raw = json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf-8")
    if step.contract == "duplicate_key":
        raw = raw[:-1] + b',"id":999}'
    current, previous = ring.get(step.provider,step.tenant)
    key = previous if step.signature == "previous" else current
    headers = metadata_headers(step)
    headers[signature_header(step.provider)] = hmac_text(raw,key)
    if step.signature == "tampered":
        raw += b"\n"  # identical JSON semantics, different signed bytes
    elif step.signature == "malformed":
        headers[signature_header(step.provider)] = "not-base64!"
    return headers, raw


def verify_signature(raw: bytes, headers, step: Step, ring: KeyRing) -> str:
    value = headers.get(signature_header(step.provider).lower())
    if not isinstance(value,str) or len(value)!=44:
        return "malformed"
    try:
        decoded = base64.b64decode(value, validate=True)
        if len(decoded)!=32 or base64.b64encode(decoded).decode("ascii")!=value:
            return "malformed"
    except (ValueError,binascii.Error):
        return "malformed"
    current, previous = ring.get(step.provider,step.tenant)
    # Compare both bounded candidates. No raw secrets or signatures enter the
    # durable records; only the matched synthetic generation label.
    mc = hmac.compare_digest(decoded,hmac.digest(current,raw,"sha256"))
    mp = hmac.compare_digest(decoded,hmac.digest(previous,raw,"sha256"))
    return "current" if mc else "previous" if mp else "invalid"


def _unique(pairs):
    obj={}
    for key,value in pairs:
        if key in obj:
            raise ContractError("Duplicate JSON field.")
        obj[key]=value
    return obj


def _constant(_):
    raise ContractError("Non-finite JSON value.")


@dataclass(frozen=True)
class Snapshot:
    product_id: str
    time: str | None
    title: str | None
    status: str | None
    is_delete: bool


def parse_snapshot(raw: bytes, headers, step: Step) -> Snapshot:
    if len(raw)>MAX_BODY:
        raise ContractError("Synthetic payload too large.")
    # Header HMAC alone does not authenticate headers; enforce the internal
    # fixture ticket's known metadata and topic instead of trusting input.
    for name,value in metadata_headers(step).items():
        if headers.get(name.lower()) != value:
            raise ContractError("Synthetic route metadata did not match the fixture.")
    try:
        obj=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique,parse_constant=_constant)
    except (UnicodeError,json.JSONDecodeError,RecursionError,ValueError) as exc:
        if isinstance(exc,ContractError):
            raise
        raise ContractError("Invalid JSON structure.") from None
    if not isinstance(obj,dict) or type(obj.get("id")) is not int or obj["id"]!=step.product_id:
        raise ContractError("Invalid synthetic product identity.")
    is_delete=step.topic in ("products/delete","product.deleted")
    if is_delete:
        if set(obj)!={"id"}:
            raise ContractError("Only versionless synthetic deletion is covered.")
        return Snapshot(str(obj["id"]),None,None,None,True)
    if step.provider=="shopify":
        if step.topic not in ("products/create","products/update") or set(obj)!={"id","title","updated_at","status"}:
            raise ContractError("Unsupported Shopify fixture shape.")
        title, source_time=obj["title"],canonical_time(obj["updated_at"])
        valid_status=("active","draft","archived")
    else:
        if step.topic not in ("product.created","product.updated") or set(obj)!={"id","name","date_modified_gmt","status"}:
            raise ContractError("Unsupported WooCommerce fixture shape.")
        value=obj["date_modified_gmt"]
        if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?",value):
            raise ContractError("WooCommerce fixture requires GMT date-time.")
        title,source_time=obj["name"],canonical_time(value+"Z")
        valid_status=("publish","draft","pending","private")
    status=obj["status"]
    if not isinstance(title,str) or not 1<=len(title)<=120 or any(ord(ch)<32 for ch in title) or not isinstance(status,str) or status not in valid_status:
        raise ContractError("Unsupported product field values.")
    return Snapshot(str(obj["id"]),source_time,title,status,False)
