import copy
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "stage"))
from ponder_transition.accounts import AccountMonitor, CollectionUnavailable, ReadOnlyAlpaca, account_reference, configuration, money
from ponder_transition.lab_worker import connect, enqueue, gathered_catalog, jobs, work
from ponder_transition.monitor_worker import observe
from ponder_transition.research import build_report, run_once, simulate, validate_dataset
from ponder_transition.storage import dataset_path, save_json
from ponder_transition.web import register
from flask import Flask, redirect, request, session


def profile(enabled=True):
    return {"schema": 1, "mode": "live_observe", "enabled": enabled,
            "expected_account_ref": account_reference("test-live-account"), "funding_intent_usd": "500"}


class FakeBroker:
    def __init__(self, failure=None, identifier="test-live-account", change_identity=False):
        self.failure, self.identifier, self.change_identity = failure, identifier, change_identity
        self.calls, self.account_reads = [], 0

    def get(self, resource, period="1M"):
        self.calls.append(resource)
        if resource == self.failure:
            raise RuntimeError("private exception must not escape")
        if resource == "account":
            self.account_reads += 1
            identifier = "different" if self.change_identity and self.account_reads > 1 else self.identifier
            return {"id": identifier, "equity": "0", "cash": "0", "buying_power": "0", "trading_blocked": False, "account_blocked": False}
        if resource == "history":
            return {"timestamp": [], "equity": []}
        return []


def dataset(start=datetime(2020, 1, 1, tzinfo=timezone.utc), count=360, constant=False):
    bars = []
    for index in range(count):
        price = 100 if constant else 100 + 9 * math.sin(index / 2.0) + 0.01 * index
        opening = start + timedelta(days=index)
        closing = opening + timedelta(hours=6)
        bars.append({"open_time": opening.isoformat(), "close_time": closing.isoformat(),
                     "available_at": closing.isoformat(), "open": price, "high": price + 2,
                     "low": price - 2, "close": price + 0.5})
    return {"schema": 1, "symbol": "SYNTHETIC_TEST_ONLY", "provider": "synthetic_test_fixture",
            "feed": "none", "adjustment": "none", "availability_basis": "historical_bar_close_assumption", "bars": bars}


class AccountTests(unittest.TestCase):
    def test_disabled_monitor_does_not_construct_transport(self):
        def forbidden(mode):
            self.fail("Disabled monitor accessed credentials")
        self.assertEqual(AccountMonitor(profile(False), forbidden).snapshot()["status"], "MONITOR_DISABLED")

    def test_unpinned_monitor_does_not_construct_transport(self):
        config = profile(); config["expected_account_ref"] = None
        self.assertEqual(AccountMonitor(config, lambda _: self.fail("Network access")).snapshot()["status"], "ACCOUNT_PIN_REQUIRED")

    def test_verified_zero_is_not_planned_funding(self):
        broker = FakeBroker()
        result = AccountMonitor(profile(), lambda _: broker).snapshot()
        self.assertEqual(result["account"]["cash"], "0")
        self.assertEqual(result["funding_intent_usd"], "500")
        self.assertTrue(result["positions_known"])
        self.assertEqual(result["positions"], [])
        self.assertFalse(result["execution_enabled"])

    def test_wrong_account_never_exposes_values_or_requests_positions(self):
        broker = FakeBroker(identifier="paper-account")
        result = AccountMonitor(profile(), lambda _: broker).snapshot()
        self.assertEqual(result["status"], "ACCOUNT_IDENTITY_MISMATCH")
        self.assertIsNone(result["account"])
        self.assertEqual(broker.calls, ["account"])

    def test_account_switch_mid_collection_discards_all_account_values(self):
        result = AccountMonitor(profile(), lambda _: FakeBroker(change_identity=True)).snapshot()
        self.assertFalse(result["identity_verified"])
        for field in ("account", "positions", "open_orders", "history"):
            self.assertIsNone(result[field])

    def test_broker_failure_is_unknown_not_zero(self):
        result = AccountMonitor(profile(), lambda _: FakeBroker(failure="positions")).snapshot()
        self.assertEqual(result["status"], "PARTIAL")
        self.assertFalse(result["positions_known"])
        self.assertIsNone(result["positions"])
        self.assertNotIn("private exception", json.dumps(result))

    def test_auth_failure_exposes_no_cached_account(self):
        result = AccountMonitor(profile(), lambda _: FakeBroker(failure="account")).snapshot()
        self.assertIsNone(result["account"])
        self.assertFalse(result["connected"])

    def test_all_position_asset_classes_are_observed_without_execution(self):
        class PositionBroker(FakeBroker):
            def get(self, resource, period="1M"):
                if resource == "positions":
                    return [{"symbol": symbol, "asset_class": asset, "side": "long", "qty": "1", "market_value": "10", "avg_entry_price": "9", "current_price": "10", "unrealized_pl": "1"} for symbol, asset in (("AAPL", "us_equity"), ("BTCUSD", "crypto"), ("OPTION", "us_option"))]
                return super().get(resource, period)
        result = AccountMonitor(profile(), lambda _: PositionBroker()).snapshot()
        self.assertEqual(len(result["positions"]), 3)
        self.assertFalse(result["execution_enabled"])

    def test_truncated_order_snapshot_is_unknown(self):
        class Truncated(FakeBroker):
            def get(self, resource, period="1M"):
                return [{}] * 500 if resource == "orders" else super().get(resource, period)
        result = AccountMonitor(profile(), lambda _: Truncated()).snapshot()
        self.assertFalse(result["orders_known"])
        self.assertIsNone(result["open_orders"])

    def test_no_fallback_to_paper_or_legacy_credentials(self):
        with self.assertRaises(CollectionUnavailable):
            ReadOnlyAlpaca("live_observe", {"APCA_API_KEY_ID": "not-live", "APCA_API_SECRET_KEY": "not-live"})

    def test_get_allowlist_rejects_order_write_or_arbitrary_path(self):
        client = ReadOnlyAlpaca("live_observe", {"PONDER_LIVE_DATA_KEY_ID": "fixture", "PONDER_LIVE_DATA_SECRET_KEY": "fixture"})
        with self.assertRaises(CollectionUnavailable):
            client.get("/v2/orders")
        self.assertFalse(hasattr(client, "post"))
        self.assertFalse(hasattr(client, "delete"))
        self.assertEqual(client.endpoint, "https://api.alpaca.markets")

    def test_profile_rejects_execution_or_secret_fields(self):
        for field in ("execution_enabled", "secret", "endpoint"):
            with self.subTest(field=field), self.assertRaises(CollectionUnavailable):
                configuration(dict(profile(), **{field: True}))

    def test_invalid_numbers_and_history_are_rejected(self):
        for value in (None, True, "NaN", "Infinity", "not-a-number"):
            with self.subTest(value=value), self.assertRaises(CollectionUnavailable):
                money(value)
        with self.assertRaises(CollectionUnavailable):
            AccountMonitor.history({"timestamp": [1, 1], "equity": [5, 6]})
        with self.assertRaises(CollectionUnavailable):
            AccountMonitor.history({"timestamp": [1], "equity": []})


class ResearchTests(unittest.TestCase):
    def test_report_is_research_only_and_loss_notes_are_dated(self):
        result = build_report(dataset())
        self.assertFalse(result["automatic_promotion"])
        self.assertFalse(result["execution_enabled"])
        self.assertEqual(len(result["candidates"]), 9)
        for note in result["learning_notes"]:
            self.assertFalse(note["automatic_change"])
            self.assertIn("recorded_at", note)

    def test_holdout_changes_cannot_change_candidate_selection(self):
        first = dataset(); second = copy.deepcopy(first)
        for row in second["bars"][int(len(second["bars"]) * 0.8):]:
            for key in ("open", "high", "low", "close"):
                row[key] *= 3
        self.assertEqual(build_report(first)["selected_for_review"], build_report(second)["selected_for_review"])

    def test_current_bar_close_does_not_affect_current_open_entry(self):
        bars = validate_dataset(dataset())["bars"]
        changed = copy.deepcopy(bars)
        changed[100]["close"] *= 10
        candidate = {"family": "trend", "fast": 5, "slow": 20}
        first = simulate(bars, 100, 101, candidate)
        second = simulate(changed, 100, 101, candidate)
        self.assertEqual(first["closed_trades"], second["closed_trades"])
        if first["trades"]:
            self.assertEqual(first["trades"][0]["entry_cost"], second["trades"][0]["entry_cost"])

    def test_late_availability_prevents_backfilled_signals(self):
        bars = validate_dataset(dataset())["bars"]
        for row in bars:
            row["available_at"] = "2025-01-01T00:00:00+00:00"
        report = simulate(bars, 100, 150, {"family": "trend", "fast": 5, "slow": 20})
        self.assertEqual(report["closed_trades"], 0)

    def test_future_naive_or_bad_ohlc_is_rejected(self):
        for mutate in (
            lambda value: value["bars"][0].update(open_time="2020-01-01"),
            lambda value: value["bars"][0].update(high=1),
            lambda value: value["bars"][-1].update(available_at="2099-01-01T00:00:00Z"),
        ):
            value = dataset(); mutate(value)
            with self.assertRaises(ValueError): validate_dataset(value)

    def test_sparse_trade_evidence_does_not_qualify_strategy(self):
        result = build_report(dataset(constant=True))
        self.assertIsNone(result["selected_for_review"])
        self.assertIsNone(result["holdout"])

    def test_experiment_cache_and_overlapping_holdout_lock(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / "lab.sqlite3"
            self.assertFalse(run_once(dataset(), database)["cached"])
            self.assertTrue(run_once(dataset(), database)["cached"])
            with self.assertRaises(ValueError): run_once(dataset(count=365), database)
            self.assertFalse(run_once(dataset(start=datetime(2022, 1, 1, tzinfo=timezone.utc)), database)["cached"])

    def test_policy_change_cannot_retest_same_holdout(self):
        from ponder_transition import research
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            database = Path(folder) / "lab.sqlite3"
            run_once(dataset(), database)
            with patch.dict(research.ASSUMPTIONS, fee_bps_per_side=5):
                with self.assertRaises(ValueError): run_once(dataset(), database)


class WorkerAndWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.state = self.project / "transition_state"
        self.lab = self.state / "lab"
        save_json(self.state / "account.json", profile(False))
        save_json(self.lab / "lab.json", {"schema": 1, "enabled": True, "automatic_promotion": False})
        save_json(self.lab / "datasets.json", {"schema": 1, "datasets": []})
        self.app = Flask(__name__)
        self.app.secret_key = "isolated-test-fixture-only"
        register(self.app, self.project)
        self.client = self.app.test_client()

    def login(self):
        with self.client.session_transaction() as session:
            session.update(authenticated=True, username="julio", command_csrf="test-token")

    def test_authentication_boundary_and_disabled_state(self):
        self.assertEqual(self.client.get("/command/transition").status_code, 302)
        self.assertEqual(self.client.get("/command/transition/api/state").status_code, 401)
        self.login()
        response = self.client.get("/command/transition/api/state")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertFalse(response.json["launch_ready"])
        self.assertEqual(response.json["account"]["status"], "MONITOR_DISABLED")

    def test_page_renders_without_synthetic_account_values(self):
        self.login()
        response = self.client.get("/command/transition")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Unavailable", response.data)
        self.assertIn(b"Execution disabled", response.data)

    def test_csrf_and_origin_required(self):
        self.login()
        payload = {"request_id": str(uuid.uuid4())}
        path = "/command/transition/api/research/run"
        self.assertEqual(self.client.post(path, json=payload).status_code, 403)
        self.assertEqual(self.client.post(path, json=payload, headers={"Origin": "https://evil.invalid", "X-CSRF-Token": "test-token"}).status_code, 403)
        accepted = self.client.post(path, json=payload, headers={"Origin": "https://dashboard.ponderinvestai.com", "X-CSRF-Token": "test-token"})
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(work(self.lab, self.project)["status"], "AWAITING_COMPLETED_OHLC_DATA")

    def test_request_idempotency_and_owner_isolation(self):
        identifier = str(uuid.uuid4())
        self.assertFalse(enqueue(self.lab, "julio", identifier)["duplicate"])
        self.assertTrue(enqueue(self.lab, "julio", identifier)["duplicate"])
        with self.assertRaises(ValueError): enqueue(self.lab, "other", identifier)
        self.assertEqual(jobs(self.lab, "other"), [])
        with self.assertRaises(ValueError): enqueue(self.lab, "julio", str(uuid.uuid4()))

    def test_dataset_path_cannot_escape(self):
        for value in ("../private.json", "/etc/secret.json", "dataset.csv"):
            with self.subTest(value=value), self.assertRaises(ValueError): dataset_path(self.lab, value)

    def test_legacy_outcome_data_is_inventory_not_return_evidence(self):
        directory = self.project / "research_data"; directory.mkdir()
        (directory / "shadow_setups.csv").write_text("symbol,market_regime,next_1d_return\nAAPL,bullish,9000\n")
        result = gathered_catalog(self.project)[0]
        self.assertEqual(result["rows"], 1)
        self.assertFalse(result["performance_verified"])
        self.assertFalse(result["ohlc_ready"])
        self.assertNotIn("9000", json.dumps(result))

    def test_disabled_observer_saves_no_fake_balances(self):
        report = observe(self.state)
        self.assertEqual(report["status"], "MONITOR_DISABLED")
        saved = json.loads((self.state / "account/latest.json").read_text())
        self.assertIsNone(saved["account"])

    def test_stale_observation_is_not_connected(self):
        save_json(self.state / "account.json", profile())
        report = AccountMonitor(profile(), lambda _: FakeBroker()).snapshot()
        report["collected_at"] = "2020-01-01T00:00:00Z"
        save_json(self.state / "account/latest.json", report)
        self.login()
        result = self.client.get("/command/transition/api/state").json["account"]
        self.assertFalse(result["connected"])
        self.assertEqual(result["status"], "STALE_OBSERVER_REPORT")

    def test_cached_values_not_reused_across_account_pin_change(self):
        save_json(self.state / "account.json", profile())
        report = AccountMonitor(profile(), lambda _: FakeBroker()).snapshot()
        save_json(self.state / "account/latest.json", report)
        self.login()
        self.assertTrue(self.client.get("/command/transition/api/state").json["account"]["identity_verified"])
        changed = profile(); changed["expected_account_ref"] = account_reference("new-account")
        save_json(self.state / "account.json", changed)
        result = self.client.get("/command/transition/api/state").json["account"]
        self.assertIsNone(result["account"])

    def test_live_execution_route_does_not_exist(self):
        self.login()
        self.assertEqual(self.client.post("/command/transition/api/live/activate").status_code, 404)

    def test_outer_security_guard_may_redirect_api_and_assets(self):
        @self.app.before_request
        def outer_guard():
            if request.path.startswith("/command/") and not session.get("authenticated"):
                return redirect("/login")
        for path in ("/command/transition", "/command/transition/api/state", "/command/transition/static/transition.js"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/login")
        self.login()
        self.assertEqual(self.client.get("/command/transition/api/state").status_code, 200)
        with self.client.get("/command/transition/static/transition.js") as response:
            self.assertEqual(response.status_code, 200)

    def test_research_download_is_authenticated_and_contains_no_account_data(self):
        save_json(self.lab / "lab_latest.json", {"schema": 1, "status": "REVIEW_REQUIRED", "execution_enabled": False, "studies": []})
        self.assertEqual(self.client.get("/command/transition/api/research/report").status_code, 302)
        self.login()
        response = self.client.get("/command/transition/api/research/report")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("account", response.json)
        self.assertIn("attachment", response.headers["Content-Disposition"])


if __name__ == "__main__":
    unittest.main()
