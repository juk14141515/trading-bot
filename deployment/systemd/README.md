# Paper operations notification override

The operator requested disabling the repeated paper-only notices on December 15,
2026. The existing paper entry-review hold is retained. Occasional stale paper
reports and that hold can otherwise alternate the notification fingerprint and
produce repeated notices without a new trading incident.

`ponder-operations-alerts.service.d/99-paper-notifications-disabled.conf` is deployed
at the same relative path under `/etc/systemd/system/`. It removes `NTFY_TOPIC` and
`DISCORD_WEBHOOK_URL` from **only** the paper notifier's environment, after its
environment file is loaded. Both existing notification transports return
`not_configured` without making a request when their destination is absent.

The paper notifier service and its timer continue running because its execution
also performs entry-control checks. The observer, paper entry holds, shared
credential file, live engine, live alerts and trading settings are unchanged.
Do not disable the observer or clear an entry hold to silence notifications.

A targeted private backup is stored at
`backups/paper_alert_mute_20261215T084409Z/`, alongside the earlier server recovery
snapshot. It includes the original unit, drop-ins and notification state.

Validation: both transports were exercised offline with destinations absent and
the network transport mocked to fail if invoked. The deployed notifier then
completed successfully with the override loaded. Paper observer/notifier timers,
the live service and live watchdog timer remained active; live source/settings
hashes and all three trading/dashboard main process IDs were unchanged.

To restore paper notifications, remove only the `99-paper-notifications-disabled.conf`
override and run `sudo systemctl daemon-reload`. The existing timer remains enabled
and uses the unchanged private environment file on its next execution. No trading
restart, credential change or entry-hold change is required.
