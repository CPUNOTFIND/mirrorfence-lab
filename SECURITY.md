# Security and data boundary

MirrorFence is a single-user developer laboratory, not an internet-facing
receiver or a production integration. Start it in a trusted local environment.
Never place it behind a reverse proxy, tunnel, public IP, or shared service.

The server binds only IPv4 loopback. It restricts Host and Origin, uses a
same-origin custom control header, closed request schemas, bounded request
lengths, rejects unsupported transfer encoding, and does not emit CORS headers.
The internal fixture receiver is not an API for external delivery: it requires
an unexposed, one-time random ticket. The exact same local app can never accept
a user-provided remote destination. Network code connects only to its own
numeric loopback address and selected port, with no redirects.

The synthetic key ring is generated in memory per process and per fictional
provider/tenant. No real secret, account, raw merchant payload or sensitive
header entry field exists. A receipt retains fixed synthetic metadata,
classification, and local mirror snapshot; no raw body, HMAC value, signing
key or ticket. Only a synthetic body digest is persisted in the claim.
A valid body HMAC alone does not authenticate metadata headers in real provider
systems; the internal trusted fixture ticket separately binds them here.
The two-key overlap is a bounded illustration, not a real rotation protocol.

All data lives in isolated temporary SQLite run directories; there are no user
file paths accepted through HTTP. A new run cleans the previous run; shutdown
cleans owned run directories. Actual process interruption may leave its owned
temporary file until OS cleanup. Reports are explicit user downloads. These
reports are not signed evidence, provider audits, payment records, or real
webhook replay payloads.

The SQLite transaction proves only the tested local claim/mirror/review atomic
unit. External side effects, multi-worker production environments, platform
registration, TLS, source trust and full retry/reconciliation policies need
additional design. Tests intentionally terminate only their own synthetic child
processes; do not adapt them against live data.

Contribute minimal fictional product fixtures. Do not paste credentials,
customer data, captured merchant requests or exploitable production incidents
into public issues.
