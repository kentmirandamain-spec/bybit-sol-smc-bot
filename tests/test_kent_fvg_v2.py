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
        self.assertIs(cfg["kent_fvg_v2"]["cancel_close_through"], True)
        self.assertEqual(cfg["kent_fvg_v2"]["invalidation"], "against")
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

    def test_long_entry_is_the_open_of_the_last_down_candle(self):
        # The candle before the break is green, so it is skipped. The down
        # candle's open is the limit, not its wick high and not the broken level.
        o = np.array([117.98, 117.56, 118.11], float)
        h = np.array([118.11, 117.78, 118.38], float)
        l = np.array([117.55, 117.50, 118.11], float)
        c = np.array([117.56, 117.74, 118.30], float)
        self.assertEqual(kent_fvg_v2.last_opposing_candle(1, 2, o, c, 20), 0)
        entry, stop = kent_fvg_v2.entry_and_stop(1, o, h, l, 0, 0.06)
        self.assertEqual(entry, 117.98)
        self.assertAlmostEqual(stop, 117.49)
        self.assertNotEqual(entry, 118.11)

    def test_short_entry_is_the_open_of_the_last_up_candle(self):
        o = np.array([118.73, 118.77], float)
        h = np.array([118.96, 118.85], float)
        l = np.array([118.72, 118.70], float)
        c = np.array([118.93, 118.71], float)
        self.assertEqual(kent_fvg_v2.last_opposing_candle(-1, 1, o, c, 20), 0)
        entry, stop = kent_fvg_v2.entry_and_stop(-1, o, h, l, 0, 0.06)
        self.assertEqual(entry, 118.73)
        self.assertAlmostEqual(stop, 119.02)

    def test_a_close_beyond_the_far_side_cancels_and_a_wick_does_not(self):
        bull = kent_fvg_v2.Imbalance("1h", 1, top=118.27, bottom=118.15, confirm_ts=0)
        self.assertTrue(kent_fvg_v2.closes_beyond(bull, 117.52))
        self.assertFalse(kent_fvg_v2.closes_beyond(bull, 118.15))
        self.assertFalse(kent_fvg_v2.closes_beyond(bull, 118.20))
        bear = kent_fvg_v2.Imbalance("1h", -1, top=120.0, bottom=119.5, confirm_ts=0)
        self.assertTrue(kent_fvg_v2.closes_beyond(bear, 120.10))
        self.assertFalse(kent_fvg_v2.closes_beyond(bear, 119.8))

    def test_only_a_new_gap_against_the_trade_counts(self):
        below = kent_fvg_v2.Imbalance("1h", 1, top=117.0, bottom=116.5, confirm_ts=0)
        above = kent_fvg_v2.Imbalance("1h", -1, top=121.0, bottom=120.5, confirm_ts=0)
        self.assertTrue(kent_fvg_v2.is_against(1, below, 118.11))
        self.assertFalse(kent_fvg_v2.is_against(1, above, 118.11))
        self.assertTrue(kent_fvg_v2.is_against(-1, above, 118.11))
        self.assertFalse(kent_fvg_v2.is_against(-1, below, 118.11))

    def test_one_candle_between_bos_and_choch_is_a_valid_close(self):
        n = 20
        o = np.full(n, 100.0)
        h = o + 1
        l = o - 1
        c = o.copy()

        def setb(i, oo, hh, ll, cc):
            o[i], h[i], l[i], c[i] = oo, hh, ll, cc

        for i in range(6):
            setb(i, 100 + i, 101 + i, 99 + i, 100.5 + i)
        setb(6, 106, 112, 105, 108)
        for i in range(7, 10):
            setb(i, 107, 108, 104, 105)
        setb(10, 104, 105, 90, 92)
        setb(11, 93, 96, 91, 94)
        setb(12, 94, 99, 88, 89)
        setb(13, 89, 90, 87, 88)
        setb(14, 88, 101, 87, 100)
        df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c})
        breaks = [b for b in smc.analyze(df, 1, 1, 100).breaks]
        bos = [b.idx for b in breaks if b.kind == "BOS" and b.direction < 0][-1]
        choch = [b for b in breaks if b.kind == "CHoCH" and b.direction > 0][-1]
        self.assertEqual(choch.idx - bos - 1, 1)
        self.assertGreater(c[choch.idx], choch.level)
        # The bar between them wicks nowhere near a close through the level.
        self.assertLess(c[bos + 1], choch.level)

    def test_replay_buys_the_body_and_drops_a_close_through(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        t0 = 1_704_067_200_000
        n = 20
        o = np.full(n, 100.0)
        h = o + 1
        l = o - 1
        c = o.copy()

        def setb(i, oo, hh, ll, cc):
            o[i], h[i], l[i], c[i] = oo, hh, ll, cc

        for i in range(6):
            setb(i, 100 + i, 101 + i, 99 + i, 100.5 + i)
        setb(6, 106, 112, 105, 108)
        for i in range(7, 10):
            setb(i, 107, 108, 104, 105)
        setb(10, 104, 105, 90, 92)
        setb(11, 93, 96, 91, 94)
        setb(12, 94, 99, 86.5, 89)   # wick into the gap, close back above the far side
        setb(13, 89, 90, 80, 88)     # wick far through, close still inside
        setb(14, 88, 99.5, 87, 99.2)
        setb(16, 90, 91, 88.5, 89)
        m5 = pd.DataFrame({
            "ts": t0 + np.arange(n) * 5 * 60_000, "open": o, "high": h, "low": l,
            "close": c, "volume": np.ones(n),
        })
        h1 = pd.DataFrame([
            (t0 - 2 * 3600_000, 80, 86, 78, 82, 1),
            (t0 - 1 * 3600_000, 84, 87, 83, 85, 1),
            (t0, 90, 100, 88, 96, 1),
        ], columns=["ts", "open", "high", "low", "close", "volume"])
        kept = kent_fvg_v2.replay(m5, h1, h1.iloc[0:0], cfg)
        self.assertEqual(len(kept.setups), 1)
        setup = kept.setups[0]
        # Bar 13 is the last down candle. Its open is the limit; its wick low is the stop.
        self.assertEqual(setup.entry, 89.0)
        self.assertAlmostEqual(setup.stop, 79.94)
        self.assertEqual(setup.meta["ob_open"], 89.0)
        self.assertNotEqual(setup.entry, 99.0)
        blown = m5.copy()
        blown.loc[13, "close"] = 85  # close beyond the far side before the CHoCH
        self.assertEqual(kent_fvg_v2.replay(blown, h1, h1.iloc[0:0], cfg).setups, [])

    def test_a_fill_includes_trading_through_the_gap(self):
        gap = kent_fvg_v2.Imbalance("1h", 1, top=82, bottom=80, confirm_ts=0)
        self.assertTrue(kent_fvg_v2.filled(gap, 90, 81))
        self.assertTrue(kent_fvg_v2.filled(gap, 90, 79))
        self.assertFalse(kent_fvg_v2.filled(gap, 90, 85))


if __name__ == "__main__":
    unittest.main()
