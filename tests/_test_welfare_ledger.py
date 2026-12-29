#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""福利总积分累计台账（wb_welfare）专项测试。

覆盖：基线按旧口径且不重复、新包只记一次、包消失不扣减、今日新增、
体验/购买/企业包排除、单账号 by_uid、空快照不钉基线、损坏文件回退。
运行：python3 tests/_test_welfare_ledger.py
"""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_welfare


def row(uid="u1", rid="r1", reason="每日签到奖励", name="签到积分包",
        size=100, realm="cn", create="2026-12-21 08:00:00",
        remain=None, expire=""):
    return {"uid": uid, "resource_id": rid, "grant_reason": reason,
            "name": name, "size": size, "realm": realm,
            "create_iso": create, "product": "",
            "remain": size if remain is None else remain,
            "expire_iso": expire, "no_expiry": not expire}


class WelfareLedgerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.now = time.mktime(time.strptime("2026-12-21 10:00:00",
                                             "%Y-%m-%d %H:%M:%S"))

    def test_baseline_legacy_sum_no_double_count(self):
        rows = [row(rid="a", size=100),                       # 旧口径计
                row(rid="b", reason="猫猫旅行奖励", name="猫猫包", size=50),  # 新口径，基线不计
                row(rid="c", reason="Buddy AI个人体验版", name="体验包", size=500)]
        first = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(first["total"], 100)
        self.assertEqual(first["today"], 0)
        # 第二次同一快照：全部已登记，不重复加
        second = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(second["total"], 100)

    def test_new_package_counted_once_and_today(self):
        wb_welfare.update_ledger(self.dir, [row(rid="a", size=100)], now=self.now)
        rows = [row(rid="a", size=100),
                row(rid="b", reason="成长计划任务奖励", name="成长包", size=30)]
        got = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(got["total"], 130)
        self.assertEqual(got["today"], 30)
        again = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(again["total"], 130)
        self.assertEqual(again["today"], 30)

    def test_disappeared_package_not_deducted(self):
        wb_welfare.update_ledger(self.dir, [row(rid="a", size=100)], now=self.now)
        got = wb_welfare.update_ledger(
            self.dir, [row(rid="b", reason="活动发放", name="活动包", size=20)],
            now=self.now)
        self.assertEqual(got["total"], 120)  # a 消失不扣，b 新增
        empty = wb_welfare.update_ledger(self.dir, [], now=self.now)
        self.assertEqual(empty["total"], 120)

    def test_exclusions(self):
        wb_welfare.update_ledger(self.dir, [row(rid="a", size=100)], now=self.now)
        rows = [row(rid="a", size=100),
                row(rid="x1", reason="体验版发放", name="体验包", size=500),
                row(rid="x2", reason="购买积分包", name="充值包", size=1000),
                row(rid="x3", reason="企业空间发放", name="企业包", size=2000),
                row(rid="x4", reason="抽奖奖励", name="抽奖包", size=10)]
        got = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(got["total"], 110)
        self.assertEqual(got["today"], 10)

    def test_by_uid_single_account(self):
        rows = [row(uid="u1", rid="a", size=100),
                row(uid="u2", rid="b", size=40)]
        wb_welfare.update_ledger(self.dir, rows, now=self.now)
        rows.append(row(uid="u2", rid="c", reason="连登奖励", name="连登包", size=7))
        got = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(got["total"], 147)
        self.assertEqual(got["by_uid"]["u1"]["total"], 100)
        self.assertEqual(got["by_uid"]["u1"]["today"], 0)
        self.assertEqual(got["by_uid"]["u2"]["total"], 47)
        self.assertEqual(got["by_uid"]["u2"]["today"], 7)

    def test_empty_snapshot_does_not_pin_baseline(self):
        got = wb_welfare.update_ledger(self.dir, [], now=self.now)
        self.assertEqual(got["total"], 0)
        self.assertFalse(os.path.exists(
            os.path.join(self.dir, wb_welfare.LEDGER_FILENAME)))
        got = wb_welfare.update_ledger(self.dir, [row(size=100)], now=self.now)
        self.assertEqual(got["total"], 100)

    def test_hash_key_when_no_resource_id(self):
        rows = [row(rid="", size=100)]
        wb_welfare.update_ledger(self.dir, rows, now=self.now)
        got = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(got["total"], 100)

    def test_corrupt_ledger_rebaselines(self):
        path = os.path.join(self.dir, wb_welfare.LEDGER_FILENAME)
        with open(path, "w") as fh:
            fh.write("{not json")
        got = wb_welfare.update_ledger(self.dir, [row(size=100)], now=self.now)
        self.assertEqual(got["total"], 100)
        with open(path) as fh:
            self.assertIn("seen", json.load(fh))

    def test_intl_realm_ignored(self):
        got = wb_welfare.update_ledger(
            self.dir, [row(realm="intl", size=999)], now=self.now)
        self.assertEqual(got["total"], 0)

    def test_entry_date_uses_package_create_date(self):
        # 12-27 创建、12-28 才被发现的包记在 12-27，不算今日新增
        wb_welfare.update_ledger(self.dir, [row(rid="a", size=100)],
                                 now=self.now)
        later = time.mktime(time.strptime("2026-12-28 10:00:00",
                                          "%Y-%m-%d %H:%M:%S"))
        rows = [row(rid="a", size=100),
                row(rid="b", size=100, create="2026-12-27 09:00:00"),
                row(rid="c", size=50, create="2026-12-28 09:00:00"),
                row(rid="d", size=30, create="2026-12-22 09:00:00"),
                row(rid="e", size=20, create="2026-12-21 09:00:00")]
        got = wb_welfare.update_ledger(self.dir, rows, now=later)
        self.assertEqual(got["today"], 50)
        self.assertEqual(got["yesterday"], 100)
        self.assertEqual(got["last7"], 50 + 100 + 30)  # 12-22..12-28
        self.assertEqual(got["by_uid"]["u1"]["yesterday"], 100)
        self.assertEqual(got["by_uid"]["u1"]["last7"], 180)

    def test_future_create_date_clamped_to_today(self):
        wb_welfare.update_ledger(self.dir, [row(rid="a", size=100)],
                                 now=self.now)
        got = wb_welfare.update_ledger(
            self.dir,
            [row(rid="b", size=10, create="2026-12-25 09:00:00")],
            now=self.now)
        self.assertEqual(got["today"], 10)

    def test_expiring_today_and_7d(self):
        rows = [row(rid="a", size=100, remain=80,
                    expire="2026-12-21 23:59:59"),          # 今日到期
                row(rid="b", size=100, remain=60,
                    expire="2026-12-28 23:59:59"),          # 7 天内
                row(rid="c", size=100, remain=40,
                    expire="2026-12-29 23:59:59"),          # 8 天后不算
                row(rid="d", size=500, remain=500),          # 无到期不算
                row(uid="u2", rid="e", size=100, remain=25,
                    expire="2026-12-21 00:00:01"),          # 今日到期
                row(uid="u2", rid="f", size=100, remain=0,
                    expire="2026-12-21 23:59:59")]          # 零剩余不算
        got = wb_welfare.update_ledger(self.dir, rows, now=self.now)
        self.assertEqual(got["expiring_today"], 105)
        self.assertEqual(got["expiring_7d"], 165)
        self.assertEqual(got["by_uid"]["u1"]["expiring_today"], 80)
        self.assertEqual(got["by_uid"]["u1"]["expiring_7d"], 140)
        self.assertEqual(got["by_uid"]["u2"]["expiring_today"], 25)
        # peek 无包快照：到期字段为 None，不拿 0 冒充
        peeked = wb_welfare.peek(self.dir, now=self.now)
        self.assertIsNone(peeked["expiring_today"])
        self.assertEqual(peeked["total"], got["total"])

    def test_partial_snapshot_never_baselines(self):
        # 单账号刷新（局部快照）在无台账时不建基线，防其余账号存量
        # 包日后被误算新增；全池快照建基线后局部推进照常登记。
        got = wb_welfare.update_ledger(self.dir, [row(rid="a", size=100)],
                                       now=self.now, complete=False)
        self.assertEqual(got["total"], 0)
        self.assertFalse(os.path.exists(
            os.path.join(self.dir, wb_welfare.LEDGER_FILENAME)))
        wb_welfare.update_ledger(
            self.dir, [row(rid="a", size=100), row(uid="u2", rid="b", size=40)],
            now=self.now)
        got = wb_welfare.update_ledger(
            self.dir, [row(rid="c", size=15)], now=self.now, complete=False)
        self.assertEqual(got["total"], 155)
        self.assertEqual(got["today"], 15)

    def test_advance_from_accounts_snapshot(self):
        class Acc:
            def __init__(self, uid, packages, updated=1):
                self.uid, self.realm = uid, "cn"
                self.credits = {"packages": packages,
                                "updated_at": updated}
        pkg = {"name": "签到积分包", "grant_reason": "每日签到奖励",
               "resource_id": "a", "size": 100, "remain": 90,
               "create_time": "2026-12-21 08:00:00",
               "expire_time": "2026-12-21 23:59:59"}
        # 全池但有账号缺快照 -> 降级不建基线
        got = wb_welfare.advance_from_accounts(
            self.dir, [Acc("u1", [pkg]), Acc("u2", [], updated=0)],
            now=self.now, complete=True)
        self.assertEqual(got["total"], 0)
        got = wb_welfare.advance_from_accounts(
            self.dir, [Acc("u1", [pkg])], now=self.now, complete=True)
        self.assertEqual(got["total"], 100)
        self.assertEqual(got["expiring_today"], 90)


if __name__ == "__main__":
    unittest.main(verbosity=2)
