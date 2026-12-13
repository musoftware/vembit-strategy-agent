"""Parse reviewed rules and replay a local, long-only paper strategy."""

import argparse
import csv
import json
import re
import sys
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import ROUND_FLOOR, Decimal, localcontext
from pathlib import Path


NUMBER = r"[0-9]{1,12}(?:\.[0-9]{1,8})?"
QUANTUM = Decimal("0.00000001")
RULES = {
    "entry": r"buy when close crosses above ([0-9]{1,4})-bar sma",
    "exit": r"sell when close crosses below ([0-9]{1,4})-bar sma",
    "stop_loss_pct": rf"stop loss at ({NUMBER})%",
    "take_profit_pct": rf"take profit at ({NUMBER})%",
    "risk_pct": rf"risk ({NUMBER})% of equity per trade",
    "max_position_pct": rf"cap each position at ({NUMBER})% of equity",
}


def amount(value, field):
    if not isinstance(value, str) or re.fullmatch(NUMBER, value) is None:
        raise ValueError(f"{field}: expected a decimal string (up to 12 whole and 8 fractional digits)")
    n = Decimal(value)
    if n <= 0:
        raise ValueError(f"{field}: must be positive")
    return n


@dataclass(frozen=True)
class Rules:
    entry: int
    exit: int
    stop_loss_pct: str
    take_profit_pct: str
    risk_pct: str
    max_position_pct: str

    @classmethod
    def validate(cls, data):
        if not isinstance(data, dict) or set(data) != RULES.keys():
            raise ValueError("Rules must contain exactly the six keys printed by parse")
        for key in ("entry", "exit"):
            if type(data[key]) is not int or not 2 <= data[key] <= 1000:
                raise ValueError(f"{key}: expected an integer SMA window between 2 and 1000")
        for key in RULES.keys() - {"entry", "exit"}:
            limit = 1000 if key == "take_profit_pct" else 100
            if amount(data[key], key) > limit or (key == "stop_loss_pct" and Decimal(data[key]) == 100):
                raise ValueError(f"{key}: out of range")
        return cls(**data)


def parse(text):
    fields = {}
    for i, line in enumerate(text.splitlines(), 1):
        line = " ".join(line.lower().strip().removesuffix(".").split())
        if not line or line.startswith("#"):
            continue
        for key, pattern in RULES.items():
            match = re.fullmatch(pattern, line)
            if match:
                if key in fields:
                    raise ValueError(f"Line {i}: duplicate {key} rule")
                fields[key] = int(match[1]) if key in ("entry", "exit") else match[1]
                break
        else:
            raise ValueError(f"Line {i}: unsupported wording. See examples/strategy.txt")
    missing = RULES.keys() - fields.keys()
    if missing:
        raise ValueError("Missing rules: " + ", ".join(sorted(missing)))
    return Rules.validate(fields)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_rules(path):
    return Rules.validate(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object))


def load_prices(path):
    bars = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f, strict=True)
        if next(reader, None) != ["timestamp", "close"]:
            raise ValueError("CSV header must be timestamp,close")
        for line, row in enumerate(reader, 2):
            if len(row) != 2:
                raise ValueError(f"CSV row {line}: expected timestamp and close")
            try:
                stamp = row[0].removesuffix("Z") + ("+00:00" if row[0].endswith("Z") else "")
                ts = datetime.fromisoformat(stamp)
                if ts.utcoffset() is None:
                    raise ValueError("timestamp must include a timezone offset")
                ts = ts.astimezone(timezone.utc)
                price = amount(row[1], "close")
                if bars and ts <= bars[-1][0]:
                    raise ValueError("timestamps must strictly increase")
            except (ValueError, OverflowError) as e:
                raise ValueError(f"CSV row {line}: {e}") from e
            bars.append((ts, price))
    if not bars:
        raise ValueError("CSV has no prices")
    return bars


class Window:
    def __init__(self, size):
        self.size = size
        self.prices = deque(maxlen=size)
        self.total = Decimal(0)
        self.previous = None

    def push(self, price):
        if len(self.prices) == self.size:
            self.total -= self.prices[0]
        self.prices.append(price)
        self.total += price
        if len(self.prices) < self.size:
            return None, False, False
        # Compare against price * window size to avoid rounded SMA comparisons.
        delta = price * self.size - self.total
        previous, self.previous = self.previous, delta
        return self.total / self.size, previous is not None and previous <= 0 < delta, (
            previous is not None and previous >= 0 > delta
        )


def replay(rules, bars, starting_cash):
    """One record per input bar, plus a summary. No network or broker calls."""
    cash = starting_cash
    units = Decimal(0)
    entry_price = None
    entry_window, exit_window = Window(rules.entry), Window(rules.exit)
    stop, target, risk, cap = (
        Decimal(getattr(rules, key)) / 100
        for key in ("stop_loss_pct", "take_profit_pct", "risk_pct", "max_position_pct")
    )
    trades = 0
    equity = cash
    with localcontext() as ctx:
        ctx.prec = 60
        for ts, price in bars:
            entry_sma, crossed_up, _ = entry_window.push(price)
            exit_sma, _, crossed_down = exit_window.push(price)
            action, reason, fill_units, realized = "hold", "no_entry_signal", None, None
            if units:
                reason = "position_open"
                if price <= entry_price * (1 - stop):
                    action, reason = "sell", "stop_loss"
                elif price >= entry_price * (1 + target):
                    action, reason = "sell", "take_profit"
                elif crossed_down:
                    action, reason = "sell", "exit_cross"
                if action == "sell":
                    fill_units = units
                    realized = (price - entry_price) * units
                    cash += price * units
                    units, entry_price = Decimal(0), None
                    trades += 1
            elif entry_sma is None:
                reason = "entry_warmup"
            elif crossed_up:
                # Round down before applying the cap so a simulated fill never overspends.
                max_units = min(cash * risk / (price * stop), cash * cap / price, cash / price)
                proposed = max_units.quantize(QUANTUM, rounding=ROUND_FLOOR)
                if proposed > 0:
                    action, reason = "buy", "entry_cross"
                    fill_units = units = proposed
                    entry_price = price
                    cash -= price * units
                else:
                    reason = "size_rounds_to_zero"
            equity = cash + price * units
            yield dict(type="decision", timestamp=ts.isoformat(), close=price, action=action, reason=reason,
                       entry_sma=entry_sma, exit_sma=exit_sma, entry_cross=crossed_up, exit_cross=crossed_down,
                       fill_units=fill_units, realized_pnl=realized, position_units=units,
                       entry_price=entry_price, cash=cash, equity=equity)
        yield dict(type="summary", starting_cash=starting_cash, ending_equity=equity, cash=cash,
                   position_units=units, completed_trades=trades, total_pnl=equity - starting_cash)


def run_cli(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    parse_command = sub.add_parser("parse", help="print rules for manual review")
    parse_command.add_argument("strategy", type=Path)
    replay_command = sub.add_parser("replay", help="print an offline decision log (JSON Lines)")
    replay_command.add_argument("rules", type=Path)
    replay_command.add_argument("prices", type=Path)
    replay_command.add_argument("--starting-cash", default="10000")
    replay_command.add_argument("--reviewed", action="store_true", required=True,
                                help="confirm you've read and corrected the rules JSON")
    args = cli.parse_args(argv)
    try:
        if args.mode == "parse":
            print(json.dumps(asdict(parse(args.strategy.read_text(encoding="utf-8-sig"))), indent=2))
        else:
            rules = load_rules(args.rules)
            cash = amount(args.starting_cash, "starting cash")
            bars = load_prices(args.prices)
            for event in replay(rules, bars, cash):
                print(json.dumps(event, default=lambda val: format(val, "f")))
    except (ValueError, OSError, csv.Error) as e:
        cli.exit(2, f"Error: {e}\n")


if __name__ == "__main__":
    run_cli()
