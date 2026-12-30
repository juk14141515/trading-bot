# Evidence-learning review

The learning collector is a standard-library, network-isolated research service.
It does not import a broker client, credentials, the live engine, or parameter
writers. Its durable SQLite journal preserves first-seen scanner cohorts,
operational rejection facts, completed buy-fill episodes, final modeled outcomes
and prior report revisions. Existing weekly score-floor learning and frozen
research-team experiments remain separate; no API/LLM is needed for this numeric
workflow. This is evidence collection and proposal evaluation, not a claim that
an edge has been learned or automatically deployed.

`/command/learning` shows Saturday findings, live evidence, prospective scanner
cohorts, operational lessons, historical setup-family comparisons and the proposed
cap exception. The JSON endpoint is authenticated and private/no-store. Current
reports also feed the research lead, the Windows input export and the existing
combined daily recap. No additional daily alert or trade is created.

## Chronology and evidence

The original immutable scanner database remains the raw source. A durable cursor
imports up to 200 observations per run and freezes the first symbol/reference-
session/decision/observation-day cohort. Multiple cohorts and overlapping horizons
remain correlated, not independent trade samples. New scanner observations retain
market-regime background and its source timestamp, explicitly without asserting
that the live engine used that context. Unknown historical context stays unknown.

Opportunity outcomes use the existing five-future-session model, two-hour
publication buffer and source-price observation time. Complete horizons are
mandatory even when a stop/target touched early. At most 40 due cases are evaluated
per run; failed/stale histories rotate on a six-hour retry interval rather than
starving later cases. Missing prices and incomplete outcomes are not zero returns.
The price observation time and calendar digest accompany each stored outcome.
Scanner skips and watches are potential daily proxies, not verified executable
trades missed by the live engine.

Actual learning counts completed buy-fill episodes, not partial-exit fragments.
Unreconciled/truncated or undated live ledgers withhold counts. Fees remain
unreconciled. Only entries after journal registration count as new forward live
evidence. Existing old trials are not made independent by giving them a new name.
Operational rejection counts are incidents, not losing sales or training returns.
A reserved-share rejection points to reconciliation/ownership checks, not to
weakening stop protection. Current engine health must verify any earlier repair.

## Weekend and historical studies

The self-review is Saturday 10:00 Arizona, followed by the score-floor proposal
review at 10:30. Sunday 05:00 is a scheduler inspection, not the same study.
Saturday results are selected from the durable learning log; a later daily run
does not silently replace the archived weekend result.

The daily replay timer moves from 22:30 to 23:15 UTC. In winter the market's
21:00 UTC close plus the two-hour finality buffer ends at 23:00. 23:15 clears the
buffer in both DST regimes and after early closes. This changes research timing
only. Existing historical publication-vintage and exact-intraday limitations remain.

All setup families are retained, including weak/negative results and families
with no usable outcomes. The audit requires the production maturity attestation,
deduplicates within family, uses chronological 60/40 partitions with a five-
exchange-session purge, and reports June–August 2025 and 2026 separately. Review
means are per-event daily proxies, not portfolio returns. Cost sensitivity uses
0.10%, 0.25% and 0.50% round trip. Session-t figures are descriptive heuristics;
correlation, reused history and missing original publication-time data prevent
claims of calibrated win probabilities or deployment approval. Family labels do
not verify a company's earnings/news catalyst.

The old paper CSV is a distinct local journal, not a broker-reconciled ledger.
Its exit labels can differ from linked entry labels, and paired quantities can
differ because of partial exits or missing prior inventory. Reported sell P/L is
not assumed to represent complete round trips, personal returns or tax figures.
The requested finance ledger/charts/tax-oriented export remains a later task;
it must reconcile broker fills, cash flows, fees and cost-basis adjustments first.

## Both cap exceptions remain an experiment

The owner requested evaluating both the normal three-trades-per-day cap and
three-open-position cap. The initial research scenario permits at most one extra
entry per day and ceilings of four trades/four positions. Experimental scores are
84 final / 90 entry for pullbacks, or 88 final / 75 entry for healthy trends,
with their current raw-score ceilings enforced. The current formula cannot reach
95 or 100; the earlier research placeholder was corrected before deployment.
These are initial experimental values, not learned probabilities. Evidence of
liquidity/spread, an attributable thesis, regime alignment and freshness is also
required by the scenario. Unknown
cash, exposure, position-risk, loss-halt or stop-coverage checks reject a scenario,
as do nonfinite scores, a second exception and RED/non-GREEN health.

The scenario function has no execution connection and always reports live_enabled
false. Existing live caps remain three. Cost-aware out-of-sample comparisons,
independent forward trade episodes and contemporaneous score/regime coverage are
required before considering live integration. Higher scores never override the
remaining hard controls.

## Operations

The collector runs roughly every fifteen minutes, CPUQuota 5%, MemoryMax 128M,
Nice 15, bounded inputs and no network. Heavy/GPU studies remain deferred. Private
source, data, installed-service and database snapshots preserve recovery. Removing
the learning timer stops collection; it must not change live positions or settings.

## Additional source and position-policy staging

A separate credential-free collector registers 20 official public-release feeds
from 11 publisher groups, with bounded four-feed polling, conditional requests,
original publication timestamps and explicit failures. Sources include central
banks, BLS/BEA, EIA, SEC, FDA, DOL and NASA. The catalog is not 20 independent quote
providers; several feeds share a publisher. Existing Alpaca/Yahoo price adapters
and Finnhub company/news adapters remain distinct. Defense-contract monitoring is
an explicit reference awaiting its own adapter. New release feeds are research
inputs, not live score votes. Provider collection successes measure availability,
not the accuracy of a directional market prediction.

The scoring inventory statically reads the current source instead of importing
the live engine. It documents technical weights, actual entry-zone branches,
limits and time-in-force. Raw-score ceilings are shown only while the audited
entry/trend-rule signature still matches. Company news and valuation are not
secretly treated as direct final-score components; broad-news regime effects are
identified separately. More evidence is proposed and its missing publication-
time history stays explicit.

A fifteen-minute position review uses verified observer balances/positions and
completed candles. Expiry is not a sell instruction; a longer-term thesis is not
invented from a losing short-term entry. Recommendations remain separate from
orders, and current DAY-expiry issues are visible. The independent, owner-authorized future-native-GTC fix was deployed on
2026-12-30 after regression, paper acceptance and fresh protection checks. The
learning rollout itself changes no live scoring or exit decisions. Existing
replacement GTC stops were retained, while expired profit targets were not
restored. See docs/exit-persistence-proposal.md for scope and limitations.

Each of ten components has an evidence/test/promotion contract. This is a staged
framework; outcome attribution and independent forward evidence are still needed
before claiming an adaptively trained news/regime/exit model. Near-win labels are
withheld where daily bars cannot establish ordering; pending/favorable open
positions are not training wins. Durable report snapshots use zlib-compressed
JSON in SQLite and preserve prior revisions without heartbeat-only revisions.

New public-release polling has a 32 MB/day response-payload budget (not a claim
about the host's remaining traffic allowance), and HTTP 403 responses have a
six-hour cooldown. A collection budget or access refusal does not supply a missing
news score or count as corroboration. Already available legacy price/news feeds
remain unchanged.
