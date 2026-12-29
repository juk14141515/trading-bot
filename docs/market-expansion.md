# Broad-market discovery and bounded live selection

The fixed 31-symbol scanner can now receive up to 40 additional discovery names
per refresh. Its published feed contains at most 20 candidates: quality leaders
plus affordable alternatives. The live engine still independently applies its
existing signal, research, quote-drift, cash, position and loss checks. This
deployment does not change execution, whole-share sizing, portfolio limits or
fractional support. Fractional development was paused by the owner and its
inactive candidate is preserved privately outside the published source tree.

## Coverage and data

`research_market_watch.py` discovers supported active, tradable US exchange-listed
equities through the existing Alpaca account and advances through up to 100 new
universe entries per bounded batch. It also refreshes up to 20 current live
shortlist names and SPY, for at most 121 distinct requested symbols. This includes ETFs; the count is not a count of operating companies
and does not cover every worldwide or OTC stock. A persistent cursor traverses
the whole eligible list. Daily asset-list refreshes preserve the cursor rather
than restarting from the alphabet's beginning. The timer waits one minute after
completion of each run; provider latency and failures extend initial coverage.

The collector uses split-adjusted IEX daily bars, an actual exchange calendar and
a two-hour close buffer. Missing sessions, stale history, new-listing history and
incompatible analysis versions remain visible in coverage counts. They are not
silently filled. IEX volume is single-exchange volume, not consolidated liquidity.
Current raw OHLCV, chart points, source hashes and collection times are retained
per symbol. Historical revisions and present-day listing selection prevent a
claim of a point-in-time, survivorship-free backtest.

Research ranks cover short (22+ completed bars), medium (127+) and long (252+)
horizons. The report includes moving averages, session returns, simple RSI/ATR,
relative strength and observed drawdown. An unavailable longer horizon stays null.
The fixed technical ranks are unvalidated heuristics, not expected returns,
confidence percentages or fundamental valuations. Analysis-version labels keep
old and revised heuristics out of the same ranked pool.

## Live candidate selection

The existing Yahoo-based scoring weights and entry zones are preserved. Live
shortlist names are re-evaluated through that existing data path; an IEX volume
observation is never substituted for the existing volume threshold. There must
now be at least 20 clean daily bars for the 20-session trend rule. A completed
session supplied by discovery lets the refresh include the latest completed
daily bar without including the current unfinished session.

The original $5 live price floor and 1,000,000-share average-volume floor remain.
Below-$5 symbols can appear in the discovery price bands but are research-only
under this rollout. The affordable basket uses a conservative 12.5%-of-equity
reference-price heuristic for initial half-size discovery; it cannot authorize
an order or override the engine's actual current sizing. Signal file publication
is atomic, candidate count is bounded, and overlapping main-script refreshes are
locked. Existing legacy names remain available when discovery is stale.

The authenticated `/command/watch` page displays actual coverage, horizon and
price-band lists, historical charts and company evidence. These research ranks
are not additional live score overrides. A large technical rank does not relax
any portfolio limit.

## News, company evidence and review notes

The existing news publisher now polls every three minutes. It uses the existing
Finnhub general, forex and merger feeds plus official Federal Reserve and ECB
RSS. Each source reports its collection result separately. Original publication
times are preserved; future/stale articles and unsafe links are withheld. The
importance score is an attention priority, not bullishness or proof of a claim.
This is wider coverage, not a complete real-time worldwide wire service.

`research_valuation_refresh.py` collects at most five companies per run using the
existing Finnhub profile, basic-financial and company-news entitlement. The
current live shortlist is prioritized through a read-only systemd bind mount.
Current multiples, margins and leverage are displayed with source/observation
labels. Vendor market-cap/share-count unit conversion remains unverified, so no
company-size classification is inferred. Intrinsic valuation and investment
return probability remain unknown. A period-end date is never treated as the
date a financial metric became publicly available.

The scanner writes private Markdown under `research_vault/Daily`, using Arizona
dates, with candidate/watch/skip reasons and available source links. An
authenticated ZIP export is compatible with Obsidian. It does not connect a
Windows vault or establish that a candidate became a broker order. The vault,
provider data, credentials and recovery files are excluded from Git.

## Validation and operations

The deployed watch page passed a real authenticated browser check for chart
rendering, horizon/price filters, mobile overflow and private-vault download,
with zero page errors and zero mutating browser requests. The existing team,
live, health and PC-status dashboard endpoints remained reachable.

There are 22 focused market/news/valuation/integration tests. A broader related
57-test run also passed; the focused tests are included in that total, not added
to it. Same-input legacy-rule equivalence passed on 168 frozen historical IEX
OHLCV examples across eight symbols and 21 sessions between June and December.
This checks score/eligibility preservation; it is not a Yahoo-feed replay or a
proof of profitability, expanded historical universe membership or actual fills.

The collector, valuation and news units are read-only against providers. No order
endpoint is implemented in them. The live engine was not restarted or replaced
for this deployment. Recovery copies preserve the previous service definitions
and publisher, and the fixed legacy scanner remains the discovery fallback.
New valuation/news models cannot honestly be backtested without historical
publication vintages; no such validation or automatic strategy promotion is
claimed by this expansion.

The additional authenticated decision/candle page and passive outcome tracking
are described in [market-review.md](market-review.md). They do not change order
execution or interpret missing historical maturity metadata as a win or loss.
