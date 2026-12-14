# Ponder button-started research sessions — prepared, not deployed

These are isolated candidates. The live dashboard, remote gateway, desktop, trading
bot and settings have not been changed by this work. No session or CUDA job was run.
This package does not install remote-desktop software or allow a remote shell.

## Controls and budgets

- Balanced: up to 30 minutes, 24 studies, 131,072 resampled paths per study, two CPU
  computation threads, 25% PyTorch GPU allocator fraction.
- Intensive: up to two hours, 96 studies, 524,288 resampled paths per study, four CPU
  computation threads, 50% PyTorch GPU allocator fraction.
- One GPU study at a time, 90-second supervisor job budget and existing 60-second
  in-workload budget. No CPU fallback, overclocking, power-limit change or attempt
  to keep utilization artificially high. Memory fractions constrain this allocator,
  not other applications or total board power. Completion counts are upper bounds,
  not promises; actual throughput requires the desktop CUDA test.
- Fixed Start Balanced / Start Intensive / Pause / Resume / Stop controls in Compute.
  Acknowledgements reuse the existing restricted outbound SSH channel and command
  expiry. No arbitrary arguments, paths, commands or executable uploads are accepted.
- Unknown/80°C-or-hotter GPU temperature, unavailable CUDA or a failed gateway exchange
  pauses the session and interrupts the active study at the next supervisor check.
  There is no automatic cooling resume. Polling/sensor/SSH latency applies; this is
  not hardware-level thermal protection or guaranteed instantaneous stopping.
- Stop retains finished outputs. Pause may rerun an unfinished study with the same
  seed. Wall-clock session expiry includes pauses. A monitor restart recovers paused,
  never automatically running. Durable command checkpoints prevent replaying an
  uncertain command. The proposed Windows Job Object contains monitor children so
  monitor termination also ends child processes; this Windows behavior is NOT yet
  verified on the actual PC.
- Existing GPU queues and sessions are mutually exclusive. Stop the legacy queue
  before starting a session. The CPU research worker is not changed or stopped;
  concurrent CPU research may reduce desktop responsiveness.

## What the studies mean

The initial workload deliberately uses the existing CUDA block-bootstrap engine,
not a new strategy optimizer. It varies blocks, random seeds, horizons of 21–504
trading sessions and daily-return haircut sensitivities. No actual future data is
available; longer horizons are resampling scenarios, not forecasts or promised
returns. Millions of paths are NOT millions of independent historical observations.
The 24-study and 96-study plans span all five horizons. CPU/GPU parity and exact
input hash/path count are checked before results count as completed.

Each result generates a dated review note containing data identity, historical
range, hypothesis, downside/median scenario results, drawdown, counterevidence and
the next suggested experiment. Notes and detailed outputs remain on the desktop
under `research_sessions/<session-id>/`. The dashboard receives only bounded session
status/counts; a full remote notebook browser is not implemented in this candidate.
At 20 archived sessions, new sessions are blocked until the operator archives old
results. Existing records are never silently deleted or presented as fresh evidence.

This is a reproducible quantitative research loop with notes, NOT autonomous
long-term AI reasoning, setup discovery or verified self-learning. It does not rank
strategies by market regime, fetch new data, call an external AI provider, change
trading rules, promote a strategy, submit orders or reuse broker credentials.

## Reviewed data prerequisite

Create `session_dataset.json` in the existing Desktop Monitor folder using
`session_dataset.example.json`. Supply 60–100,000 aligned, unique, ascending ISO
dates and fractional daily returns, a precise nonsecret source description and an
honest evidence label. Review provenance/costs/portfolio assumptions yourself before
setting `reviewed` to true. That flag and evidence class are declarations, not
independent validation. Future-dated, unordered, nonfinite and synthetic inputs are
rejected. Synthetic mechanics remain a separate GPU verification action.

No real dataset or fabricated historical returns are shipped as a ready-to-run
session. Do not add `.env`, broker credentials, private keys, paths or account IDs.

## Installation order — wait until home

1. Review and separately approve the server integration: replace only the monitor
   protocol and Command Center routes/renderer, then patch the fixed compute callback
   in `app_compute.patch`. Take new backups and verify current source hashes first.
   Keep the existing SSH gateway/forced-command restrictions. A dashboard-only reload
   is needed; no trading-service restart is needed. Authenticate every route and test
   CSRF/Origin checks and old-worker compatibility before release.
2. On the desktop identify the EXISTING Desktop Monitor folder and stop its monitor
   process. Do not run two monitor versions against the same gateway. Do not stop
   the trading bot or replace the separate CPU research worker.
3. Extract the desktop upgrade somewhere separate. From that extracted folder run:

   `./Install-Session-Upgrade.ps1 -MonitorFolder 'YOUR EXISTING DESKTOP MONITOR FOLDER' -Python 'YOUR CUDA PYTHON'`

   The installer checks the known v1 file hashes and the shared monitor lock,
   preserves backups, and copies only session/monitor source files. It refuses an
   unknown or running monitor. It does not install PyTorch, modify SSH configuration,
   copy credentials, start a process, or schedule anything. Dataset templates cannot
   start research. Existing launchers, GPU verification fixture and CUDA environment
   are retained.
4. Prepare/review the real input dataset. Use the existing Start-Desktop-Monitor
   launcher with the existing restricted worker configuration and verified CUDA
   Python. Its check requires the server schema-v2 upgrade first.
5. Verify a fresh schema-v2 desktop report, GPU name/temp, a completed CUDA parity
   study and disconnect/stop/thermal-sensor-loss behavior on the actual PC. Only then
   run a small attended session and review outputs before using Intensive.

No server files were installed or remote session requests issued while preparing
this package. A desktop that is offline or lacks the upgrade cannot start a session.

## Rollback

Desktop installer backups are `before_sessions_<UTC>/` in the existing monitor
folder, with a manifest of prior files. Stop the session and monitor, restore files
that existed and remove only added source files listed in the manifest. Keep
`research_sessions/`, results, notes and command checkpoints. Restore the server
files from the corresponding pre-release snapshot and reload only the dashboard.
Never restore an old `bot.py` or change trading configuration for this rollback.

## Validation limits

18 Python tests and 144 mocked-DOM runtime scenarios passed locally. The archive
includes the 16 self-contained desktop/protocol tests; run
`python validation/test_sessions.py` from the extracted package. The additional two
route tests and UI harness require the project checkout and are retained there.

Tests cover session budgets, pause/stop, disconnects, temperature loss, crash recovery,
data identity, partial output rejection, backwards-compatible telemetry, bounded
commands, acknowledgements, authentication and CSRF. UI tests use mocked DOMs, not
visual browser tests. All GPU process execution is mocked in automated tests. CUDA,
Windows containment, device sensors and actual throughput still require the desktop.
