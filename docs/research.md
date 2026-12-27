# Why test the product mirror rather than only the webhook request?

This lab is independently implemented from public protocol descriptions. These real developer reports identify failure classes; they are not endorsements or claims that any report is still unresolved. No issue attachments, merchant data, or competitor code was copied.

## Recent and recurring evidence

| Public report | Failure class informing the lab |
| --- | --- |
| [Shopify shopify-app-js #3183](https://github.com/Shopify/shopify-app-js/issues/3183) | Rotation overlap of webhook signatures can cause otherwise legitimate deliveries to be rejected. The lab uses an explicitly bounded synthetic current/previous key ring. |
| [Shopify shopify-app-js #3127](https://github.com/Shopify/shopify-app-js/issues/3127) | High-volume deliveries can trigger unnecessary session/database work; developers want clearer authentication/processing boundaries. The lab separates raw verification, the local transaction, and response receipt. |
| [WooCommerce #69445](https://github.com/woocommerce/woocommerce/issues/69445) | Startup ping / delivery response-status handling can trigger unintended repeat attempts. The lab records transport and transactional outcomes separately. |
| [WooCommerce #59381](https://github.com/woocommerce/woocommerce/issues/59381) | Intermittent missing deliveries and transient endpoint failures complicate integration reliability. The lab explicitly cannot prove completeness and does not fabricate missing updates. |
| [WooCommerce PayPal plugin #4606](https://github.com/woocommerce/woocommerce-paypal-payments/issues/4606) | Retrying a stale event that continually fails can consume retry capacity; the project illustrates controlled stale/review dispositions on fictional product snapshots only. It includes no payments. |
| [Mollie WooCommerce #1255](https://github.com/mollie/WooCommerce/issues/1255) | A webhook handler exception may leave repeated failed responses. The lab provides reproducible local failure-after-write and missing-acknowledgement experiments, not a real payment handler. |
| [Shopify API JS #916](https://github.com/Shopify/shopify-api-js/issues/916) | A developer reported duplicate-looking order notifications; a retry was discussed as a plausible cause. This motivates distinguishing a stable delivery claim from business state; no order processing is included. |

## Provider references

- [Shopify classic webhook verification and duplicates](https://shopify.dev/docs/apps/build/webhooks/verify-deliveries): verify raw-body HMAC, stable webhook ID across retry, event ID for correlation, and acknowledgement expectations. Modern Events and Web Bot Auth are distinct and out of this lab's scope.
- [Shopify webhook delivery structure](https://shopify.dev/docs/apps/build/webhooks/delivery-structure) and [About webhooks](https://shopify.dev/docs/apps/build/webhooks): delivery headers, subscription identity and no guaranteed event ordering.
- [WooCommerce webhook REST documentation](https://developer.woocommerce.com/docs/apis/rest-api/v3/webhooks/): topic/resource/event headers, Base64 HMAC-SHA256 body signature, webhook subscription ID and delivery-log ID. WooCommerce's actual delivery retry/ping behavior is not simulated; a new delivery-log ID is not assumed to identify the same logical event.
- [WooCommerce guidance on webhook setup](https://developer.woocommerce.com/docs/best-practices/urls-and-routing/webhooks/): failure and disable behavior.
- [SQLite transaction documentation](https://sqlite.org/lang_transaction.html) informs the local atomic claim/mirror experiment. Exact-once external side effects, real delivery completeness, and provider acceptance are not established by these SQLite tests.

## Related products and differentiator

| Existing tool | Public capability and license | MirrorFence focus |
| --- | --- | --- |
| [Webhook Delivery Debugger](https://github.com/Emmanuelasika/webhook-delivery-debugger), MIT | Local controlled receiver, signed fixture sender, retries, stale signatures, duplicate/ID collision classifications, SQLite delivery evidence, payload non-retention. | Explicitly models a fictional commerce product projection, tenant scoping, equal-time ambiguity/versionless deletion, actual connection-close-after-commit, and all bounded permutations against declared state oracles. |
| [Hookdeck CLI](https://github.com/hookdeck/hookdeck-cli), Apache-2.0 | Hosted event forwarding, inspection/filtering, retry and replay tooling; integrated event gateway. | No public receiver, gateway, real inputs or arbitrary destination. Only predefined local fixture schedules and state consistency evidence. |
| [Svix Play](https://docs.svix.com/play) and [Svix CLI/webhooks](https://github.com/svix/svix-webhooks) | Inspect incoming webhooks, return custom statuses and optionally relay requests to local development; full webhook delivery service available. | No relay or arbitrary HTTP traffic inspection; run bounded product workbench experiments entirely locally. |
| [Clearinghouse](https://github.com/bowenzhu21/clearinghouse) | Synthetic payment-event ledger, durable idempotency and outbox/reconciliation design. | No financial ledger, payment, or external fulfillment; vendor-shaped product snapshots and a local visual receipt/projection explorer. |

Webhook debugging is a crowded category. This project deliberately narrows its scope to explainable local consistency experiments. These reports demonstrate a developer problem; they do not establish market size, adoption or future GitHub stars.
