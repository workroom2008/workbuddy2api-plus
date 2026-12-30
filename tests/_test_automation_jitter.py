"""Automation random stagger: offsets, shuffle, settings, off = legacy."""
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_scheduler
import wb_settings

CFG = dict(wb_settings.AUTOMATION_JITTER_DEFAULTS)


class PlanTests(unittest.TestCase):
    def test_offsets_increasing_gaps_in_range_window_bounded(self):
        for seed in range(50):
            offs = wb_scheduler.plan_stagger_offsets(
                10, CFG, rng=random.Random(seed))
            self.assertEqual(len(offs), 10)
            self.assertTrue(all(b > a for a, b in zip(offs, offs[1:])))
            self.assertLessEqual(offs[-1], CFG["window_minutes"] * 60)
            for a, b in zip(offs, offs[1:]):
                self.assertGreaterEqual(b - a, CFG["min_gap_s"] - 1e-9)
                self.assertLessEqual(b - a, CFG["max_gap_s"] + 1e-9)

    def test_many_accounts_scaled_into_window(self):
        offs = wb_scheduler.plan_stagger_offsets(
            200, CFG, rng=random.Random(1))
        self.assertLessEqual(offs[-1], CFG["window_minutes"] * 60 + 1e-9)

    def test_disabled_is_legacy_zeros_and_order(self):
        cfg = dict(CFG, enabled=False)
        self.assertEqual(wb_scheduler.plan_stagger_offsets(5, cfg),
                         [0.0] * 5)
        self.assertEqual(
            wb_scheduler.shuffled_accounts([1, 2, 3], cfg), [1, 2, 3])

    def test_shuffle_is_permutation_and_varies(self):
        orders = {tuple(wb_scheduler.shuffled_accounts(
            list(range(10)), CFG, rng=random.Random(seed)))
            for seed in range(20)}
        self.assertGreater(len(orders), 10)
        for order in orders:
            self.assertEqual(sorted(order), list(range(10)))

    def test_single_and_empty(self):
        self.assertEqual(wb_scheduler.plan_stagger_offsets(0, CFG), [])
        self.assertEqual(len(wb_scheduler.plan_stagger_offsets(1, CFG)), 1)


class SettingsTests(unittest.TestCase):
    def test_defaults_on(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(wb_settings.automation_jitter(d), CFG)

    def test_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as d:
            out = wb_settings.set_automation_jitter(
                d, {"enabled": False, "min_gap_s": 5, "max_gap_s": 15,
                    "window_minutes": 10})
            self.assertEqual(out, {"enabled": False, "min_gap_s": 5,
                                   "max_gap_s": 15, "window_minutes": 10})
            with self.assertRaises(ValueError):
                wb_settings.set_automation_jitter(d, {"enabled": "yes"})
            with self.assertRaises(ValueError):
                wb_settings.set_automation_jitter(d, {"min_gap_s": -1})
            with self.assertRaises(ValueError):
                wb_settings.set_automation_jitter(d, {"window_minutes": 0})




class ManualBatchTests(unittest.TestCase):
    """手动批量与自动共用同一开关：打乱+随机间隔，关时旧行为。"""

    def _plan(self, cfg):
        import wb_proxy
        with tempfile.TemporaryDirectory() as d:
            wb_settings.set_automation_jitter(d, cfg)
            old = wb_proxy.ACCOUNTS_DIR
            wb_proxy.ACCOUNTS_DIR = d
            try:
                lines = []
                ordered, waits, on = wb_proxy._manual_stagger_plan(
                    list(range(10)), "一键做任务领积分", emit=lines.append)
            finally:
                wb_proxy.ACCOUNTS_DIR = old
        return ordered, waits, on, lines

    def test_manual_plan_shuffles_and_waits_in_range(self):
        ordered, waits, on, lines = self._plan(
            {"enabled": True, "min_gap_s": 30, "max_gap_s": 180,
             "window_minutes": 60})
        self.assertTrue(on)
        self.assertEqual(sorted(ordered), list(range(10)))
        self.assertEqual(waits[0], 0.0)  # 首账号立即开始
        for w in waits[1:]:
            self.assertGreaterEqual(w, 30 - 1e-9)
            self.assertLessEqual(w, 180 + 1e-9)
        self.assertTrue(any("随机错峰已启用" in l for l in lines))

    def test_manual_plan_disabled_is_legacy(self):
        ordered, waits, on, _ = self._plan({"enabled": False})
        self.assertFalse(on)
        self.assertEqual(ordered, list(range(10)))
        self.assertEqual(waits, [0.0] * 10)

    def test_manual_plan_single_account_no_wait(self):
        import wb_proxy
        ordered, waits, on = wb_proxy._manual_stagger_plan([1], "x")
        self.assertEqual((ordered, waits, on), ([1], [0.0], False))
if __name__ == "__main__":
    unittest.main()
