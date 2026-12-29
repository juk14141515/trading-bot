# Broker-held bracket exit reconciliation

A filled live bracket can have a `new` take-profit child and a `held` stop child.
The held stop is omitted by Alpaca's open-orders response, even with nested=true.
The filled parent's nested details retain both child identities. Reading only open
orders caused a false missing-stop alarm, a false foreign-exit failure and repeated
extra stop attempts rejected because the existing bracket reserved the shares.

Snapshots now fetch the durable broker-linked entry parent for each held symbol.
The engine permits one entry per symbol position. Only a matching, fully filled
buy bracket can supply held exits; its exact child IDs establish ownership.
Canceled, expired, rejected, filled and pending-cancel stops are not coverage.
Duplicate child IDs count once, remaining quantity excludes already filled shares,
and the separately fetched open-order state takes precedence when both views
contain a child. Failed or malformed parent reads fail closed. No relationship
is inferred from matching symbols alone. This is fixed-host GET order lookup,
not a change to the broker mutation allowlist.

If coverage is incomplete but the broker says the needed shares are reserved,
Ponder requires review without repeatedly submitting conflicting sell orders.
Genuinely available, unprotected shares still reach the existing protection path.
This does not cancel, replace or weaken native broker stops or targets, change
entry/risk limits, enable fractionals, or automatically clear a review hold.

Validation: 159 engine tests passed, including 13 new cases for hidden held legs,
parent ownership, duplicate rows, canceled stops, partial fills, bad prices,
reserved quantities, failed reads and preservation of review. A separate probe
used current broker GET responses, isolated copies of state and a hard prohibition
on broker writes. It verified exact 11-share ANGX coverage before installation.
The existing review hold is deliberately retained after deployment; clearing it
and enabling future entries are separate operator decisions. Stop execution price
and timing remain subject to broker and market conditions.

Private recovery snapshots include installed source, consistent intent/fill
ledgers and original control metadata. Rollback must not restore stale account
state or cancel existing broker exits.
