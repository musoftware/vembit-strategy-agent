import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from strategy_agent import Rules, Window, load_prices, load_rules, parse, replay


ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "examples/strategy.txt").read_text(encoding="utf-8")


def bars(prices):
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [(first + timedelta(hours=i), Decimal(price)) for i, price in enumerate(prices)]


class ParserTests(unittest.TestCase):
    def test_parse_and_validate(self):
        self.assertEqual(asdict(parse(TEXT.upper())), dict(entry=3, exit=3, stop_loss_pct="4",
                         take_profit_pct="5", risk_pct="1", max_position_pct="20"))

    def test_unknown_wording_and_trailing_clauses(self):
        for wording in ("Buy now", "Risk 1% of equity per trade and double it if winning"):
            with self.subTest(wording=wording), self.assertRaisesRegex(ValueError, "unsupported wording"):
                parse(TEXT + wording)

    def test_duplicate_and_missing_rules(self):
        with self.assertRaisesRegex(ValueError, "duplicate risk_pct"):
            parse(TEXT + "Risk 2% of equity per trade")
        with self.assertRaisesRegex(ValueError, "Missing rules"):
            parse("\n".join(TEXT.splitlines()[:-1]))

    def test_edited_json_cannot_change_schema_or_use_invalid_values(self):
        base = asdict(parse(TEXT))
        for update in ({"entry": True}, {"exit": 1}, {"risk_pct": "0"}, {"risk_pct": "NaN"},
                       {"stop_loss_pct": "100"}, {"max_position_pct": "101"}, {"symbol": "TEST"}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                Rules.validate(base | update)

    def test_json_duplicate_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.json"
            path.write_text('{"entry":3,"entry":4}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
                load_rules(path)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.rules = parse(TEXT)

    def run_prices(self, prices, **updates):
        rs = Rules.validate(asdict(self.rules) | updates)
        return list(replay(rs, bars(prices), Decimal("10000")))

    def test_sma_only_signals_after_a_prior_full_window(self):
        w = Window(2)
        self.assertEqual(w.push(Decimal(100)), (None, False, False))
        self.assertEqual(w.push(Decimal(100)), (100, False, False))
        self.assertEqual(w.push(Decimal(102)), (101, True, False))
        self.assertEqual(w.push(Decimal(99)), (Decimal("100.5"), False, True))

    def test_take_profit_and_position_cap(self):
        events = self.run_prices([100, 100, 99, 102, 108])
        self.assertEqual([x["action"] for x in events[:-1]], ["hold", "hold", "hold", "buy", "sell"])
        fill = events[3]["fill_units"]
        self.assertLessEqual(fill * 102, Decimal(2000))
        self.assertEqual(events[4]["reason"], "take_profit")
        self.assertEqual(events[4]["realized_pnl"], fill * 6)
        self.assertEqual(events[-1]["completed_trades"], 1)
        self.assertEqual(events[-1]["total_pnl"], fill * 6)

    def test_exit_cross_before_stop_and_no_reentry_on_exit_bar(self):
        events = self.run_prices([100, 100, 99, 102, 101, 100])
        self.assertEqual(events[5]["reason"], "exit_cross")
        self.assertEqual(events[5]["position_units"], 0)

    def test_gap_stop_fills_at_close_not_stop_level(self):
        events = self.run_prices([100, 100, 99, 102, 70])
        self.assertEqual(events[4]["reason"], "stop_loss")
        self.assertEqual(events[4]["realized_pnl"], events[3]["fill_units"] * -32)

    def test_risk_and_cash_limits(self):
        ev = self.run_prices([100, 100, 99, 102], risk_pct="0.1", max_position_pct="100")
        self.assertLessEqual(ev[3]["fill_units"] * Decimal("4.08"), Decimal(10))
        ev = self.run_prices([100, 100, 99, 102], risk_pct="100", max_position_pct="100")
        self.assertGreaterEqual(ev[3]["cash"], 0)
        self.assertGreater(ev[-1]["position_units"], 0)
        self.assertEqual(ev[-1]["completed_trades"], 0)

    def test_future_bars_do_not_change_past_decisions(self):
        short = self.run_prices([100, 100, 99, 102])
        long = self.run_prices([100, 100, 99, 102, 103, 50])
        self.assertEqual(short[:-1], long[:4])

    def test_invalid_prices_rejected(self):
        for body in ("", "2026-01-05T10:00:00,100\n", "2026-01-05T10:00:00Z,NaN\n",
                     "2026-01-05T10:00:00Z,100\n2026-01-05T12:00:00+02:00,120\n"):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "prices.csv"
                path.write_text("timestamp,close\n" + body, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_prices(path)

    def test_cli_requires_review_before_replay(self):
        completed = subprocess.run([sys.executable, str(ROOT / "strategy_agent.py"), "replay",
                                    "rules.json", "prices.csv"], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("--reviewed", completed.stderr)
        self.assertEqual(completed.stdout, "")


if __name__ == "__main__":
    unittest.main()
