# Local API

The single-user, loopback-only lab starts on `127.0.0.1`. Use a new process for independent experiments. Requests with a different Host or Origin are rejected; no CORS access is provided. The synthetic control API has no endpoint to upload merchant data or set an external URL or secret.

Read-only endpoints:

- `GET /api/catalog` — available fixed scenarios and fixture step summaries.
- `GET /api/state` — active synthetic run, step attempts, timeline, mirror, reconciliation items, stats and invariant checks.
- `GET /api/report` — same local evidence plus report schema and synthetic-only marker.

For each control POST, use `Content-Type: application/json` and `X-MirrorFence-Lab: synthetic`:

| Endpoint | Exact request fields | Effect |
| --- | --- | --- |
| `POST /api/load` | `scenario_id`, `run_id`, `expected_revision` | Create a fresh owned temporary SQLite run. Previous run is cleaned up. |
| `POST /api/step` | `run_id`, `expected_revision`, `step_id`, `mode` | Execute a named fixture. `normal` follows its scripted fault; `retry` requires a prior attempt and clears transport/transaction fault only. |
| `POST /api/run` | `run_id`, `expected_revision` | Run remaining, not-yet-attempted steps in their declared order; do not replay prior ones. |
| `POST /api/explore` | `scenario_id` | Enumerate all bounded schedules for an eligible scenario with isolated databases; no active run mutation. |

Mutations return a fresh state. A stale revision or run ID returns HTTP 409 with the current state, not a second execution. Most other errors use `{"error":"..."}`. The control HTTP success describes the local command, not a provider response. The receipt `http_status` is null for deliberate loopback disconnect, and records actual 200/400/401/409/503 for the other fixture branches. The attempt cap is 80 per controlled run; control requests are bounded to 4 KiB and internal synthetic payloads to 8 KiB.

The receiver path `/_lab/delivery` is intentionally **not** a public integration API. It requires a single-use internal ticket created by the local coordinator and rejects arbitrary calls. No ticket, provider signing key or raw HMAC is sent to the browser. This is not authorization for a shared, exposed, or production server.
