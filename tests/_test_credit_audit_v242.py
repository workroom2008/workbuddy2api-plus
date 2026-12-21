#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.4.2 积分审计 8 条专项测试。

1 consume 同步扣包+buckets  2 风险分/渐隐/硬排空/保留线豁免
3 任务对账差额  4 到期批次+去重  5 趋势回归+池告警口径
6 permanent_8_30  7 停用低频刷新  8 预算收口（设置层）
运行：python3 tests/_test_credit_audit_v242.py
"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_accounts
import wb_plus
import wb_settings


def pkg(remain, days, **kw):
    expire = time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(time.time() + days * 86400))
    base = {"remain": remain, "used": 0, "size": remain, "unit": "credit",
            "expire_time": expire, "expire_source": "deduction",
            "no_expiry": False, "is_expired": False, "package_code": "bonus"}
    base.update(kw)
    return base


def account(uid="u1", packages=None, remain=None):
    acc = wb_accounts.Account.__new__(wb_accounts.Account)
    import threading
    acc.uid = uid
    acc.realm = "cn"
    acc.enabled = True
    acc.access_token = "tok"
    acc.reserve_credits = 0
    acc.expiring_window_days = 7
    acc.expiry_hard_drain = 0
    acc._balance_lock = threading.Lock()
    packages = packages or []
    total = remain if remain is not None else sum(p["remain"] for p in packages)
    acc.credits = {"remain": total, "used": 0, "size": total,
                   "packages": packages, "updated_at": time.time(), "schema": 2}
    return acc


class ConsumeSyncTest(unittest.TestCase):
    def test_deducts_earliest_expiry_first_and_rebuckets(self):
        acc = account(packages=[pkg(100, 20), pkg(50, 2)])
        acc.consume_credit(60)
        pkgs = acc.credits["packages"]
        self.assertEqual(pkgs[1]["remain"], 0)     # 临期包先扣完
        self.assertEqual(pkgs[0]["remain"], 90)
        self.assertEqual(acc.credits["remain"], 90)
        buckets = acc.credits["buckets"]
        self.assertEqual(buckets["expiring"], 0)
        self.assertEqual(buckets["permanent"], 90)
        self.assertEqual(buckets["unreconciled"], 0)  # 不再负差额

    def test_permanent_8_30_split(self):
        buckets = wb_accounts.credit_buckets(
            [pkg(100, 20), pkg(50, 60), pkg(10, 3)])
        self.assertEqual(buckets["permanent"], 150)
        self.assertEqual(buckets["permanent_8_30"], 100)
        self.assertEqual(buckets["expiring"], 10)


class RiskScoreTest(unittest.TestCase):
    def test_score_all_packages_and_fade_band(self):
        near = account(packages=[pkg(100, 1)])
        far = account(packages=[pkg(100, 6)])
        fade = account(packages=[pkg(100, 10)])   # 窗口外渐隐带
        outside = account(packages=[pkg(100, 30)])
        self.assertGreater(near.expiry_risk_score(), far.expiry_risk_score())
        self.assertGreater(fade.expiry_risk_score(), 0)
        self.assertLess(fade.expiry_risk_score(), far.expiry_risk_score())
        self.assertEqual(outside.expiry_risk_score(), 0)
        multi = account(packages=[pkg(100, 1), pkg(100, 1)])
        self.assertAlmostEqual(multi.expiry_risk_score(),
                               2 * near.expiry_risk_score(), places=4)

    def test_reserve_exempt_for_expiring(self):
        acc = account(packages=[pkg(50, 2)], remain=50)
        acc.reserve_credits = 100
        self.assertFalse(acc.reserve_blocked())
        acc2 = account(packages=[pkg(50, 60)], remain=50)
        acc2.reserve_credits = 100
        self.assertTrue(acc2.reserve_blocked())

    def test_expires_today(self):
        self.assertTrue(account(packages=[pkg(10, 0.5)]).expires_today())
        self.assertFalse(account(packages=[pkg(10, 3)]).expires_today())


class ExpiryBatchTest(unittest.TestCase):
    def test_batches_sum_window_packages(self):
        rows = [{"uid": "u1", "days": 1, "credit": 30, "expire_date": "2026-12-22"},
                {"uid": "u1", "days": 1.2, "credit": 20, "expire_date": "2026-12-22"},
                {"uid": "u1", "days": 3, "credit": 10, "expire_date": "2026-12-24"},
                {"uid": "u2", "days": 9, "credit": 99, "expire_date": "2026-12-30"}]
        batches = wb_plus.expiry_batches(rows, 3)
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0]["credit"], 50)
        self.assertEqual(batches[0]["batch_key"], "u1|2026-12-22")

    def test_dedupe_max_three_persisted(self):
        d = tempfile.mkdtemp()
        alert = {"rule": "credit_expiring", "batch_key": "u1|2999-01-01"}
        for _ in range(3):
            kept, suppressed = wb_plus.filter_expiry_alerts(d, [alert])
            self.assertEqual(len(kept), 1)
            wb_plus.mark_expiry_alerts_sent(d, kept)
        kept, suppressed = wb_plus.filter_expiry_alerts(d, [alert])
        self.assertEqual(kept, [])
        self.assertEqual(suppressed, 1)


class TrendAlertTest(unittest.TestCase):
    def test_regression_last_7_days(self):
        now = time.time()
        pts = [(now - 30 * 86400, 100000)] + [
            (now - d * 86400, 1000 - (6 - d) * 100, 50) for d in range(6, -1, -1)]
        trend = wb_plus.balance_trend(pts, now=now)
        self.assertAlmostEqual(trend["slope_per_day"], -100, delta=1)
        self.assertEqual(trend["latest_expiring"], 50)

    def test_pool_alert_new_caliber(self):
        alerts = wb_plus.evaluate_alerts(
            {"days_to_empty": 3, "expiring_ratio_pct": 45,
             "pool_usage_pct": 10})
        rules = [a["rule"] for a in alerts]
        self.assertIn("pool_days_low", rules)
        self.assertIn("pool_expiring_ratio_high", rules)
        self.assertNotIn("pool_pct_high", rules)


class DisabledRefreshTest(unittest.TestCase):
    def test_disabled_only_after_48h_and_no_enabled_due(self):
        pool = type("P", (), {})()
        import threading
        pool._lock = threading.Lock()
        pool.dir = tempfile.mkdtemp()
        fresh = account("fresh", packages=[pkg(10, 60)])
        stale_disabled = account("dis", packages=[pkg(10, 60)])
        stale_disabled.enabled = False
        stale_disabled.credits["updated_at"] = time.time() - 72 * 3600
        pool.accounts = [fresh, stale_disabled]
        refresher = wb_accounts.CreditsRefresher(pool)
        chosen = refresher.stalest_account(12 * 3600)
        self.assertEqual(chosen.uid, "dis")
        stale_disabled.credits["updated_at"] = time.time() - 24 * 3600
        self.assertIsNone(refresher.stalest_account(12 * 3600))


class BudgetMergeTest(unittest.TestCase):
    def test_daily_credit_limit_settable_global(self):
        d = tempfile.mkdtemp()
        wb_settings.set_limit(d, "daily_credit_limit", "global", 500)
        values = wb_settings.limit_values(d, "daily_credit_limit")
        self.assertEqual(values["global"], 500)
        self.assertIn("expiry_hard_drain", wb_settings.LIMIT_KEYS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
