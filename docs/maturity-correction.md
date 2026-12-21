# Outcome maturity correction and fractional protection review

This is a review candidate under `deployment/ponder-live`. It is **not installed** in the running engine or hourly curator. No trading settings, score floors or risk limits change. A private server snapshot and database backups precede the work. Detailed validation outputs stay in ignored `backups/`, not this public repository.

## Maturity correction

The curator uses the broker's exchange calendar rather than inferring sessions from available SPY bars. A horizon means the next five exchange sessions after the event's base session. The fifth close, including an early close, must precede observation by two hours. This publication buffer permits daily-bar publication; it does not prove that prices cannot later be revised.

Price-cache fetch time matters as well as wall-clock time. A bar fetched before the close does not become final merely because the clock advances. All five required symbol bars must be present, finite and internally consistent. Missing sessions are not skipped. Early stop/target results remain descriptive pending outcomes until the full horizon completes; this removes preferential inclusion of early-resolving trades.

New event columns record the maturity schema, final horizon date, price observation time and calendar digest. Both general evidence and promotion/recent-loss readers enforce the same guard. Legacy rows need a verified rebuild. Missing, stale, future-dated or malformed calendars produce a visible quarantine and withhold entries; cached decisions do not conceal calendar expiry. A completely absent events file retains the engine's previous explicit no-dataset policy; this is not a new requirement that a research history exist before trading.

`maturity_calendar.refresh` uses one fixed GET-only calendar endpoint, disallows redirects, bounds response size/time and atomically writes a validated calendar. The candidate curator entry point refreshes it using existing feed credentials. A still-fresh old calendar can survive a temporary request failure; one older than 72 hours cannot. No calendar publisher or engine package is deployed by this change. Calendar response authority is the broker; provider omissions, surprise closures, revisions and publisher failure remain operational risks to monitor.

The existing 60/40 split, costs, thresholds, daily exit proxy and statistics are deliberately retained to isolate this correction. The split still shares a session and has overlapping outcomes. Historical selection still lacks distinct live score/entry-zone fields. There is still a five-session time exit in the proxy and no equivalent live exit. This correction does not certify profitable performance or an exact replay.

The legacy point-in-time replay used an eight-calendar-day shortcut and cannot safely consume the new attestations as historical availability. Its candidate path now fails explicitly instead of publishing an apparently valid performance report with silently neutral or blocked gates. Dependent replay/stop-study publication requires separately rebuilding and validating session-aware historical availability. Production replay is untouched.

## Offline validation

`python gate_maturity_validate.py SNAPSHOT --calendar CALENDAR_JSON --output PRIVATE_REPORT_JSON` verifies frozen input hashes, recomputes outcomes from frozen prices with the candidate writer, and passes them through the candidate promotion and evidence readers. It checks row-level agreement, actual completed horizons, the unchanged split and a fixed original boundary. It writes only temporary files and the specified report; it imports no engine runner, loads no credentials and makes no network requests.

Unit and integration cases cover early exits, unfinished bars, a preclose cache observed after the clock advances, missing/invalid prices, holidays/weekends, early closes, stale/future/duplicate calendars, nonfinite values, attestation mismatch, cache expiry, legacy-data quarantine and the replay guard. Existing gate/control/risk tests run alongside them. Calendar fixtures are explicitly synthetic; actual holiday/early-close rules are independently checked against the fetched provider calendar and NYSE schedule.

## Fractional protection result: blocked

GET-only live asset metadata confirms MU and SPY are active, tradable and fractionable. This is asset eligibility, not confirmation of this account's support for native fractional brackets/OCO orders.

Alpaca's [fractional guide](https://docs.alpaca.markets/us/docs/fractional-trading) lists DAY market/limit/stop/stop-limit orders and nine-decimal share quantities. Its [order table](https://docs.alpaca.markets/us/docs/orders-at-alpaca) excludes GTC for fractional USD orders. Ponder's fallback stop is GTC and its plans/fills/intents assume integer shares. General bracket documentation does not establish fractional bracket support. No submission, cancellation, replacement or test trade was attempted.

Offline checks confirm fractional positions (including partial-fill remainders and expired-stop/restart scenarios) fail exact-protection readiness and require manual handling, even if a fractional stop appears to cover them. Oversized/conflicting stops do not create another exit. A discovered fractional stop shortfall on an integer position could previously round down to a zero-quantity repair order. The candidate now requests manual review before creating an intent or order in that case. Whole-share protection, uncertain-request reconciliation and normal bracket behavior retain their existing tests.

Before fractional execution can be considered, separately establish native bracket/OCO support and lifecycle semantics in an authorized paper environment: fractional entry and partial fills; protected remainder before full parent fill; DAY expiry; cancellation/replace races; quantity precision; rejection/uncertain submissions; restarts/outages; no oversell or duplicate exits; and position reconciliation. Broker acceptance alone is insufficient. A design that relies on renewing DAY stops cannot claim continuous unattended overnight protection. No fractional mode is enabled or proposed for deployment here.

## Deployment boundary

Review the maturity patch independently of fractional execution. Before any live installation, rebuild a separate candidate dataset, compare decisions and publisher failure behavior, validate dependent reporting, and preserve rollback source/data/service definitions. The proposed patch changes entry eligibility and must not be copied into the live package or its live research directory as part of this validation. A live-source change would intentionally invalidate the currently frozen forward-observation arm; retain that history and register a separately reviewed arm if deployment is authorized later.
