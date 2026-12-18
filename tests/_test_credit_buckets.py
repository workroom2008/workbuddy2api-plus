"""积分分桶口径 v2.1.8：7 天窗口 / 企业单列 / point 过滤 / 对账。

实测样本（脱敏，2026-12-18 NAS 10 个个人账号）：12 月成长/活动包
寿命恰 7 天（同包码 code_007，靠到期时刻识别）；签到包寿命 31 天；
个人体验版 code_008 每号 500、抵扣截止 2034/35 哨兵、周期月结——
归永久，不得误判企业额度。旧缓存无 expire_source、无 schema。

口径：临期 = 到期时刻（抵扣截止优先、周期边界回退标推算）在未来
7 天内；其余永久；企业额度单列；point 过滤；已过期不进总积分且
不双重扣除；明细与总剩余差额显式 unreconciled。恒等式：
total = permanent + expiring + enterprise + unreconciled。
抓取失败不覆盖旧快照；明细分页拉全；明细与 summary 对账差额落盘。

Run with: python tests/run_all.py credit_buckets
"""
import datetime
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_accounts
import wb_settings


def stamp(offset_days):
    when = datetime.datetime.now() + datetime.timedelta(days=offset_days)
    return when.strftime("%Y-%m-%d %H:%M:%S")


def pkg(remain, **over):
    out = {"name": "P", "package_code": "code_007", "remain": remain,
           "used": 0, "size": remain, "unit": "credits"}
    out.update(over)
    return out


def make_account(credits=None, realm="cn"):
    data = {"uid": "u1", "accessToken": "token-u1", "realm": realm}
    if credits is not None:
        data["credits"] = credits
    return wb_accounts.Account(data)


class ClassifyTests(unittest.TestCase):
    def test_window_not_source(self):
        # 带抵扣截止但 14/30 天后到期：不算临期（旧口径高估）。
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100, expire_time=stamp(14), expire_source="deduction")),
            "permanent")
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100, expire_time=stamp(30), expire_source="deduction")),
            "permanent")
        # 7 天内到期算临期，含正好 7 天与只有周期边界（推算）。
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100, expire_time=stamp(6.9), expire_source="deduction")),
            "expiring")
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100, expire_time=stamp(3), expire_source="cycle")),
            "expiring")

    def test_trial_sentinel_is_permanent_not_enterprise(self):
        # 个人体验版：哨兵到期 + 月周期边界，归永久。
        trial = pkg(500, package_code="TCACA_code_008_x", no_expiry=True,
                    expire_time=stamp(3000), cycle_end_time=stamp(5))
        self.assertEqual(wb_accounts.classify_package_bucket(trial),
                         "permanent")
        # 无 no_expiry 标记的旧缓存靠哨兵天数兜底。
        legacy = pkg(500, package_code="TCACA_code_008_x",
                     expire_time=stamp(3000))
        self.assertEqual(wb_accounts.classify_package_bucket(legacy),
                         "permanent")

    def test_enterprise_point_expired(self):
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(500, package_code="enterprise", no_expiry=True,
                expire_source="cycle-reset")), "enterprise")
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(999, unit="point", expire_time=stamp(2))), "excluded")
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100, expire_time=stamp(-1))), "expired")
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100, is_expired=True, expire_time=stamp(30))), "expired")
        self.assertEqual(wb_accounts.classify_package_bucket(
            pkg(100)), "permanent")


class BucketIdentityTests(unittest.TestCase):
    def test_identity_with_diff_enterprise_point_expired(self):
        packages = [
            pkg(500, expire_time=stamp(3), expire_source="deduction"),
            pkg(2000, expire_time=stamp(5), expire_source="cycle"),
            pkg(500, no_expiry=True, expire_time=stamp(3000)),
            pkg(700, expire_time=stamp(14), expire_source="deduction"),
            pkg(300, package_code="enterprise",
                expire_source="cycle-reset", no_expiry=True),
            pkg(999, unit="point", expire_time=stamp(2)),
            pkg(150, is_expired=True, expire_time=stamp(-1)),
        ]
        out = wb_accounts.credit_buckets(packages, total_remain=4080)
        self.assertEqual(out["expiring"], 2500)
        self.assertEqual(out["estimated_expiring"], 2000)
        self.assertEqual(out["permanent"], 1200)
        self.assertEqual(out["enterprise"], 300)
        self.assertEqual(out["expired"], 150)
        self.assertEqual(out["excluded"], 999)
        self.assertEqual(out["unreconciled"], 80)
        self.assertEqual(out["permanent"] + out["expiring"]
                         + out["enterprise"] + out["unreconciled"],
                         out["total"])


class FinalizeTests(unittest.TestCase):
    def test_finalize_totals_reconcile_and_schema(self):
        account = make_account()
        packages = [
            pkg(500, expire_time=stamp(3), expire_source="deduction"),
            pkg(999, unit="point", expire_time=stamp(2)),
            pkg(150, is_expired=True, expire_time=stamp(-1)),
        ]
        credits = account._finalize_credits(packages, summary_remain=580)
        self.assertEqual(credits["schema"], wb_accounts.CREDITS_SCHEMA)
        self.assertEqual(credits["remain"], 500)
        self.assertEqual(credits["reconcile_diff"], 80)
        self.assertEqual(credits["buckets"]["expiring"], 500)
        point = [p for p in packages if p["unit"] == "point"][0]
        self.assertEqual(point["bucket"], "excluded")
        self.assertEqual(credits["earliest_expiring"]["remain"], 500)

    def test_finalize_summary_only_unreconciled(self):
        account = make_account()
        credits = account._finalize_credits(
            [], summary_remain=800, summary_totals=(800, 200, 1000),
            partial=True)
        self.assertEqual(credits["remain"], 800)
        self.assertEqual(credits["buckets"]["unreconciled"], 800)
        self.assertTrue(credits["partial"])


class FetchGuardTests(unittest.TestCase):
    def _cn_account(self):
        return make_account(credits={
            "remain": 1234, "size": 2000, "packages": [pkg(1234)],
            "updated_at": time.time() - 3600})

    def test_cn_detail_failure_keeps_snapshot(self):
        account = self._cn_account()
        summary = {"code": 0, "data": {"Packages": [
            {"PackageCode": "code_007", "CycleRemainCapacity": 1234}]}}

        def fake_http(url, **_kw):
            if "summary" in url or url.endswith(
                    wb_accounts.RESOURCE_SUMMARY_PATH):
                return summary
            raise RuntimeError("upstream boom")

        with mock.patch.object(wb_accounts, "http_json", fake_http), \
                mock.patch.object(account, "headers", return_value={}):
            res = account._fetch_credits_cn_detailed()
        self.assertFalse(res["ok"])
        self.assertTrue(res["kept_snapshot"])
        self.assertEqual(account.credits["remain"], 1234)

    def test_package_pages_paginates(self):
        account = make_account()
        calls = []

        def fake_http(url, data=None, **_kw):
            import json as _json
            page = _json.loads(data)["PageNumber"]
            calls.append(page)
            count = 200 if page == 1 else 3
            return {"code": 0, "data": {"Accounts": [
                {"AccountId": "a%d-%d" % (page, i)}
                for i in range(count)]}}

        with mock.patch.object(wb_accounts, "http_json", fake_http):
            accounts, error = account._fetch_package_pages(
                "http://x", {"PackageCodes": ["c"]}, {})
        self.assertIsNone(error)
        self.assertEqual(len(accounts), 203)
        self.assertEqual(calls, [1, 2])

    def test_fallback_empty_keeps_snapshot(self):
        account = make_account(
            credits={"remain": 900, "size": 1000, "packages": [pkg(900)]},
            realm="intl")
        empty = {"code": 0, "data": {"Response": {"Data": {"Accounts": []}}}}
        with mock.patch.object(wb_accounts, "http_json",
                               return_value=empty), \
                mock.patch.object(account, "headers", return_value={}):
            res = account._fetch_credits_fallback()
        self.assertFalse(res["ok"])
        self.assertEqual(account.credits["remain"], 900)

    def test_enterprise_error_keeps_snapshot(self):
        account = make_account(credits={
            "remain": 400, "size": 1000, "is_enterprise": True,
            "packages": [pkg(400, package_code="enterprise")]})
        with mock.patch.object(wb_accounts, "http_json",
                               return_value={"code": 500, "msg": "boom"}), \
                mock.patch.object(account, "headers", return_value={}):
            res = account._fetch_credits_enterprise()
        self.assertFalse(res["ok"])
        self.assertEqual(account.credits["remain"], 400)


class RefresherSchemaTests(unittest.TestCase):
    def test_outdated_schema_due_immediately(self):
        directory = tempfile.mkdtemp(prefix="credit-buckets-")
        wb_settings.set_credits_refresh_hours(directory, 12)
        pool = wb_accounts.AccountPool(directory, log=lambda _m: None)
        fresh_old_schema = make_account(credits={
            "remain": 1, "packages": [], "updated_at": time.time()})
        pool.accounts = [fresh_old_schema]
        refresher = wb_accounts.CreditsRefresher(pool)
        chosen = refresher.stalest_account(refresher.ttl_seconds())
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.uid, "u1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
