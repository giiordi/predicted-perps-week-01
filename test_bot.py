#!/usr/bin/env python3
"""Offline tests for Meridian Perp Balance. Run: python3 -m unittest -v"""

import unittest
from decimal import Decimal

import bot


class TagTests(unittest.TestCase):
    def test_tag_format(self):
        self.assertEqual(bot.make_tag("0123abcd", 1), "mf1.0123abcd.1")
        self.assertEqual(bot.make_tag("0123abcd", 17), "mf1.0123abcd.17")

    def test_tag_rejects_bad_commit(self):
        with self.assertRaises(ValueError):
            bot.make_tag("XYZ", 1)
        with self.assertRaises(ValueError):
            bot.make_tag("0123abcd", 0)


class PurityTests(unittest.TestCase):
    def test_spot_symbol_refused(self):
        with self.assertRaises(ValueError):
            bot.order_payload("mf1.0123abcd.1", "BTC-USD", "buy", Decimal("0.1"))

    def test_perp_payload_shape(self):
        payload = bot.order_payload(
            "mf1.0123abcd.2", "ETH-PERP.HYPERLIQUID", "buy", Decimal("0.25"))
        self.assertEqual(payload["asset_class"], "crypto")
        self.assertEqual(payload["type"], "market")
        self.assertEqual(payload["time_in_force"], "gtc")
        self.assertEqual(payload["qty"], "0.25")


class SizingTests(unittest.TestCase):
    def test_long_slice_is_tiny_fraction_of_equity(self):
        qty = bot.long_slice_qty("BTC-PERP.HYPERLIQUID", Decimal("90000"),
                                 Decimal("100000"), Decimal("1"),
                                 Decimal("0"))
        notional = qty * Decimal("90000")
        self.assertGreater(notional, Decimal("0"))
        self.assertLessEqual(notional, Decimal("100000") * bot.MAX_ORDER_FRAC)

    def test_no_buy_when_leg_at_target(self):
        qty = bot.long_slice_qty("SOL-PERP.HYPERLIQUID", Decimal("130"),
                                 Decimal("100000"), Decimal("1"),
                                 Decimal("5000"))
        self.assertEqual(qty, Decimal("0"))

    def test_throttle_shrinks_in_violent_tape(self):
        calm = bot.volatility_throttle([Decimal("0.001")])
        wild = bot.volatility_throttle([Decimal("0.05")])
        self.assertEqual(calm, Decimal("1"))
        self.assertEqual(wild, Decimal("0.25"))

    def test_reduce_never_opens_short(self):
        self.assertIsNone(bot.reduce_payload(
            "mf1.0123abcd.3",
            {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0"}))
        payload = bot.reduce_payload(
            "mf1.0123abcd.4",
            {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01"})
        self.assertEqual(payload["side"], "sell")
        self.assertEqual(payload["qty"], "0.01")

    def test_drawdown_brake(self):
        self.assertFalse(bot.drawdown_braked(Decimal("100000"),
                                             Decimal("99000")))
        self.assertTrue(bot.drawdown_braked(Decimal("100000"),
                                            Decimal("97000")))


if __name__ == "__main__":
    unittest.main()
