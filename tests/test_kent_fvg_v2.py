"""Kent's imbalance variant. No network."""
from __future__ import annotations

import unittest
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import kent_fvg_v2
import smc

ROOT = Path(__file__).resolve().parents[1]


class DefaultTests(unittest.TestCase):
    def test_variant_is_off_and_risk_stays_five(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["strategy_variant"], "kent_fvg_v2")
        self.assertIs(cfg["dry_run"], True)
        self.assertEqual(cfg["risk"]["risk_usdt"], 5.0)
        self.assertEqual(cfg["htf_interval"], 60)
        self.assertEqual(cfg["ltf_interval"], 15)
        self.assertEqual(cfg["kent_fvg_v2"]["buffer"], 0.06)
        self.assertNotIn("buffer_mode", cfg["kent_fvg_v2"])

    def test_missing_variant_keeps_the_original_strategy(self):
        self.assertEqual(kent_fvg_v2.selected_variant({}), "default")
        self.assertEqual(kent_fvg_v2.selected_variant({"strategy_variant": None}), "default")
        self.assertEqual(kent_fvg_v2.selected_variant({"strategy_variant": "kent_fvg_v2"}), "kent_fvg_v2")

    def test_stop_offset_is_a_flat_six_cents(self):
        self.assertEqual(kent_fvg_v2.stop_offset(0.06), 0.06)


class StructureTests(unittest.TestCase):
    def test_a_wick_through_the_level_is_not_a_close(self):
        # Swing high of 10 at bar 3. Bar 5 pokes above it and closes back under.
        # Bar 6 is the first close beyond 10.
        df = pd.DataFrame({
            "open": [8, 9, 9, 9, 9, 9, 9],
            "high": [9, 9, 9, 10, 9, 11, 11],
            "low": [7, 8, 8, 8, 8, 8, 8],
            "close": [8, 9, 8.5, 9, 8.5, 9.5, 10.5],
        })
        breaks = smc.analyze(df, 1, 1, 100).breaks
        self.assertFalse(any(b.idx == 5 for b in breaks))
        self.assertTrue(any(b.idx == 6 and b.level == 10 for b in breaks))

    def test_one_candle_between_events_is_allowed(self):
        # 1-bar fractals: the swing is confirmed on the next bar, and the
        # following close can break it. Nothing here requires three candles.
        o = np.array([5, 6, 4, 7, 3, 8], float)
        df = pd.DataFrame({"open": o, "high": o + 1, "low": o - 1, "close": o + 0.2})
        found = smc.find_swings(df, 1, 1)
        self.assertTrue(all(s.confirm_idx == s.idx + 1 for s in found))

    def test_last_opposite_candle_and_closer_target(self):
        o = np.array([10, 10, 9, 8], float)
        c = np.array([11, 9, 9.5, 12], float)
        self.assertEqual(kent_fvg_v2.last_opposing_candle(1, 3, o, c, 20), 1)
        gap = kent_fvg_v2.Imbalance("1h", -1, top=105, bottom=103, confirm_ts=1)
        far = kent_fvg_v2.Imbalance("4h", -1, top=120, bottom=110, confirm_ts=1)
        level = kent_fvg_v2.CandleLevel("high", 102.5, confirm_ts=1, start_idx=5)
        qmax = lambda i, j: 100
        qmin = lambda i, j: 90
        price = kent_fvg_v2.take_profit(1, 100, 10, 3, [gap, far], [level], qmax, qmin)
        self.assertEqual(price, 102.5)

    def test_a_fill_includes_trading_through_the_gap(self):
        gap = kent_fvg_v2.Imbalance("1h", 1, top=82, bottom=80, confirm_ts=0)
        self.assertTrue(kent_fvg_v2.filled(gap, 90, 81))
        self.assertTrue(kent_fvg_v2.filled(gap, 90, 79))
        self.assertFalse(kent_fvg_v2.filled(gap, 90, 85))


if __name__ == "__main__":
    unittest.main()
