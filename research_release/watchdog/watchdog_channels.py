"""Independent per-channel acknowledgements around the existing alert policy."""
from notify_watchdog import notify, view
from notification_delivery import send_discord, send_ntfy


def notify_channels(report, previous, now, environment, force_test=False, senders=None):
    senders = senders or {'ntfy': send_ntfy, 'discord': send_discord}
    previous = previous if isinstance(previous, dict) else {}
    prior_channels = previous.get('channels', {})
    if not isinstance(prior_channels, dict):
        prior_channels = {}
    channels = {}
    for channel, setting in [('ntfy', 'NTFY_TOPIC'), ('discord', 'DISCORD_WEBHOOK_URL')]:
        legacy = previous if channel == 'ntfy' and not prior_channels else {}
        prior = prior_channels.get(channel, legacy)
        channels[channel] = notify(report, prior, now, environment.get(setting), sender=senders[channel], force_test=force_test)
    pending = any(state.get('notification_pending') or state.get('test_delivery_pending') for state in channels.values())
    statuses = [state.get('delivery', {}).get('status') for state in channels.values()]
    accepted = all(status == 'server_accepted' for status in statuses) and not pending
    return {
        'checked_at': now, 'healthy': view(report, now)['healthy'],
        'channels': channels, 'notification_pending': pending,
        'delivery': {'status': 'server_accepted' if accepted else 'pending_or_partial' if pending else 'not_due', 'device_receipt': 'unconfirmed'},
    }
