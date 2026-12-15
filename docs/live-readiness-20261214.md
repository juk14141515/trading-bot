# Server recovery and readiness, December 14, 2026 (Phoenix)

The server is authoritative. The recovery branch preserves its current source and
external deployment modules. A private file-level recovery archive and consistent
SQLite copies are stored under `backups/server_recovery_20261214T231624Z/`.
The backup contains secrets and must never be uploaded to the public repository.
It is not an atomic machine snapshot or proof of a full-system restore.

## Completed server work

* Preserved the server code before repairs and verified the published Git tree.
* Exported the deployed research gateway, market-data publisher, watchdog and
  separate live-engine source, plus the available Windows distributions.
* Corrected paper-monitor alert wording. The entry-hold reason remains visible;
  this monitor makes no claim that the separate live engine is disabled.
* Made scheduler inspection and dry runs non-writing by default. `--write-status`
  is the explicit opt-in; actual job runs continue to persist their status.
* Updated the cron installer to reproduce the deployed UTC schedule and replace
  either historical managed block. The installed crontab was not changed.
* Added slow-endpoint logging without request bodies, cookies or query parameters.
  The observed Gunicorn timeout has not been reproduced or explained. Do not
  treat successful health checks as resolution of that incident.
* Added PC connection polling, readable last-contact times, pending/expired command
  status and offline guidance. No research commands were sent.

## Remaining readiness work

1. **Windows reconnection:** both worker and hardware-monitor receipts stopped at
   04:04 UTC on October 26 (21:04 Phoenix, October 25). The last monitor session
   failed with `GPU study failed; inspect local result log`. The server cannot
   identify the CUDA failure or restart an inaccessible workstation.
2. **Dashboard timeout:** inspect new slow-endpoint logs and any future Gunicorn
   timeout with host memory/OOM evidence. The machine has about 1 GB RAM; the
   original generic SIGKILL message alone does not prove an OOM kill.
3. **Market-open verification:** verify the candidate file is refreshed within the
   live engine's existing 900-second maximum age during the next market session.
   Current candidates were last written at 21:51 UTC after Monday's market close.
   After-hours staleness does not establish an intraday feed failure.
4. **Evidence review:** the engine's recent-holdout evidence gate blocked entries
   during Monday's session. Review event provenance, out-of-sample construction,
   modeled costs and effective independent samples. No gate thresholds or live
   settings were changed to override that result. No tested outcome guarantees
   future profitability.
   A read-only recomputation reproduces the gate: 463 holdout events across 57
   sessions (September 23–December 11), mean -1.53%, win rate 38.2%, profit factor
   0.51 and session-clustered t=-3.23. These are modeled daily-bar outcomes after
   assumed costs, not realized live returns. Five-session outcomes overlap and
   repeatedly inspected holdouts are not untouched validation data.
5. **Paper hold:** review the existing operator-owned entry hold separately from
   live-engine readiness. It was retained. Correct notification wording does not
   clear the hold or establish that the services are healthy.

## Windows inspection

On the PC, identify the existing worker and monitor folders. Keep existing results,
reviews and configuration in place. Run the inspection script from PowerShell:

```powershell
./Inspect-Research-PC.ps1 -WorkerFolder 'D:\ddd\PonderResearchWorker-Windows-v1' -MonitorFolder 'YOUR EXISTING MONITOR FOLDER'
```

It only inspects local files/processes and prints a bounded summary of source
hashes and fixed failure categories. It sends no commands and exports no raw logs
or configuration. Check the reported identity/known-hosts file existence and inspect
the latest local GPU/monitor log yourself before restarting anything. Review source
hashes against the actual installed version; the prepared packages are not proof
of what is installed. Do not run two monitor instances against the same gateway.

Reconnection is complete only after fresh worker **and** hardware receipts appear,
the installed version is identified, and an attended CUDA parity study and safe
disconnect/stop behavior are verified on the physical PC. The diagnostic script
has not been executed on Windows from this server session.

## Validation

* Five offline Python regression tests cover non-writing inspection, scoped,
  actionable, rate-limited paper alerts with mocked senders, and repeat cron
  installation using a fake crontab (including preservation of nightly backfill).
* Six mocked-DOM scenarios cover disconnected, connected, pending, expired,
  accepted and failed worker-status updates. These are not visual browser tests.
* The packaged Windows session suite passes all 16 tests; CUDA/Windows behavior
  remains unverified on the PC.
* The preserved live-engine suite passes 117 tests using fake brokers and temp
  state. Existing unclosed-file ResourceWarnings remain in that suite.
* Eleven authenticated dashboard page/API GET probes passed before and after the
  dashboard-only reload. Post-reload response times were 0.004–0.849 seconds.
  No trading mutation endpoint was invoked.

The trading services, live engine source, live control state, `.env`, and `bot.py`
were not changed by these readiness repairs. The live engine was not restarted.
