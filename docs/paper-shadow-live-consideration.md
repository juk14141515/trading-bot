# Overnight research and paper/shadow nominations

The paper process stays running, including nights and weekends, but its existing
market-clock check prevents new regular-session entries while the session is
closed. Broad-market research and shadow collection also remain scheduled.
Existing daily cron jobs run historical backfill at 02:00 Arizona and overnight
evaluation at 03:00, including Saturday and Sunday. The exchange calendar still
determines outcome maturity: a weekend is not another completed trading session.
Live-position protection and health monitoring stay on at all times. This change
does not enable broker after-hours orders or replace real fills with simulations.

A separate network-isolated service reads high-scoring paper candidate reports,
the expanded research rankings (including shadow), and current intraday-shadow
plans. Each score keeps its source, scale, observation time, price session and
source hash. Scores of 80 or more are flags for review, not calibrated win odds.
Missing dates, stale/future observations, unverified calendars, unsupported
symbols, nonfinal prices and the existing $5 floor block a live re-scan handoff.
A flag can remain visible with its blocker even when it cannot nominate a stock.

Up to four eligible research names share the existing 40-name discovery budget;
the original 31 names and 20-candidate publication cap are preserved. The regular
scanner independently downloads prices and calculates its unchanged scores,
entry zones, volume and price filters. No source score, source exit, learned
threshold, cap exception or strategy approval is copied into live execution.
The running live engine can trade a resulting candidate only after its existing
signal, quote, regime/evidence, cash, exposure, loss and protection gates pass.
This permits research to influence discovery without promoting an unvalidated
paper or shadow strategy into production.

Nominations and independent scanner dispositions are recorded in scanner reports,
passive decision observations and local Markdown notes. The existing Learning
page shows flags, source scores, blockers and linked re-scan results. All research
roles and private PC input exports receive the report. The PC is not required for
the small server-side handoff; heavy future experiments can use it when available.

No live engine restart, account setting, risk limit, trading order, fractional
activation, alert destination or paper-alert unmute is part of this deployment.
