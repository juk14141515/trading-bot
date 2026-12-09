import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'watchdog'), str(ROOT / 'patches')]
import notify_watchdog as policy

from notification_delivery import send_discord, send_ntfy
from patch_watchdog import patch_source
from watchdog_channels import notify_channels


class Response:
    def __init__(self, status=200, body=b'{"id":"test","event":"message"}'):
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.body[:size]


class Opener:
    def __init__(self, response=None, error=None):
        self.response = response or Response()
        self.error = error
        self.request = None

    def open(self, request, timeout):
        self.request = request
        if self.error:
            raise self.error
        return self.response


class DeliveryTests(unittest.TestCase):
    def test_ntfy_acknowledged(self):
        self.assertEqual(send_ntfy('test-only', 'TEST', 'Offline', Opener())['status'], 'server_accepted')

    def test_discord_wait_and_mentions_disabled(self):
        opener = Opener()
        result = send_discord('https://discord.com/api/webhooks/123/test-only?thread_id=123', 'TEST', '@everyone offline', opener)
        self.assertEqual(result['status'], 'server_accepted')
        self.assertIn('wait=true', opener.request.full_url)
        self.assertEqual(opener.request.get_header('User-agent'), 'DiscordBot (https://ponderinvestai.com, 1.0)')
        self.assertIn('thread_id=123', opener.request.full_url)
        self.assertEqual(json.loads(opener.request.data)['allowed_mentions'], {'parse': []})

    def test_http_errors_do_not_succeed(self):
        for code in (301, 400, 401, 403, 404, 429, 500, 503):
            with self.subTest(code=code):
                opener = Opener(error=HTTPError('https://example.invalid', code, 'redacted', {}, None))
                result = send_discord('https://discord.com/api/webhooks/123/test-only', 'TEST', 'Offline', opener)
                self.assertEqual(result['http_status'], code)
                self.assertNotEqual(result['status'], 'server_accepted')
                self.assertNotIn('test-only', json.dumps(result))

    def test_invalid_bodies_timeouts_and_empty_ack(self):
        for response in (Response(204, b''), Response(200, b'{}'), Response(200, b'not-json'), Response(200, b'x' * 65537)):
            self.assertNotEqual(send_ntfy('test-only', 'TEST', 'Offline', Opener(response))['status'], 'server_accepted')
        self.assertEqual(send_ntfy('test-only', 'TEST', 'Offline', Opener(error=TimeoutError()))['status'], 'unconfirmed')

    def test_invalid_destinations_block_network(self):
        for destination in ('http://discord.com/api/webhooks/123/test', 'https://evil.invalid/api/webhooks/123/test', 'https://discord.com:443/api/webhooks/123/test', 'https://user@discord.com/api/webhooks/123/test', 'https://discord.com/api/webhooks/123/test#fragment', ''):
            self.assertEqual(send_discord(destination, 'TEST', 'Offline')['status'], 'not_configured')
        self.assertEqual(send_ntfy('../bad', 'TEST', 'Offline')['status'], 'not_configured')

    def test_title_injection_and_message_length(self):
        self.assertEqual(send_ntfy('test-only', 'bad\nheader', 'Offline')['status'], 'invalid_message')
        self.assertEqual(send_discord('https://discord.com/api/webhooks/123/test', 'TEST', 'x' * 2000)['status'], 'invalid_message')


class FanoutTests(unittest.TestCase):
    def report(self, now, healthy=False):
        return {'observed_at': now, 'healthy': healthy, 'checks': {'feed': 'fresh' if healthy else 'stale'}, 'market': 'open'}

    def test_failed_channel_retries_without_duplicate_successful_channel(self):
        calls = {'ntfy': 0, 'discord': 0}

        def ntfy(*args):
            calls['ntfy'] += 1
            return {'status': 'server_accepted'}

        def discord(*args):
            calls['discord'] += 1
            return {'status': 'rejected' if calls['discord'] == 1 else 'server_accepted'}

        senders = {'ntfy': ntfy, 'discord': discord}
        state = notify_channels(self.report(1000), {}, 1000, {}, senders=senders)
        self.assertTrue(state['notification_pending'])
        state = notify_channels(self.report(1100), state, 1100, {}, senders=senders)
        self.assertEqual(calls, {'ntfy': 1, 'discord': 1})
        state = notify_channels(self.report(1301), state, 1301, {}, senders=senders)
        self.assertEqual(calls, {'ntfy': 1, 'discord': 2})
        self.assertFalse(state['notification_pending'])
        self.assertEqual(state['delivery']['status'], 'server_accepted')

    def test_healthy_initial_silent_and_recovery_once(self):
        messages = []

        def sender(destination, title, message):
            messages.append(message)
            return {'status': 'server_accepted'}

        senders = {'ntfy': sender, 'discord': sender}
        state = notify_channels(self.report(1000, True), {}, 1000, {}, senders=senders)
        self.assertEqual(messages, [])
        state = notify_channels(self.report(1400), state, 1400, {}, senders=senders)
        self.assertEqual(len(messages), 2)
        state = notify_channels(self.report(1800, True), state, 1800, {}, senders=senders)
        self.assertEqual(len(messages), 4)
        state = notify_channels(self.report(2200, True), state, 2200, {}, senders=senders)
        self.assertEqual(len(messages), 4)

    def test_no_secrets_in_persisted_state(self):
        environment = {'NTFY_TOPIC': 'private-topic', 'DISCORD_WEBHOOK_URL': 'private-webhook'}
        senders = {key: lambda *args: {'status': 'server_accepted'} for key in ('ntfy', 'discord')}
        state = notify_channels(self.report(1000), {}, 1000, environment, senders=senders)
        self.assertNotIn('private-', json.dumps(state))

    def test_patch_changes_only_notifier_wiring(self):
        source = (ROOT / 'tests/fixtures/service_runner_before_channels.py').read_text()
        result = patch_source(source)
        self.assertIn('notify_channels(report, previous', result)
        self.assertIn("if args.mode == 'observe':", result)
        self.assertIn('action = control(report, directory, public, verified, now,', result)
        with self.assertRaises(ValueError):
            patch_source(result)


if __name__ == '__main__':
    unittest.main()
