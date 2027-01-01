# Existing regime source repair

The existing live entry regime now reads the credential-isolated Finnhub General snapshot. The 40-feed RSS desk stays research-only. No new source votes, weights, entry thresholds, risk limits or exit actions are introduced. The original keyword heuristic is retained, including summary/related-derived flags; flags are not probability estimates.

Provider completion time, report time and original publication time are validated independently. Articles older than 48 hours, future-dated articles, unsafe URLs and unverified-language headlines do not contribute. A dedicated per-feed General array prevents other feeds from crowding it out. The old standalone June brief is ignored. Daily and intraday context require observed times and broker-calendar session dates. Intraday price requests include the current session. Daily context is not a streaming quote.

If required inputs are unavailable, the published report explicitly declares `data_unavailable` and the existing Neutral score 45 fallback. This is not a no-risk finding: the native gate still applies its existing +4 floor adjustment below 55 and blocks below 35. The adapter cannot submit orders. Original source snapshot hashes and rejection counts support inspection.

## Deployment and verification

Preserve source and published reports before activation. Install `research_news_refresh.py`, `research_news_runner.py` and `news_terms.py` in `/opt/ponder-research-news`, preserving its existing EnvironmentFile. Install `regime_inputs.py`, `regime_inputs_runner.py` and `news_terms.py` in `/opt/ponder-regime-inputs`; enable the supplied isolated oneshot/timer. It has no network, no broker credential access and only the research publication directory writable. Refresh the existing market-intelligence producer to populate dates, then verify `inputs_ready`, provider times, session dates and fallback disclosures. The native live process requires no restart.

The News Desk separately discloses RSS budget pauses and the existing General source status. Review Bin retains an input-verification issue while a fresh regime report declares unavailable inputs. Increasing RSS budget or adding sources to live logic is outside this change.

Rollback: stop and disable `ponder-regime-inputs.timer`, restore the saved news service, installed publisher files and source commit, then restore the saved regime publication only after assessing its age. The archived June brief must never be represented as fresh. Prefer an explicitly disclosed Neutral 45 fallback over reintroducing stale headlines. Never cancel or alter broker exits as part of this rollback.
