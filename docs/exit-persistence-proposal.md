# Live exit persistence: future native GTC brackets

Read-only broker verification found native whole-share brackets whose child
orders used time_in_force=day and expired at that session's close. The exact
positions, prices and broker identities are preserved only in private diagnostic
snapshots. DAY expiry does not sell the underlying shares. The current engine
can attempt a GTC replacement stop after missing protection appears, but that
transition is not persistent protection and does not preserve an expired profit
target.

Deployed on 2026-12-30 after owner authorization and guarded checks, the one-line
patch changes only future native whole-share
bracket time_in_force from day to gtc. Quantity, stop/target prices, entry rules,
position/daily caps and loss/exposure limits are unchanged. Alpaca documents native
brackets with day or gtc; existing filled DAY orders are not modified by changing
future-entry code. Automated regressions passed (159 engine tests and 30 focused checks). An
account-pinned paper test accepted an unfilled whole-share GTC bracket with both
GTC child types; cancellation left no paper positions or open orders. This checks
acceptance and cleanup, not a filled-order migration or guaranteed execution.

Sources:
- https://docs.alpaca.markets/us/docs/orders-at-alpaca
- https://docs.alpaca.markets/us/reference/patchorderbyorderid-1

For current holdings, do not assume an atomic DAY-to-GTC modification is supported
for bracket children. The bracket documentation explicitly describes price/stop
replacement, while the generic replace endpoint also lists TIF. This needs an
account-specific paper lifecycle test before live use. A success response alone
is insufficient; replacement may lose a race with a fill.

Do not cancel one child casually: cancellation can cancel the sibling too. A
cancel-and-new-OCO migration can create a protection gap, race partial fills, and
introduce new order identities that must be durably registered and recognized by
the engine. Its held stop also needs verified ownership/coverage, not merely a
visible take-profit order. The engine's protect routine runs even when PAUSED,
so an external migration must coordinate against it rather than just assume that
pausing entries stops reconciliation.

Before any current-order migration: pin the account; recheck current quantities,
trade/clock freshness, linked child states and prices; preserve a recovery record;
prove the replacement lifecycle in paper; obtain explicit authorization; prevent
competing protection writes; make narrowly scoped, durable and idempotent order
requests; verify final native GTC exit coverage for actual remaining quantities.
On uncertainty, keep new entries blocked and require review. Do not flatten the
account or widen stops as a side effect. No current-order migration, cancellation or discretionary sell was performed.
Existing replacement GTC stops were retained. After fresh exact-coverage and
blocking checks passed, the resolved review was cleared and entries resumed.
The earlier expired profit targets were not restored. A private recovery snapshot
preserves the previous engine source, control state and databases.

GTC is persistence across sessions, not guaranteed overnight/extended-hours
execution or a guaranteed stop fill price. A holding policy is separate: expiry
is not an exit signal; supported trend/thesis/risk evidence and a review date are
required for holding longer. Current entries did not capture long-term theses.
The staged position supervisor remains recommendation-only until validated.
