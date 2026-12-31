# Strategy follow-up and maturity repair

The 2026-12-30 curator reported 4,651 valid rows and zero mature outcomes. Its
exchange calendar held the wall clock from before price collection. Downloads
finishing more than one second later were rejected as future observations, causing
legitimate historical outcomes to disappear until a later cache-only rebuild.

The curator now revalidates the same exchange calendar against trusted wall time
after collection. Original price observation timestamps remain unchanged. Future
cache timestamps, incomplete five-session horizons and prices observed before the
two-hour publication buffer still fail. A later processing clock never makes old
pre-buffer observations final. The manifest separates analysis start and completion.

Promotion reports hash the exact CSV bytes they parse and record the calendar
digest. The existing Learning review now compares source-matched reports, exposes
formal failures, recommends research priorities and shows visible frozen-forward
sample sizes without summing correlated trials. The formal promotion method and
purged retrospective audit remain separate. Historical family names do not verify
actual earnings catalysts or establish an exact replay of the current live scanner.

A private cached-data preview recovered 4,568 mature modeled events. The formal
screen returned WATCH for earnings reactions, ETFs and gaps; REJECTED for daytrade
and shadow setups; and INSUFFICIENT for IPO, small-cap and large-cap pullbacks.
Earnings and ETF histories warrant continued frozen forward review, not deployment.
No family passed every formal live-promotion criterion. Weak families remain visible
as controls/rework subjects; small samples require more observations. Existing
experiments are preserved, not re-registered with old history counted as new.

No approval list, strategy threshold, risk limit, scanner selection or live order
is changed. Corrected evidence is allowed to flow through the existing gate; its
preview remained Neutral with the existing +4 score adjustment and no global block.
The live engine process is not restarted by curator/report installation.

The candidate feed is separate from the historical event table. The paper scanner
stops producing candidates outside market hours. On a broker-confirmed closed
market, the dashboard labels a stale/missing candidate feed WAIT and states it must
refresh before another entry. It remains FAIL during an open market. The underlying
feed check is not bypassed or marked passing.

Recovery includes the old events, calendar, manifest, promotion report, price cache
and installed curator sources. Regression tests reproduce a delayed successful
fetch, retain rejection of truly future data, and retain publication-buffer checks.
