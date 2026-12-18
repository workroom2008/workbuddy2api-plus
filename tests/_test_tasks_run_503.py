"""一键做任务裸 503 回归 + 任务自动化优化（v2.4.1）。

2026-12-18 NAS 实测：POST /tasks/run 任务其实跑完了，最后一步
fetch_credits 因上游 AccountId 为 int、去重代码 .strip() 抛
AttributeError，异常穿透 HTTP handler 掐连接，反代回裸 503，
前端只显示「任务执行失败: 503」，已领积分与进度全丢，后续账号
也不再跑。本套件钉住：

  * AccountId int/str/缺失三种形态去重都不崩、不翻倍；
  * fetch_credits 永不抛异常（失败保留旧快照、报可读原因）；
  * 领奖 already_claimed 幂等成功且不重复计数；chat 域业务拒绝
    降级 Web 成长中心域兜底；两边失败透传可读原因；
  * locked（未解锁）/已领取任务跳过不报错；补领清扫判据 target>0；
  * 流水末尾补领清扫（web+mp 去重）不漏领达标任务；
  * 逐账号隔离：单账号异常不中断整批，结果逐账号列明；
  * 异步 job 实时日志 + 重复点击附着同一 job；
  * 前端异步轮询进度、部分失败明确报数、报错不再是裸状态码。

Run with: python tests/_test_tasks_run_503.py
"""
import io
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from _isolated_dirs import isolated_data_dirs  # noqa: E402

_TMP = isolated_data_dirs("wb-tasks-503-")

import wb_accounts  # noqa: E402
import wb_plus  # noqa: E402
import wb_proxy as P  # noqa: E402
import wb_tasks as T  # noqa: E402


def make_account(**over):
    data = {"uid": "u1", "nickname": "t", "accessToken": "x",
            "realm": "cn", "enabled": True}
    data.update(over)
    return wb_accounts.Account(data)


class IntAccountIdTests(unittest.TestCase):
    def test_dedup_key_types(self):
        self.assertEqual(wb_accounts.package_dedup_key({"AccountId": 123}),
                         "123")
        self.assertEqual(wb_accounts.package_dedup_key({"AccountId": "a1"}),
                         "a1")
        self.assertEqual(wb_accounts.package_dedup_key({}), "")
        self.assertEqual(
            wb_accounts.package_dedup_key({"PackageCode": "p"}), "p")

    def test_fallback_int_account_id_dedupes(self):
        acc = make_account()
        resp = {"code": 0, "data": {"Response": {"Data": {"Accounts": [
            {"AccountId": 123456, "PackageCode": "p1", "ResourceId": "r1",
             "CapacityRemain": 100, "CapacityUsed": 0, "CapacitySize": 100},
            {"AccountId": 123456, "PackageCode": "p1", "ResourceId": "r1",
             "CapacityRemain": 100, "CapacityUsed": 0, "CapacitySize": 100},
            {"AccountId": "abc", "PackageCode": "p2", "ResourceId": "r2",
             "CapacityRemain": 50, "CapacityUsed": 0, "CapacitySize": 50},
        ]}}}}
        with mock.patch.object(wb_accounts, "http_json", return_value=resp), \
                mock.patch.object(acc, "headers", return_value={}):
            res = acc._fetch_credits_fallback()
        self.assertTrue(res["ok"], res)
        self.assertEqual(acc.credits["remain"], 150)
        self.assertEqual(len(acc.credits["packages"]), 2)

    def test_fetch_credits_never_raises(self):
        acc = make_account(credits={"remain": 900, "size": 1000,
                                    "packages": []})
        with mock.patch.object(acc, "_fetch_credits_raw",
                               side_effect=AttributeError("boom")):
            res = acc.fetch_credits()
        self.assertFalse(res["ok"])
        self.assertIn("boom", res["error"])
        self.assertEqual(acc.credits["remain"], 900)


class FakeResp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class StubTaskAccount:
    uid = "uid-12345678"
    nickname = "stub"
    realm = "cn"
    proxy = ""
    access_token = "tok"
    credits = {"remain": 100}

    def headers(self, purpose="chat"):
        return {}

    def is_enterprise(self):
        return False

    def fetch_credits(self):
        raise AttributeError("'int' object has no attribute 'strip'")


class ClaimTests(unittest.TestCase):
    def _claim_with(self, responses):
        """responses: 按调用顺序的 (url_substr, payload_or_httperror)。"""
        calls = []

        def fake_urlopen(req, timeout=15, proxy=""):
            calls.append(req.full_url)
            payload = responses[len(calls) - 1]
            if isinstance(payload, Exception):
                raise payload
            return FakeResp(payload)

        acc = StubTaskAccount()
        with mock.patch.object(T._accounts, "urlopen", fake_urlopen):
            res = T.claim_task(acc, "chat_5")
        return res, calls

    def test_already_claimed_idempotent_no_double_count(self):
        res, calls = self._claim_with([
            {"code": 0, "data": {"already_claimed": True, "credit": 100}}])
        self.assertTrue(res["ok"])
        self.assertEqual(res["credit"], 0)
        self.assertTrue(res["already_claimed"])
        self.assertEqual(len(calls), 1)

    def test_chat_business_reject_falls_back_to_web(self):
        res, calls = self._claim_with([
            {"code": 40001, "msg": "task not completed"},
            {"code": 0, "data": {"credit": 80, "energy": 5}},
        ])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["credit"], 80)
        self.assertEqual(len(calls), 2)
        self.assertIn("www.workbuddy.cn", calls[1])

    def test_both_fail_readable_msg(self):
        err = urllib.error.HTTPError(
            "http://x", 400, "Bad", {},
            io.BytesIO(json.dumps({"msg": "chat says no"}).encode()))
        res, _calls = self._claim_with([
            err, {"code": 40001, "msg": "web says no"}])
        self.assertFalse(res["ok"])
        self.assertEqual(res["msg"], "web says no")


class ClaimableTests(unittest.TestCase):
    def test_locked_claimed_and_zero_target_skipped(self):
        tasks = [
            {"task_code": "a", "status": "completed", "current": 1,
             "target": 1},
            {"task_code": "b", "status": "claimed", "current": 1,
             "target": 1},
            {"task_code": "c", "status": "completed", "current": 1,
             "target": 1, "locked": True},
            {"task_code": "d", "status": "accepted", "current": 0,
             "target": 0},
            {"task_code": "e", "status": "accepted", "current": 3,
             "target": 5},
        ]
        got = [t["task_code"] for t in wb_plus.claimable_tasks(tasks)]
        self.assertEqual(got, ["a"])


class SweepAndPipelineTests(unittest.TestCase):
    def test_final_sweep_claims_unknown_skips_locked_claimed(self):
        acc = StubTaskAccount()
        web = [
            {"task_code": "known", "name": "已知", "status": "completed",
             "current": 1, "target": 1},
            {"task_code": "new_code", "name": "新码", "status": "accepted",
             "current": 2, "target": 2},
            {"task_code": "locked_one", "name": "锁定", "status": "completed",
             "current": 1, "target": 1, "locked": True},
            {"task_code": "done", "name": "已领", "status": "claimed",
             "current": 1, "target": 1},
        ]
        mp = web + [{"task_code": "Sequential_Tasks_9", "name": "小程序",
                     "status": "completed", "current": 1, "target": 1}]
        claimed = []

        def fake_claim(account, code, mp=False):
            claimed.append((code, mp))
            return {"ok": True, "credit": 10}

        logs = []

        def fake_fetch(account, mp=False):
            return mp_list if mp else web

        mp_list = mp
        with mock.patch.object(T, "fetch_growth_tasks", fake_fetch), \
                mock.patch.object(T, "claim_task", fake_claim):
            earned = T._final_claim_sweep(acc, logs, gap=0)
        self.assertEqual(earned, 30)
        self.assertEqual(sorted(c for c, _ in claimed),
                         ["Sequential_Tasks_9", "known", "new_code"])
        self.assertIn(("Sequential_Tasks_9", True), claimed)

    def test_run_growth_tasks_survives_fetch_credits_crash(self):
        acc = StubTaskAccount()
        claimed_task = {"task_code": "chat_5", "name": "对话", "status": "claimed",
                        "task_type": "single", "current": 5, "target": 5,
                        "locked": False, "unforgeable": False}
        with mock.patch.object(T, "fetch_growth_tasks",
                               return_value=[claimed_task]), \
                mock.patch.object(T, "run_miniprogram_tasks",
                                  return_value={"ok": True, "logs": [],
                                                "earned_credit": 0}), \
                mock.patch.object(T, "do_cat_travel",
                                  return_value={"ok": True, "msg": ""}), \
                mock.patch.object(T, "do_buddy_open",
                                  return_value={"ok": True, "action": "idle"}), \
                mock.patch.object(T, "task_pool_changes",
                                  return_value={"new": [], "expiring": []}):
            res = T.run_growth_tasks(acc, gap=0)
        self.assertTrue(res["ok"], res)
        self.assertTrue(any("积分余额刷新失败" in l for l in res["logs"]),
                        res["logs"])


class BatchIsolationTests(unittest.TestCase):
    def test_one_account_failure_does_not_stop_batch(self):
        class Acc:
            def __init__(self, uid):
                self.uid = uid
                self.nickname = uid
                self.realm = "cn"

        def fake_run(acc, gap=1.0, claim=True, on_log=None):
            if acc.uid == "bad":
                raise RuntimeError("upstream exploded")
            if on_log:
                on_log("✓ 任务 [x] 领奖成功: +50 积分")
            return {"ok": True, "earned_credit": 50, "logs": ["done"]}

        emitted = []
        with mock.patch.object(T, "run_growth_tasks", fake_run), \
                mock.patch.object(P.time, "sleep", lambda *_: None):
            # run_tasks_batch imports run_growth_tasks from wb_tasks
            res = P.run_tasks_batch([Acc("bad"), Acc("good")],
                                    emit=emitted.append)
        self.assertFalse(res["ok"])
        self.assertTrue(res["partial"])
        self.assertEqual(res["success_count"], 1)
        self.assertEqual(res["fail_count"], 1)
        self.assertEqual(res["credit_added"], 50)
        bad = [r for r in res["results"] if r["uid"] == "bad"][0]
        self.assertIn("upstream exploded", bad["error"])
        self.assertTrue(any("✗ 失败" in l for l in res["logs"]))
        self.assertTrue(any("领奖成功" in l for l in emitted))

    def test_async_job_live_logs_and_attach(self):
        gate = threading.Event()

        def slow_batch(targets, claim=True, emit=None):
            emit("第一行进度")
            gate.wait(5)
            emit("最后一行")
            return {"ok": True, "partial": False, "credit_added": 7,
                    "logs": ["第一行进度", "最后一行"], "results": [],
                    "success_count": 1, "fail_count": 0,
                    "accounts_count": 1, "msg": "成功 1/1"}

        class Acc:
            uid = "u1"
            nickname = "n1"
            realm = "cn"

        with P._TASK_JOBS_LOCK:
            P._TASK_JOBS.clear()
        with mock.patch.object(P, "run_tasks_batch", slow_batch):
            snap = P.start_tasks_job([Acc()])
            self.assertEqual(snap["state"], "running")
            snap2 = P.start_tasks_job([Acc()])
            self.assertEqual(snap2["job_id"], snap["job_id"])
            self.assertTrue(snap2.get("attached"))
            deadline = time.time() + 5
            while time.time() < deadline:
                with P._TASK_JOBS_LOCK:
                    logs = list(P._TASK_JOBS[snap["job_id"]]["logs"])
                if logs:
                    break
                time.sleep(0.05)
            self.assertEqual(logs, ["第一行进度"])
            gate.set()
            deadline = time.time() + 5
            while time.time() < deadline:
                with P._TASK_JOBS_LOCK:
                    job = P._TASK_JOBS[snap["job_id"]]
                    state = job["state"]
                if state == "done":
                    break
                time.sleep(0.05)
            self.assertEqual(state, "done")
            with P._TASK_JOBS_LOCK:
                done = P._task_job_snapshot(P._TASK_JOBS[snap["job_id"]])
            self.assertEqual(done["credit_added"], 7)
            self.assertEqual(done["logs"], ["第一行进度", "最后一行"])


class FrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "dashboard.html"),
                  encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_async_poll_and_partial_report(self):
        self.assertIn("payload.async = true", self.html)
        self.assertIn("/tasks/run/status?id=", self.html)
        self.assertIn("部分完成", self.html)
        self.assertIn("未完成", self.html)
        self.assertIn("r.fail_count", self.html)

    def test_postjson_no_bare_status(self):
        self.assertIn("服务无响应或网关错误", self.html)
        self.assertNotIn("parsed.error.message) || r.status", self.html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
