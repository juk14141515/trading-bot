import ast
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "stage")]
from host_patch import patch_modules, patch_routes
from ponder_transition.market_data import collect_daily, normalize_daily


class ImportAndHostTests(unittest.TestCase):
    def test_calendar_normalization_honors_early_close(self):
        raw = [{"t": "2026-11-27T05:00:00Z", "o": 100, "h": 102, "l": 98, "c": 101}]
        calendar = [{"date": "2026-11-27", "open": "09:30", "close": "13:00"}]
        report = normalize_daily("SPY", raw, calendar, datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(report["bars"][0]["close_time"], "2026-11-27T18:00:00+00:00")
        self.assertEqual(report["availability_basis"], "historical_bar_close_assumption")

    def test_duplicate_bars_and_missing_calendar_rejected(self):
        raw = [{"t": "2026-11-27T05:00:00Z", "o": 100, "h": 102, "l": 98, "c": 101}]
        calendar = [{"date": "2026-11-27", "open": "09:30", "close": "13:00"}]
        with self.assertRaises(ValueError): normalize_daily("SPY", raw, [])
        with self.assertRaises(ValueError): normalize_daily("SPY", raw + raw, calendar)

    def test_import_refuses_live_calendar_or_unbounded_symbols_before_network(self):
        with self.assertRaises(ValueError): collect_daily({}, ["SPY"], "2024-01-01", "2026-12-07", calendar_endpoint="https://api.alpaca.markets")
        with self.assertRaises(ValueError): collect_daily({}, ["SPY"] * 4, "2024-01-01", "2026-12-07", calendar_endpoint="https://paper-api.alpaca.markets")

    def test_host_registry_retains_existing_workspaces(self):
        original = "MODULES = [{'id': 'paper', 'panels': ['positions']} ]\nPANELS = {'positions': 'Positions'}\n"
        scope = {}; exec(patch_modules(original), scope)
        self.assertEqual(scope["MODULES"][0], {"id": "paper", "panels": ["positions"]})
        self.assertEqual(scope["MODULES"][1]["id"], "transition")
        self.assertEqual(scope["PANELS"], {"positions": "Positions"})

    def test_host_route_patch_only_adds_registration_statements(self):
        source = "def register(app, root):\n    app.register_blueprint(blueprint)\n    return root\n"
        before = ast.parse(source); after = ast.parse(patch_routes(source))
        self.assertEqual(ast.dump(before.body[0].body[0]), ast.dump(after.body[0].body[0]))
        self.assertEqual(ast.dump(before.body[0].body[-1]), ast.dump(after.body[0].body[-1]))
        self.assertEqual(len(after.body[0].body), len(before.body[0].body) + 2)

    def test_host_patches_reject_duplicate_or_unknown_structures(self):
        with self.assertRaises(ValueError): patch_routes("pass\n")
        with self.assertRaises(ValueError): patch_routes(patch_routes("def register(app, root):\n    app.register_blueprint(blueprint)\n"))
        with self.assertRaises(ValueError): patch_modules("MODULES = [{'id': 'transition'}]\n")


if __name__ == "__main__":
    unittest.main()
