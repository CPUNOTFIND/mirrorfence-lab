# MirrorFence Lab

**A webhook delivery can fail. Did the write?**

An offline commerce webhook consistency workbench. Reproduce lost acknowledgements, duplicate deliveries, out-of-order product updates and database transaction failures through a real local receiver and a SQLite product mirror. Inspect the evidence and run every bounded schedule before relying on an integration design.

![MirrorFence Lab's actual local scenario workbench](docs/demo-start.png)

## Try it in 30 seconds

Use Python **3.10+**. Download or clone this repository; no package installation, Docker, credentials or store is required.

```sh
python -m mirrorfence serve
```

Open **http://127.0.0.1:8765** in your browser. Click **Run next** on the Lost acknowledgement experiment; then **Retry selected**. This is an actual loopback request, not a replay animation.

- First attempt: SQLite commits the claim and product mirror; the receiver closes the TCP connection without an HTTP response.
- Second attempt: the same delivery ID and verified body returns HTTP 200, finds the durable claim, and creates no additional product effect.
- Inspect either receipt, the live mirror, and the independently declared invariant checks. Download the local JSON report.

![Actual two-attempt receipt; the second attempt confirms the existing claim](docs/demo-retry.png)

Prefer a terminal or CI?

```sh
python -m mirrorfence demo lost-ack
python -m mirrorfence explore order-lab
python -m mirrorfence check
```

Actual local CLI output:

```text
MirrorFence Lab · lost-ack
   1. NO ACK ack_lost             claims=1
   2. 200    duplicate            claims=1
   3. 200    applied              claims=2
  Final mirror: 1 record(s); 2 durable claims; 0 review item(s)
```

`check` exercises all eleven scenarios over real loopback HTTP and both schedule explorations, exiting nonzero on a failed expected invariant. Add `--json` to export the result to stdout, e.g. `python -m mirrorfence check --json > check-report.json`. Use `python -m mirrorfence list` to list the available scenarios. Use `serve --port 0` for an unused, automatically chosen loopback port.

## The lab is about convergence, not collecting webhooks

Many excellent webhook tools receive, forward, inspect and replay traffic. MirrorFence asks a different question: **will an explicitly modeled local product projection and durable delivery claim have the correct state under different delivery orders and failures?**

```text
   Fictional Shopify classic / WooCommerce product fixture
                        │ signed raw bytes
                        ▼
               127.0.0.1 HTTP receiver
                        │ verify, strict local fixture contract
                        ▼
      SQLite transaction: scoped claim + mirror / review item
                        │
              commit ───┴─── rollback
                   │
       HTTP response OR intentional connection close
                        │
       receipts + independent fixture oracle + report
```

| Experiment | What can you verify? |
| --- | --- |
| Lost acknowledgement | Actual closed loopback connection after local commit; same delivery's retry does not create a new claim. |
| Out-of-order deliveries | A delayed old snapshot cannot replace a newer source timestamp; explore all **24** orders of four fixture steps. |
| Equal-time conflict | Different snapshots at the same source time produce an explicit ambiguous mirror without arbitrarily choosing a winner; explore all **6** orders of three steps. |
| Transaction rollback | Inject failure after the real SQLite writes but before commit; the next attempt reopens durable state and applies once. |
| Delivery ID collision | A reused delivery ID with different verified raw bytes/metadata is rejected without overwriting the first claim. |
| Delivery vs. event ID | Classic Shopify subscription deliveries can share a correlation event ID; distinct delivery IDs each get a claim. Identical snapshot state is not applied again. |
| Tenant isolation | Same fixture IDs, independent synthetic tenant key rings, separate product and claim keys. |
| Raw-body verification | Same JSON meaning plus different whitespace invalidates the original HMAC. A separately signed malformed JSON body fails the contract instead. |
| Key-rotation overlap | Synthetic current/previous keys both verify; the same stable delivery ID is still one durable claim. |
| WooCommerce convergence | Real HMAC-SHA256 fixture signatures and documented product headers; a new delivery-log ID with equal snapshot fields changes no product value. |
| Versionless deletion | No authoritative source time is present, so retain the existing mirror and record a reconciliation item. No fabricated tombstone or delete. |

Choose an individual fixture step, run remaining steps in their scripted order, or retry an already attempted step to remove its transport/rollback failure only. A retry never disables HMAC verification or re-signs a tampered fixture as valid.

### Schedule exploration

`explore order-lab` runs all permutations of the four declared fixture steps. Each schedule gets its own new SQLite database and uses the same raw-body verifier and transaction engine. This produces **24/24** matches. `explore same-time` verifies **6/6** final ambiguous projections. The explorer does not change the active browser run, and it uses the local engine directly (not a separate HTTP request for every permutation); the normal scenario executor separately tests the real HTTP receiver.

The expected projection, claim count, and review count are declared in the fixture definitions, independent of execution. Receipt sequence checks apply to the scripted order; manually reordering conflicting deliveries can produce an expected invariant failure, which is shown instead of hidden.

### What is durable?

The claim key is `(provider, tenant, delivery_id)`; the mirror key is `(provider, tenant, product_id)`. The body digest (of **fictional** content only), disposition, and any local mirror/reconciliation mutation commit in one SQLite transaction. Identical repeated claims are recognized on a fresh database connection. The diagnostic attempt receipt is written separately: it is not the business transaction and is not represented as a guaranteed production audit sink.

`committed: true` for a duplicate means the already durable claim was confirmed, **not** that the product was written again. An equal or stale snapshot creates a delivery claim without a new product mutation. The tests terminate a dedicated child process immediately before and immediately after the actual SQLite commit, reopen the database, and check that a retry respectively applies once or finds the claim. Those process-exit tests are separate from the browser's scripted rollback/transport experiments.

## Safety and limits

- This is exclusively a **synthetic local lab**, not a production receiver, API gateway, webhook host, deployed commerce integration, payment service or merchant synchronization system.
- The server binds only `127.0.0.1`. No tunnel, public URL, arbitrary outbound webhook, real merchant account, order/customer/payment data, secret input, payload upload, tracking, or external service is used. The internal HTTP receiver accepts only single-use, process-generated fixture tickets; the browser API selects predefined scenarios.
- Two process-random keys per fictional provider/tenant model current/previous HMAC verification. Real Shopify app secrets, webhook subscriptions and tenant authentication are more complex. Classic Shopify and WooCommerce body HMAC do **not** authenticate every routing header by themselves; the lab independently binds headers to its own internal fixture ticket. It does not implement modern Shopify Events or Web Bot Auth, TLS, OAuth, real secret rotation/expiry, provider retry schedules, Shopify API reconciliation, or full payload schemas.
- The product fixtures use only fictional product IDs, name/title, status and update timestamps. They model a limited product snapshot projection, **not** inventory counts, orders, price, checkout, or payment. A timestamp is not an authoritative sequence number; equal-version disagreement is made visibly ambiguous. A versionless deletion enters review, not a store write.
- All effects are local SQL in an owned temporary directory, with new connections and genuine persistent-on-disk commits during each run; restarting the scenario deletes the previous run's temporary database. Server shutdown removes owned run data; JSON reports may be saved explicitly. No real API effects, e-mail, payments or external fulfillment are modeled or claimed to be exactly-once.
- The report contains only fictional fixture metadata, classifications, local state and diagnostics. Raw headers, raw request bodies, HMAC values, signing keys, and internal tickets are not persisted or exported. Only synthetic body fingerprints are stored in the local claim table. Do not publish reports from modified builds that use actual private content. Do not use this lab as a deployment template without a separate security and platform review.

## Verify and contribute

Backend tests require only Python:

```sh
python -m unittest discover -s tests -v
python -m mirrorfence check
```

Tests cover real SQLite rollback/commit and process termination, concurrent claims, raw-byte verification, cross-tenant key isolation, all eleven actual loopback scenarios, permutation oracles, hostile Host/Origin, strict JSON/control fields, one-time internal receiver access, report sanitization, and revision-CAS behavior.

The optional browser integration uses **developer-only** Playwright (Node 20+; no browser runtime dependency):

```sh
npm install --ignore-scripts --no-audit --no-fund
npx playwright install chromium
python tests/run_browser.py
```

If Chromium is already installed, set `MIRRORFENCE_CHROMIUM` to its executable. The runner creates its own loopback server on port 0, runs the browser test, and stops it afterward. Test screenshots are written into an owned temporary directory by default; set `MIRRORFENCE_UI_OUTPUT` to keep them. [Actual UI screenshot](docs/demo-retry.png) · [Receipt detail](docs/receipt.png) · [Mobile example](docs/mobile.png) · [Forced-colors example](docs/forced-colors.png).

The GitHub Actions workflow uses a Python matrix on Linux/Windows/macOS plus a browser-test job on Linux. Local testing used Python 3.12 and Chrome for Testing 151.0.7922.34. Real provider APIs, merchant stores, production databases, Firefox and Safari were not tested.

See [protocol references and the research behind this scope](docs/research.md), [HTTP control contract](docs/API.md), and [security boundaries](SECURITY.md).

MIT licensed. Independent project, not associated with Shopify, WooCommerce or any payment provider.
