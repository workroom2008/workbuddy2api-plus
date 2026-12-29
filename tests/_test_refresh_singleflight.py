"""刷新单飞结果复用 + 旋转丢失保护（ambiguous 宽限/退避/落盘重试）。

覆盖 Account.refresh() 的三条新语义：
  1. 单飞复用：并发排队者复用前一位的刷新结果，不再打上游；刷新完成
     后才到达的顺序调用（401 后刷新、手动刷新）照常自己打上游，
     force=True 绕过复用与退避。
  2. 旋转丢失保护：网络类失败（响应可能已在上游旋转、只是没回到本机）
     不标 token_expired，进 ambiguous 退避 + 宽限；宽限期内紧跟的 401
     （refresh 本身、note_error、积分路径）暂不判死，窗口过后才判。
  3. 落盘失败：新 token 内存保留并重试落盘，绝不回退旧 token，
     refresh() 仍报成功，pending 在下一次 refresh/save 时重试。

全部打桩 http_json，不碰外网。
"""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _isolated_dirs import isolated_data_dirs  # noqa: E402

_TMP = isolated_data_dirs("wb-refresh-singleflight-")

import wb_accounts  # noqa: E402


def make_jwt(exp, jti="t"):
    def seg(obj):
        raw = json.dumps(obj).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return "%s.%s.sig" % (seg({"alg": "none"}), seg({"exp": int(exp), "jti": jti}))


def make_account(uid="uid-refresh", expires_in=3600, realm="intl", path=None):
    return wb_accounts.Account({
        "uid": uid, "nickname": uid, "domain": "www.workbuddy.ai",
        "realm": realm, "accessToken": make_jwt(time.time() + expires_in, "old"),
        "refreshToken": "refresh-old",
        "expiresAt": int(time.time() + expires_in), "enabled": True,
    }, path=path)


def ok_payload(jti="new", refresh="refresh-new"):
    return {"code": 0, "data": {
        "accessToken": make_jwt(time.time() + 7200, jti),
        "refreshToken": refresh}}


def http_error(code, body=b"{}", headers=None):
    import email.message
    hdrs = email.message.Message()
    for name, value in (headers or {}).items():
        hdrs[name] = value
    return urllib.error.HTTPError(
        "https://www.workbuddy.ai/v2/plugin/auth/token/refresh",
        code, "Error", hdrs, io.BytesIO(body))


class RefreshTestBase(unittest.TestCase):
    def stub_http(self, side_effect):
        calls = []

        def fake(url, **kwargs):
            calls.append(kwargs)
            return side_effect(len(calls), kwargs)

        patcher = mock.patch.object(wb_accounts, "http_json", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def run_concurrent(self, account, leader_effect, follower_kwargs=None):
        """leader 先进入 http_json 并阻塞，follower 排队后放行 leader。"""
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def fake(url, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                entered.set()
                release.wait(10)
            return leader_effect(len(calls), kwargs)

        results = {}
        with mock.patch.object(wb_accounts, "http_json", fake):
            leader = threading.Thread(
                target=lambda: results.__setitem__("leader", account.refresh()))
            leader.start()
            self.assertTrue(entered.wait(10), "leader 没进入刷新")
            follower = threading.Thread(target=lambda: results.__setitem__(
                "follower", account.refresh(**(follower_kwargs or {}))))
            follower.start()
            time.sleep(0.25)          # 让 follower 真排进锁外队列
            release.set()
            leader.join(10)
            follower.join(10)
        self.assertFalse(leader.is_alive() or follower.is_alive())
        return results, calls


class SingleflightTests(RefreshTestBase):
    def test_concurrent_callers_share_one_refresh(self):
        account = make_account()
        results, calls = self.run_concurrent(
            account, lambda n, kw: ok_payload())
        self.assertEqual(results, {"leader": True, "follower": True})
        self.assertEqual(len(calls), 1, "排队者不该再打上游")
        self.assertEqual(account.refresh_token, "refresh-new")
        # 刷新是非幂等旋转：http_json 内部重试必须关掉，否则响应丢失时
        # 会拿已被消费的旧 refresh token 重打撞 401。
        self.assertEqual(calls[0].get("retries"), 1)

    def test_sequential_call_after_success_refreshes_again(self):
        # 401 后刷新 / 手动刷新是顺序调用：刚刷新成功不吞掉下一次。
        account = make_account()
        payloads = [ok_payload("n1", "r1"), ok_payload("n2", "r2")]
        calls = self.stub_http(lambda n, kw: payloads[n - 1])
        self.assertTrue(account.refresh())
        self.assertTrue(account.refresh())
        self.assertEqual(len(calls), 2)
        self.assertEqual(account.refresh_token, "r2")

    def test_force_bypasses_reuse(self):
        account = make_account()
        payloads = [ok_payload("n1", "r1"), ok_payload("n2", "r2")]
        results, calls = self.run_concurrent(
            account, lambda n, kw: payloads[n - 1],
            follower_kwargs={"force": True})
        self.assertEqual(results, {"leader": True, "follower": True})
        self.assertEqual(len(calls), 2, "force 应自己打一次上游")

    def test_concurrent_failure_is_shared_then_backoff_gates(self):
        account = make_account()

        def effect(n, kw):
            if n == 1:
                raise urllib.error.URLError("timed out")
            return ok_payload()

        results, calls = self.run_concurrent(account, effect)
        self.assertEqual(results, {"leader": False, "follower": False})
        self.assertEqual(len(calls), 1, "失败结果同样单飞复用")
        self.assertFalse(account.token_expired)
        self.assertTrue(account._refresh_grace_active())
        self.assertGreater(account._refresh_backoff_remaining(), 0)
        # 退避期内顺序调用也被门控，不打上游。
        with mock.patch.object(wb_accounts, "http_json",
                               side_effect=AssertionError("不该打上游")):
            self.assertFalse(account.refresh())
        # 退避过后宽限重试：上游没旋转/有复用宽限时救回账号，状态清零。
        account._refresh_backoff_until = 0
        calls = self.stub_http(lambda n, kw: ok_payload())
        self.assertTrue(account.refresh())
        self.assertEqual(len(calls), 1)
        self.assertFalse(account._refresh_grace_active())
        self.assertEqual(account._refresh_ambiguous_streak, 0)


class AmbiguousGraceTests(RefreshTestBase):
    def test_network_failure_does_not_mark_expired(self):
        for exc in (urllib.error.URLError("timed out"), TimeoutError("t"),
                    ConnectionResetError("reset"), http_error(500),
                    http_error(502, b"<html>bad gateway</html>")):
            with self.subTest(exc=repr(exc)):
                account = make_account()
                self.stub_http(lambda n, kw, e=exc: (_ for _ in ()).throw(e))
                self.assertFalse(account.refresh())
                self.assertFalse(account.token_expired)
                self.assertTrue(account._refresh_grace_active())
                self.assertTrue(account.public()["refreshAmbiguous"])
                self.assertIsNotNone(account.public()["refreshBackoffFor"])

    def test_definitive_401_marks_expired(self):
        account = make_account()
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(
            http_error(401, b'{"code":401,"msg":"unauthorized"}')))
        self.assertFalse(account.refresh())
        self.assertTrue(account.token_expired)
        self.assertFalse(account._refresh_grace_active())

    def test_proxy_html_401_is_not_auth_failure(self):
        account = make_account()
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(http_error(
            401, b"<html><title>401 Authorization Required</title></html>")))
        self.assertFalse(account.refresh())
        self.assertFalse(account.token_expired)
        self.assertFalse(account._refresh_grace_active())

    def test_invalid_token_challenge_is_auth_failure(self):
        account = make_account()
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(http_error(
            401, b"<html>unauthorized</html>",
            {"WWW-Authenticate": 'Bearer error="invalid_token"'})))
        self.assertFalse(account.refresh())
        self.assertTrue(account.token_expired)

    def test_other_http_and_tls_failures_are_not_ambiguous(self):
        for exc in (http_error(429), http_error(403),
                    wb_accounts.TLSVerifyError("certificate verify failed")):
            with self.subTest(exc=repr(exc)):
                account = make_account()
                self.stub_http(lambda n, kw, e=exc: (_ for _ in ()).throw(e))
                self.assertFalse(account.refresh())
                self.assertFalse(account.token_expired)
                self.assertFalse(account._refresh_grace_active())
                self.assertEqual(account._refresh_backoff_remaining(), 0)

    def test_401_right_after_ambiguous_gets_grace_then_marks(self):
        account = make_account()
        effects = [urllib.error.URLError("lost"),
                   http_error(401, b'{"msg":"unauthorized"}'),
                   http_error(401, b'{"msg":"unauthorized"}')]

        def effect(n, kw):
            raise effects[n - 1]

        self.stub_http(effect)
        self.assertFalse(account.refresh())          # ambiguous
        account._refresh_backoff_until = 0           # 退避过，宽限重试
        self.assertFalse(account.refresh())          # 401，但宽限内
        self.assertFalse(account.token_expired, "宽限内不立即判死")
        self.assertGreater(account._refresh_backoff_remaining(), 0)
        # 宽限窗口过后同样的 401 照常判死（宽限有界，不无限赦免）。
        account._refresh_backoff_until = 0
        account._refresh_ambiguous_until = time.time() - 1
        self.assertFalse(account.refresh())
        self.assertTrue(account.token_expired)

    def test_note_error_401_in_grace_does_not_mark(self):
        account = make_account()
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(
            urllib.error.URLError("lost")))
        self.assertFalse(account.refresh())
        account.note_error("HTTP 401")               # 紧跟的请求 401
        self.assertFalse(account.token_expired)
        self.assertGreater(account.cooldown_until, time.time())
        account._refresh_ambiguous_until = time.time() - 1
        account.note_error("HTTP 401")               # 宽限过后照常判死
        self.assertTrue(account.token_expired)

    def test_note_success_clears_ambiguous(self):
        account = make_account()
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(
            urllib.error.URLError("lost")))
        self.assertFalse(account.refresh())
        account.note_success()
        self.assertFalse(account._refresh_grace_active())
        self.assertEqual(account._refresh_backoff_remaining(), 0)

    def test_ready_uses_still_valid_token_during_backoff(self):
        account = make_account(expires_in=60)
        calls = self.stub_http(lambda n, kw: (_ for _ in ()).throw(
            urllib.error.URLError("lost")))
        self.assertFalse(account.refresh())
        self.assertTrue(account.ready(), "token 没过期，退避期先用它接单")
        self.assertEqual(len(calls), 1, "ready 不该在退避期打刷新")
        account.expires_at = int(time.time() - 10)
        self.assertFalse(account.ready(), "token 已过期且退避中，不接单")
        self.assertEqual(len(calls), 1)

    def test_credits_401_in_grace_does_not_mark(self):
        account = make_account(realm="cn")
        account._refresh_ambiguous_until = time.time() + 600
        account._refresh_backoff_until = time.time() + 600
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(
            http_error(401, b'{"msg":"unauthorized"}')))
        res = account._fetch_credits_cn_detailed()
        self.assertFalse(res["ok"])
        self.assertFalse(res["need_relogin"])
        self.assertFalse(account.token_expired)

    def test_credits_401_without_grace_marks(self):
        account = make_account(realm="cn")
        account.refresh_token = ""
        self.stub_http(lambda n, kw: (_ for _ in ()).throw(
            http_error(401, b'{"msg":"unauthorized"}')))
        res = account._fetch_credits_cn_detailed()
        self.assertFalse(res["ok"])
        self.assertTrue(res["need_relogin"])
        self.assertTrue(account.token_expired)


class PersistTests(RefreshTestBase):
    def test_save_failure_retries_then_succeeds(self):
        tmp = tempfile.mkdtemp(prefix="wb-refresh-persist-")
        account = make_account(path=os.path.join(tmp, "uid-refresh.json"))
        attempts = []

        def flaky_save(directory):
            attempts.append(directory)
            if len(attempts) < 3:
                raise OSError("disk busy")
            account._refresh_persist_pending = False
            return account.path

        account.save = flaky_save
        self.stub_http(lambda n, kw: ok_payload())
        self.assertTrue(account.refresh())
        self.assertEqual(len(attempts), 3)
        self.assertFalse(account._refresh_persist_pending)
        self.assertEqual(account.refresh_token, "refresh-new")

    def test_save_failure_keeps_new_token_and_retries_next_refresh(self):
        tmp = tempfile.mkdtemp(prefix="wb-refresh-persist-")
        account = make_account(path=os.path.join(tmp, "uid-refresh.json"))
        events = []
        save_ok = {"value": False}

        def fake_save(directory):
            events.append("save")
            if not save_ok["value"]:
                raise OSError("read-only")
            account._refresh_persist_pending = False
            return account.path

        account.save = fake_save
        payloads = [ok_payload("n1", "r1"), ok_payload("n2", "r2")]

        def effect(n, kw):
            events.append("http")
            return payloads[n - 1]

        self.stub_http(effect)
        old_access = account.access_token
        self.assertTrue(account.refresh(), "落盘失败不报刷新失败")
        self.assertNotEqual(account.access_token, old_access)
        self.assertEqual(account.refresh_token, "r1", "内存保留新 token")
        self.assertTrue(account._refresh_persist_pending)
        self.assertTrue(account.public()["refreshPersistPending"])
        self.assertIn("落盘失败", account.last_error)
        # 下一次 refresh 先重试落盘（save 在 http 之前），再走刷新。
        del events[:]
        save_ok["value"] = True
        self.assertTrue(account.refresh())
        self.assertEqual(events[0], "save")
        self.assertFalse(account._refresh_persist_pending)
        self.assertEqual(account.refresh_token, "r2")

    def test_real_save_clears_persist_pending(self):
        tmp = tempfile.mkdtemp(prefix="wb-refresh-persist-")
        account = make_account(path=os.path.join(tmp, "uid-refresh.json"))
        account._refresh_persist_pending = True
        account.save(tmp)
        self.assertFalse(account._refresh_persist_pending)
        with open(account.path, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved["refreshToken"], "refresh-old")


if __name__ == "__main__":
    unittest.main()
