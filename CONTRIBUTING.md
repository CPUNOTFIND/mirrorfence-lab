# Contributing

Run `python -m unittest discover -s tests -v` and
`python -m mirrorfence check`. Browser integration is optional; see README.

Use small fictional product-only fixtures, specific protocol documentation,
and independently declared expected state. Preserve the distinction between
body signature checks, route binding, local transaction outcome, and observed
HTTP response. A new scenario must never request a real merchant account,
provider secret, arbitrary webhook destination, transaction, or live data.

Do not widen the local-only receiver or add arbitrary raw body capture. Keep
reports free of raw headers/bodies/signing keys and keep failure stages honest.
