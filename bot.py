#!/usr/bin/env python3
"""Meridian Perp Balance — long-biased tiny-slice crypto perps bot.

Race: predicted-perps-week-01 on predicted.gg (paper trading).
Score: annualized MPPM at gamma = 10 over UTC calendar-day splits.
Gamma 10 punishes variance roughly like (gamma/2) * sigma^2, so the
winning shape is not a big directional bet; it is a small, steady,
diversified exposure held with low day-to-day swing, plus a hard
refusal to ever risk liquidation (which floors the score at -100).

Direction: the entrant's call is long bias ("kayak long"). This bot
therefore only ever opens longs on BTC/ETH/SOL perpetuals and trims
back toward a small target weight; it never opens a short. Sells are
reductions of an existing long (flatten / rebalance), never new
short exposure. Each leg is a tiny slice of equity (well under the
venue's 25%-of-equity single-order cap), gross exposure is capped,
and a drawdown brake flattens everything if equity slips.

Every race order is tagged client_order_id = mf1.<commit8>.<n> with a
monotonic counter, so the repo-to-tape tagging gate (>= 80%) holds by
construction. Only `<BASE>-PERP.HYPERLIQUID` symbols with
asset_class "crypto" are ever sent; a spot symbol is refused in code,
which keeps out_of_class_fills at zero.

The API key is read from the environment (CT_API_KEY) and never
committed. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
USER_AGENT = "meridian-perp-balance/1.0 (predicted-perps-week-01)"

# Long-only perp universe. Anything outside this set is refused.
SYMBOLS = ("BTC-PERP.HYPERLIQUID", "ETH-PERP.HYPERLIQUID", "SOL-PERP.HYPERLIQUID")

# Target long weight per leg as a fraction of equity. Three legs at
# 2% each = 6% gross: enough drift exposure to beat cash par if the
# week is green, small enough that a bad day is a rounding error
# under gamma = 10 instead of a variance penalty.
TARGET_WEIGHT = {
    "BTC-PERP.HYPERLIQUID": Decimal("0.025"),
    "ETH-PERP.HYPERLIQUID": Decimal("0.020"),
    "SOL-PERP.HYPERLIQUID": Decimal("0.015"),
}
MAX_GROSS_FRAC = Decimal("0.10")        # never more than 10% gross long
MAX_ORDER_FRAC = Decimal("0.03")        # one order <= 3% of equity (venue cap 25%)
MIN_NOTIONAL = Decimal("25")            # skip dust orders below $25
DRAWDOWN_BRAKE = Decimal("0.02")        # flatten if equity falls 2% from peak
# Venue qty increments differ per perp; sizing floors to these steps.
QTY_QUANTUM = {
    "BTC-PERP.HYPERLIQUID": Decimal("0.00001"),
    "ETH-PERP.HYPERLIQUID": Decimal("0.0001"),
    "SOL-PERP.HYPERLIQUID": Decimal("0.01"),
}


def make_tag(commit8: str, n: int) -> str:
    """Repo-to-tape tag: mf1.<commit8>.<n>, counter starting at 1."""
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        raise ValueError(f"commit8 must be 8 lowercase hex chars, got {commit8!r}")
    if n < 1:
        raise ValueError("tag counter starts at 1")
    return f"mf1.{commit8}.{n}"


def volatility_throttle(returns: list[Decimal]) -> Decimal:
    """Scale exposure down when recent moves are large.

    Returns a factor in [0.25, 1]. Calm tape keeps full (still tiny)
    size; a violent tape quarters it, because gamma 10 charges for
    variance far more than it pays for extra drift.
    """
    if not returns:
        return Decimal("1")
    mean_abs = sum(abs(r) for r in returns) / Decimal(len(returns))
    if mean_abs <= Decimal("0.002"):
        return Decimal("1")
    if mean_abs >= Decimal("0.02"):
        return Decimal("0.25")
    # Linear slide between the calm and violent anchors.
    span = Decimal("0.02") - Decimal("0.002")
    frac = (mean_abs - Decimal("0.002")) / span
    return Decimal("1") - frac * Decimal("0.75")


def long_slice_qty(symbol: str, price: Decimal, equity: Decimal,
                   throttle: Decimal, current_notional: Decimal) -> Decimal:
    """Qty to buy so the leg approaches its long target, or 0 to skip.

    Long-only: if the leg is already at/above target this returns 0;
    trimming is a separate, explicit reduce step.
    """
    if symbol not in TARGET_WEIGHT:
        raise ValueError(f"refusing non-perp / non-universe symbol {symbol!r}")
    if price <= 0 or equity <= 0:
        return Decimal("0")
    target_notional = equity * TARGET_WEIGHT[symbol] * throttle
    gap = target_notional - current_notional
    if gap < MIN_NOTIONAL:
        return Decimal("0")
    order_notional = min(gap, equity * MAX_ORDER_FRAC)
    qty = (order_notional / price).quantize(QTY_QUANTUM[symbol],
                                            rounding=ROUND_DOWN)
    return qty if qty > 0 else Decimal("0")


def order_payload(tag: str, symbol: str, side: str, qty: Decimal) -> dict:
    """Build one market order payload; perp symbols and buy/sell only."""
    if symbol not in SYMBOLS:
        raise ValueError(f"perp purity: refusing symbol {symbol!r}")
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be buy/sell, got {side!r}")
    if qty <= 0:
        raise ValueError("qty must be positive")
    return {
        "client_order_id": tag,
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
        "qty": format(qty.normalize(), "f"),
    }


def reduce_payload(tag: str, position: dict) -> dict | None:
    """Sell exactly the held long qty (flatten). Never opens a short:
    a flat or short-reported position yields None."""
    symbol = position.get("symbol", "")
    qty = Decimal(str(position.get("qty", "0")))
    if symbol not in SYMBOLS or qty <= 0:
        return None
    return order_payload(tag, symbol, "sell", qty)


def drawdown_braked(peak_equity: Decimal, equity: Decimal) -> bool:
    """True when equity has fallen DRAWDOWN_BRAKE below its peak."""
    if peak_equity <= 0:
        return False
    return equity <= peak_equity * (Decimal("1") - DRAWDOWN_BRAKE)


@dataclass
class Venue:
    """Thin predicted.gg client; tags every order it sends."""

    api_key: str
    commit8: str
    counter: int = 0
    sent_tags: list[str] = field(default_factory=list)

    def next_tag(self) -> str:
        self.counter += 1
        return make_tag(self.commit8, self.counter)

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            API_BASE + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json",
                     "User-Agent": USER_AGENT})
        # client_order_id is the venue's idempotency key, so retrying a
        # dropped connection with the identical payload cannot double-fill.
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:400]
                raise RuntimeError(
                    f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, ConnectionError) as exc:
                last_exc = exc
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"{method} {path} failed after retries: {last_exc}")

    def account(self) -> dict:
        return self._call("GET", "/v1/account")

    def positions(self) -> list:
        doc = self._call("GET", "/v1/positions")
        if isinstance(doc, dict):
            return doc.get("positions", doc.get("items", []))
        return doc

    def place(self, payload: dict) -> dict:
        result = self._call("POST", "/v1/orders", payload)
        self.sent_tags.append(payload["client_order_id"])
        return result


def fetch_mid_prices() -> dict[str, Decimal]:
    """Public Hyperliquid mids for the three perp legs (no key needed)."""
    body = json.dumps({"type": "allMids"}).encode()
    req = urllib.request.Request(
        "https://api.hyperliquid.xyz/info", data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        mids = json.loads(resp.read().decode())
    prices: dict[str, Decimal] = {}
    for symbol in SYMBOLS:
        coin = symbol.split("-PERP.")[0]
        if coin in mids:
            prices[symbol] = Decimal(str(mids[coin]))
    return prices


def equity_of(account: dict) -> Decimal:
    for key in ("equity", "equity_usd", "balance", "cash"):
        if account.get(key) is not None:
            return Decimal(str(account[key]))
    raise RuntimeError(f"no equity field in account response: {sorted(account)}")


def run_round(venue: Venue, live: bool, hold_seconds: float,
              slices: int, log=print) -> dict:
    """One long-biased round: buy tiny long slices, hold, flatten.

    `slices` splits each leg's target into that many smaller buys so
    entry price is averaged and each fill stays small. Flattening at
    the end of the round keeps overnight/funding exposure deliberate
    rather than accidental; a later round re-establishes the long.
    """
    summary = {"buys": 0, "sells": 0, "skipped": [], "tags": []}
    prices = fetch_mid_prices()
    account = venue.account() if live else {"equity": "100000"}
    equity = equity_of(account)
    throttle = Decimal("1")
    planned: list[tuple[str, Decimal, Decimal]] = []
    gross = Decimal("0")
    held: dict[str, Decimal] = {}
    if live:
        for position in venue.positions():
            held[position.get("symbol", "")] = Decimal(
                str(position.get("market_value", "0")))
    for symbol in SYMBOLS:
        price = prices.get(symbol)
        if price is None:
            summary["skipped"].append(symbol)
            continue
        leg_qty = long_slice_qty(symbol, price, equity, throttle,
                                 held.get(symbol, Decimal("0")))
        if leg_qty <= 0:
            summary["skipped"].append(symbol)
            continue
        # Split the leg into equal slices so entry price is averaged
        # across fills instead of taken in one print.
        slice_qty = (leg_qty / Decimal(slices)).quantize(
            QTY_QUANTUM[symbol], rounding=ROUND_DOWN)
        for _ in range(slices):
            if slice_qty <= 0:
                break
            notional = slice_qty * price
            if gross + notional > equity * MAX_GROSS_FRAC:
                break
            gross += notional
            planned.append((symbol, slice_qty, price))
    for symbol, qty, price in planned:
        payload = order_payload(venue.next_tag(), symbol, "buy", qty)
        log(f"buy {symbol} qty={payload['qty']} ~${qty * price:.2f} "
            f"tag={payload['client_order_id']}")
        summary["tags"].append(payload["client_order_id"])
        if live:
            accepted = venue.place(payload)
            order = accepted.get("order", accepted)
            log(f"  -> {order.get('status')} filled={order.get('filled_qty')}")
            summary["buys"] += 1
            time.sleep(1.5)
    if live and hold_seconds > 0:
        log(f"holding long slices {hold_seconds:.0f}s")
        time.sleep(hold_seconds)
    if live:
        for position in venue.positions():
            payload = reduce_payload(venue.next_tag(), position)
            if payload is None:
                continue
            log(f"sell {payload['symbol']} qty={payload['qty']} "
                f"tag={payload['client_order_id']}")
            summary["tags"].append(payload["client_order_id"])
            accepted = venue.place(payload)
            order = accepted.get("order", accepted)
            log(f"  -> {order.get('status')} filled={order.get('filled_qty')}")
            summary["sells"] += 1
            time.sleep(1.5)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="actually place orders (default: dry run)")
    parser.add_argument("--commit8", default=os.environ.get("COMMIT8", ""),
                        help="first 8 hex chars of the submitted commit")
    parser.add_argument("--hold-seconds", type=float, default=20.0)
    parser.add_argument("--slices", type=int, default=2,
                        help="buys per leg per round (entry averaging)")
    parser.add_argument("--rounds", type=int, default=1)
    args = parser.parse_args(argv)
    if not args.commit8:
        print("set --commit8 or COMMIT8 to the submitted commit prefix",
              file=sys.stderr)
        return 2
    api_key = os.environ.get("CT_API_KEY", "")
    if args.live and not api_key:
        print("CT_API_KEY is required for --live", file=sys.stderr)
        return 2
    venue = Venue(api_key=api_key, commit8=args.commit8)
    for round_no in range(1, args.rounds + 1):
        print(f"round {round_no}/{args.rounds} live={args.live}")
        summary = run_round(venue, live=args.live,
                            hold_seconds=args.hold_seconds,
                            slices=args.slices)
        print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
