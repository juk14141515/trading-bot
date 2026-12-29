# Market alerts and research-worker inputs

The owner's existing ntfy and Discord destinations receive newly recorded live
buy/sell fills, persistent market-data failures and recovery. The observer reads
the engine's SQLite ledger in read-only mode, publishing bounded, sanitized
terminal-order records without broker credentials or original order IDs. This is
not an independent broker reconciliation: open partial fills may appear only when
the order becomes terminal. First activation baselines existing history instead
of announcing old fills as new trades. Cumulative quantity increases are deduped;
quantity corrections do not manufacture trades. No notification path places an
order or modifies engine controls.

Failures must persist for three minutes. Routine alerts wait through 21:00–07:00
America/Phoenix; existing urgent live-engine protection alerts remain separate.
The existing weekday 16:15 research recap now includes compact market coverage,
company-metric coverage and the review link. There is no second daily recap or
per-symbol progress stream. Delivery receipts are durable per channel, retry at
most three times at ten-minute intervals, and distinguish server acceptance from
unconfirmed phone display. Uncertain network acknowledgements can still duplicate
a delivery; this is not an exactly-once transport. Dot shows the market notifier's
sanitized delivery status through the existing research notification feed.

The market notifier is a separate low-priority oneshot with CPUQuota=5%,
MemoryMax=64M and at most two outbox events per run. It consumes fixed read-only
published inputs, not account APIs. Its timer runs roughly once a minute after
completion. A full outbox retains unannounced fill high-water marks for retry.

## Paper notifications

The paper simulation continues. The paper process alone sees a filtered private
`.env` through a read-only systemd bind, and systemd unsets NTFY_TOPIC and
DISCORD_WEBHOOK_URL. All other dotenv values are checked for exact equality before
installation. The shared `.env`, broker settings, entry holds and live process are
unchanged. The separate paper operations notifier was already muted and stays
muted while health checks continue.

Generate `/etc/ponder-paper-notify/quiet.env` using `paper_alert_environment.filtered`
after future shared credential rotations; validate non-notification values before
restarting the paper service. That private file must never enter Git or worker
downloads. The process mount namespace must actually lack both destination keys;
merely unsetting environment variables is insufficient because the paper code
reloads the shared dotenv file. A sanitized paper-only pause status is published
for the team. Restore paper notifications by removing only the paper mute drop-in,
daemon-reloading and restarting the paper service; do not restart the live engine.

## Research workers

The sixteen existing analytical roles now receive bounded broad-universe summaries,
company-metric coverage, source collection status, live fill observations and paper
notification status. Raw fixed-universe breadth stays distinct from rotating
broad-market discovery. News and execution review cadence is five minutes. Missing
account visibility and execution samples remain explicit research blockers.

Curated outcomes require the existing verified exchange-calendar maturity schema,
a matching calendar digest, five complete subsequent sessions and the two-hour
publication buffer. Unattested legacy outcomes are withheld rather than repaired
with invented labels. The verified full calendar also supplies chronological
purging/block calculations. This is research input validation, not a change to the
live entry gate. The observer publishes only whitelisted calendar metadata for the
research reader, preserving the private live calendar file permissions. Queue indexes support latest-note reads and ready-task selection
without repeatedly scanning growing history. They preserve existing evidence.

The downloadable Windows worker package and authenticated input ZIP include these
sources and validation changes. This does not prove an installed PC worker has
updated or that a GPU is active. Heavy backtests and GPU work remain deferred;
no new paper orders, fractional activation or live strategy changes are involved.

Validation: 82 related automated tests passed, plus authenticated dashboard and
worker/input download checks. Fixtures exercise fill deduplication, quiet hours,
per-channel retries, failure recovery, calendar attestation and indexed chronology.
No test orders or artificial fill notifications are sent to owner channels.
