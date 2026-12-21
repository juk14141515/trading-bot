# Live gate audit and fractional-share research

`gate_audit_runner.py SNAPSHOT --output REPORT` verifies a frozen snapshot's hashes before calculating retrospective diagnostics. It writes a separate report and does not import the engine, broker client, modify curated inputs or change live controls. Detailed private results are published as `audit.json` under `/srv/ponder-gate-audit` and shown on the authenticated research team page. Source and input snapshots remain under ignored, private `backups/gate_audit_*` directories.

## Confirmed live share mode

The deployed sizing function rounds down to an integer. Entry plans and recovery use whole shares, planned fill quantities are coerced to integers, and protection checks require manual review for fractional positions. The current initial ramp halves the configured risk and position caps before enough actual closed trades exist. The existing minimum order value remains unchanged.

The audit includes hypothetical $5/$10/$25/$50 reference-price sizing examples. $5/$10 fail the current $25 minimum; $25/$50 can fit current budgets mathematically for a high-priced stock. These examples do not verify asset fractionability, executable quotes, bracket compatibility, fill behavior or profitability, and do not produce order payloads.

Alpaca's current [fractional trading guide](https://docs.alpaca.markets/us/docs/fractional-trading) supports fractional quantity/notional orders for eligible assets. Its [order documentation](https://docs.alpaca.markets/us/docs/orders-at-alpaca) lists DAY support and no GTC support for fractional USD orders. These general capabilities do not establish fractional bracket/OCO support for this account. Native bracket behavior, expiry and exact protective exits must be verified independently before considering a production change. The current emergency-protection path uses GTC stops and rejects fractional positions.

## Gate and replay findings

- The deployed recent-loss loader accepts a bracket result before the full five-session return is available. A stop/target can therefore enter the comparison earlier than unresolved outcomes.
- The cache can contain the current, unfinished daily bar. Presence of `ret_5d` is insufficient: the fifth session must also be completed. The audit uses the separately published completed-session cutoff when captured, and otherwise conservatively excludes the snapshot's entire current local date.
- Removing unfinished evidence can change the actual negative-screen decision. Both a re-partitioned comparison and a fixed original partition are reported so filtering effects are not confused with a changed split boundary.
- Historical shadow data lacks distinct live final scores, entry scores and entry-zone fields. Exact live selection cannot be recovered from that history.
- The deployed split can put one session on both sides and does not purge five overlapping outcome sessions. Session averaging alone does not remove serial dependence. A purged session split and fixed five-session-block sensitivity are reported as retrospective diagnostics, not new independent validation.
- Daily outcomes omit the signal-day path and impose a five-session time exit that the live engine does not implement.
- The existing replay omits the live initial sizing ramp and uses one score in place of the full live selection rules. It is not an exact replay of the deployed engine.
- A gap-up opening above target can be checked after an intraday low-touch in the current daily outcome code. A synthetic fixture reproduces the priority defect; the audit separately counts actual affected completed observations, without claiming an effect when that count is zero.
- SIP-to-IEX fallback is not recorded in the curator's cache provenance. Point-in-time signal prices, split adjustments and corporate actions still need reconciliation.

No diagnostic variant is promoted and the live gate remains unchanged. In particular, a less-negative statistic, a cleared significance threshold or a smaller position does not establish profitable performance.

A subsequent [maturity correction and fractional protection review](maturity-correction.md) documents the calendar-verified correction under `deployment/ponder-live`, deployed after writer/reader agreement, session-aware report validation and recovery checks. Fractional execution remains blocked after a real paper-broker bracket rejection.

## Prospective observation

`ponder-gate-forward.timer` runs a network-isolated collector once per minute. Its read-only mounts contain only current scanner publications, engine health/risk observations and reviewed source files—no broker credentials. It freezes code and observer-method hashes, two sizing arms ($25/$50), and its registration time before accepting future samples. A source/method change invalidates new samples rather than silently altering the frozen arm.

The first pre-existing publication is not backfilled. Duplicate publications are not added twice. Data is explicitly labeled scanner/reference evidence, not live fills, independent trades, verified broker eligibility, or investment returns. Sizing arms retain a fixed initial half-size assumption; they do not infer the engine's future ramp state from current empty positions. Stale account inputs withhold sizing estimates. A storage bound stops new samples visibly rather than accumulating indefinitely.

The observer's scope is selection and affordability. It does not yet have independently verified post-signal, completed intraday price paths or real fill telemetry, so no forward performance is calculated or claimed. Those inputs, exact entry/exit semantics and a reviewed validation plan are prerequisites to evaluating whether either arm is better.

## Review sequence

1. Agree the exact strategy specification and reconcile entry fields, time-of-day, holding period, quotes, fees and sizing.
2. Prepare a production maturity guard using independently verified session closes; test early exits, unfinished bars, holidays, missing/nonfinite data and fixed temporal boundaries. Review its effect without changing thresholds to fit observed results.
3. Collect prospective scanner decisions and complete outcomes under the frozen specification. Retain rejected observations and negative results.
4. Verify fractional eligibility and protective-order behavior, including expiry, partial fills, exit races, duplicate/uncertain requests, restarts and outages. Broker validation requires a separately authorized test environment; no orders were placed for this audit.
5. Make a separate deployment decision. This work does not change live share mode, order minimum, risk limits, order permissions or gate configuration.
