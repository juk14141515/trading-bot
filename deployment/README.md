# Server source recovery

This export preserves the December 14, 2026 server as the source of truth.
`source-manifest.json` identifies the original external paths and SHA-256 hashes.
Copies here are versioned source; services still run from their original paths.
Do not copy these files over an installation without reviewing and testing changes.

* `research-control`: SSH research protocols and dashboard PC views from `/opt/ponder-research-control`.
* `research-data`: isolated market-data publisher from `/opt/ponder-research-data`.
* `watchdog`: operational monitoring and notification source from `/opt/ponder-watchdog`.
* `ponder-live`: separate live-engine source and existing tests. Captured without changing live settings.
* `windows`: source from the three packages available on the server. These are prepared distributions,
  not confirmation of the installed desktop worker version. Review their README files before use.

Credentials, signing keys, databases, account state and local backups are deliberately excluded.
They are in the private server recovery snapshot. The snapshot includes systemd configuration,
cron, the Python environment, Git history and consistent SQLite backups.

The old repository also tracks a virtualenv and historical backup files; those pre-existing files
are retained in the recovery baseline to avoid changing the historical tree during recovery.
