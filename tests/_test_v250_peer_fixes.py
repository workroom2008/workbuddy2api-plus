"""v2.5.0 同类已验证四项：设备令牌 / 14024 / 12153 熔断 / 弱 key 闸。

    python tests/_test_v250_peer_fixes.py
"""
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _isolated_dirs import isolated_data_dirs    # noqa: E402

_TMP = isolated_data_dirs("wb-v250-")

import wb_accounts as A        # noqa: E402
import wb_plus                 # noqa: E402
import wb_proxy as P           # noqa: E402
import wb_settings             # noqa: E402


def clear_token_cache():
    with A._DEVICE_TOKEN_LOCK:
        A._DEVICE_TOKEN_CACHE.clear()


class DeviceTokenTests(unittest.TestCase):
    def setUp(self):
        clear_token_cache()

    def test_real_size_token_accepted_and_oversize_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tok")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x" * 38000)          # 真机 22-38KB 量级
            wb_settings.set_upstream_config(d, {"device_token_file": path})
            self.assertEqual(len(A.resolve_device_token(d)), 38000)
            clear_token_cache()
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x" * (128 * 1024 + 1))
            self.assertEqual(A.resolve_device_token(d), "")

    def test_cache_ttl_is_five_seconds(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tok")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("tok-a")
            wb_settings.set_upstream_config(d, {"device_token_file": path})
            with mock.patch.object(A.time, "time", return_value=1000.0):
                self.assertEqual(A.resolve_device_token(d), "tok-a")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("tok-b")
            with mock.patch.object(A.time, "time", return_value=1004.0):
                self.assertEqual(A.resolve_device_token(d), "tok-a")
            with mock.patch.object(A.time, "time", return_value=1006.0):
                self.assertEqual(A.resolve_device_token(d), "tok-b")

    def test_per_account_dir_strict_no_global_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "tokens")
            os.makedirs(tdir)
            with open(os.path.join(tdir, "uid-1.txt"), "w", encoding="utf-8") as fh:
                fh.write("tok-uid-1")
            wb_settings.set_upstream_config(d, {
                "device_token_dir": tdir,
                "device_token": "global-literal",
                "device_token_file": os.path.join(d, "global-file"),
            })
            self.assertEqual(A.resolve_device_token(d, uid="uid-1"), "tok-uid-1")
            # 缺号严格不回退全局，防串号
            self.assertEqual(A.resolve_device_token(d, uid="uid-2"), "")
            self.assertEqual(A.resolve_device_token(d), "")
            # uid 路径穿越拒绝
            self.assertEqual(A.resolve_device_token(d, uid="../uid-1"), "")

    def test_max_age_hard_expires_without_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "tokens")
            os.makedirs(tdir)
            path = os.path.join(tdir, "uid-1.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("tok-old")
            old = time.time() - 3600
            os.utime(path, (old, old))
            wb_settings.set_upstream_config(d, {
                "device_token_dir": tdir,
                "device_token": "global-literal",
                "device_token_max_age_s": 600,
            })
            self.assertEqual(A.resolve_device_token(d, uid="uid-1"), "")
            # 0 = 不限，旧文件照常可用
            wb_settings.set_upstream_config(d, {"device_token_max_age_s": 0})
            clear_token_cache()
            self.assertEqual(A.resolve_device_token(d, uid="uid-1"), "tok-old")

    def test_single_file_max_age_expires(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tok")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("tok-old")
            old = time.time() - 3600
            os.utime(path, (old, old))
            wb_settings.set_upstream_config(d, {
                "device_token_file": path, "device_token_max_age_s": 60})
            self.assertEqual(A.resolve_device_token(d), "")

    def test_settings_validation_and_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = wb_settings.upstream_config(d)
            self.assertEqual(cfg["device_token_dir"], "")
            self.assertEqual(cfg["device_token_max_age_s"], 0)
        for bad in ({"device_token_dir": 7},
                    {"device_token_max_age_s": -1},
                    {"device_token_max_age_s": "60"},
                    {"device_token_max_age_s": True}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                wb_settings.validate_upstream_patch(bad)

    def test_panel_view_never_echoes_literal(self):
        with tempfile.TemporaryDirectory() as d:
            wb_settings.set_upstream_config(d, {"device_token": "secret-token-xyz"})
            with mock.patch.object(P, "ACCOUNTS_DIR", d):
                view = P.upstream_view()
            self.assertEqual(view["device_token"], "")
            self.assertTrue(view["device_token_set"])
            self.assertNotIn("secret-token-xyz", json.dumps(view))


class Error14024Tests(unittest.TestCase):
    def test_policy_and_classification_sets(self):
        pol = wb_plus.error_policy(14024)
        self.assertEqual(pol["scope"], "model")
        self.assertEqual(pol["penalty"], "model")
        self.assertEqual(pol["action"], "rotate")
        self.assertEqual(pol["cooldown_s"],
                         wb_plus.error_policy(14003)["cooldown_s"])
        self.assertIn(14024, P.MODEL_SCOPED_ERROR_CODES)
        self.assertIn(14024, P.SOFT_LIMIT_CODES)
        self.assertTrue(P.rate_limit_is_soft_shape(
            '{"code":14024,"msg":"UsageLimitExceededModelPool"}'))
        self.assertFalse(P.rate_limit_is_cap(
            '{"code":14024,"msg":"UsageLimitExceededModelPool"}'))


class SessionDeadCircuitUnitTests(unittest.TestCase):
    def test_single_account_never_trips(self):
        c = wb_plus.SessionDeadCircuit()
        self.assertEqual(c.note_dead("cn", "u1", now=1000.0), 0.0)
        self.assertEqual(c.note_dead("cn", "u1", now=1010.0), 0.0)
        self.assertEqual(c.remaining("cn", now=1010.0), 0.0)

    def test_two_accounts_trip_no_extend_success_clears(self):
        c = wb_plus.SessionDeadCircuit()
        c.note_dead("cn", "u1", now=1000.0)
        until = c.note_dead("cn", "u2", now=1030.0)
        self.assertEqual(until, 1150.0)
        # 已熔断期间新 12153 不续期
        self.assertEqual(c.note_dead("cn", "u3", now=1100.0), 1150.0)
        self.assertEqual(c.remaining("cn", now=1100.0), 50.0)
        # 其它 realm 不受影响
        self.assertEqual(c.remaining("intl", now=1100.0), 0.0)
        # 任意账号成功解除
        self.assertTrue(c.note_success("cn", "u9", now=1110.0))
        self.assertEqual(c.remaining("cn", now=1110.0), 0.0)

    def test_window_expiry(self):
        c = wb_plus.SessionDeadCircuit()
        c.note_dead("cn", "u1", now=1000.0)
        self.assertEqual(c.note_dead("cn", "u2", now=1061.0), 0.0)


class _FakePool(object):
    def __init__(self, *accounts):
        self.accounts = list(accounts)
        self.affinity = types.SimpleNamespace(
            unbind=lambda key: None, demote=lambda key, uid=None: None)

    def count_ready(self, realm, model=None, allowed=None):
        return len([a for a in self.accounts
                    if a.realm == realm and a.enabled])

    def pick_for_session(self, realm, session_key=None, exclude=(),
                         model=None, page=None, allowed=None):
        for acc in self.accounts:
            if (acc.realm == realm and acc.enabled
                    and acc.uid not in set(exclude or ())):
                return acc
        return None

    def apply_remaining_weights(self, weights=None):
        return None

    def get(self, uid):
        for acc in self.accounts:
            if acc.uid == uid:
                return acc
        return None


def _account(uid, realm="cn"):
    return A.Account({"uid": uid, "accessToken": "x.y.z",
                      "nickname": uid[:8], "enabled": True, "realm": realm})


class _OkResponse(object):
    def __init__(self):
        self.fp = None
        self.headers = {}

    def read(self, *args):
        return b"{}"

    def close(self):
        pass


class DispatchIntegrationTests(unittest.TestCase):
    def setUp(self):
        wb_plus.SESSION_DEAD_CIRCUIT.clear()
        self.a1 = _account("aaaa1111-0000-0000-0000-000000000001")
        self.a2 = _account("bbbb2222-0000-0000-0000-000000000002")
        self.pool = _FakePool(self.a1, self.a2)
        self._pool = P.POOL
        self._urlopen = A.urlopen
        P.POOL = self.pool
        self.calls = []

    def tearDown(self):
        P.POOL = self._pool
        A.urlopen = self._urlopen
        wb_plus.SESSION_DEAD_CIRCUIT.clear()

    def _open(self):
        return P.open_upstream(
            {"model": "deepseek-v4.1-flash",
             "messages": [{"role": "user", "content": "hi"}]},
            target_realm="cn")

    def test_12153_two_accounts_open_circuit_then_zero_upstream_503(self):
        def dead(req, timeout=30, proxy=""):
            self.calls.append(req)
            body = io.BytesIO(b'{"code":12153,"msg":"session revoked"}')
            raise urllib.error.HTTPError("https://up", 401, "unauthorized",
                                         {}, body)
        A.urlopen = dead
        # 单号 401 既有处置：刷新失败后换号；两号都 12153 后熔断
        for acc in (self.a1, self.a2):
            acc.refresh = lambda: False
        with self.assertRaises(urllib.error.HTTPError):
            self._open()
        self.assertGreater(wb_plus.SESSION_DEAD_CIRCUIT.remaining("cn"), 0)
        calls_before = len(self.calls)
        with self.assertRaises(P.SessionDeadCircuitOpen) as ctx:
            self._open()
        self.assertEqual(len(self.calls), calls_before, "熔断期间零上游")
        self.assertEqual(ctx.exception.code, "session_dead_circuit_open")
        self.assertGreaterEqual(ctx.exception.wait, 1)
        self.assertLessEqual(ctx.exception.wait, 121)

    def test_success_clears_circuit(self):
        wb_plus.SESSION_DEAD_CIRCUIT.note_dead("cn", "u1")
        wb_plus.SESSION_DEAD_CIRCUIT.note_dead("cn", "u2")
        # 手动把熔断拨到已过期，让一次成功请求进来解除事件窗
        with wb_plus.SESSION_DEAD_CIRCUIT._lock:
            wb_plus.SESSION_DEAD_CIRCUIT._until["cn"] = time.time() - 1
        A.urlopen = lambda req, timeout=30, proxy="": _OkResponse()
        resp, account, _effort = self._open()
        self.assertEqual(wb_plus.SESSION_DEAD_CIRCUIT.remaining("cn"), 0.0)
        with wb_plus.SESSION_DEAD_CIRCUIT._lock:
            self.assertEqual(wb_plus.SESSION_DEAD_CIRCUIT._hits, {})

    def test_14024_parks_only_account_model_and_rotates(self):
        state = {"n": 0}

        def flaky(req, timeout=30, proxy=""):
            state["n"] += 1
            if state["n"] == 1:
                body = io.BytesIO(
                    b'{"code":14024,"msg":"UsageLimitExceededModelPool"}')
                raise urllib.error.HTTPError("https://up", 400, "bad",
                                             {}, body)
            return _OkResponse()
        A.urlopen = flaky
        resp, account, _effort = self._open()
        self.assertEqual(account.uid, self.a2.uid)
        self.assertTrue(self.a1.blocked_by_model_cooldown(
            "deepseek-v4.1-flash"))
        self.assertFalse(self.a1.blocked_by_model_cooldown("other-model"))
        self.assertEqual(self.a1.fails, 0, "14024 不罚整个账号")


class WeakKeyTests(unittest.TestCase):
    def test_risk_only_when_all_three_conditions(self):
        risk, _ = wb_plus.weak_key_risk("0.0.0.0", [], "")
        self.assertTrue(risk)
        risk, _ = wb_plus.weak_key_risk("0.0.0.0", [], "changeme")
        self.assertTrue(risk)
        risk, _ = wb_plus.weak_key_risk("192.168.1.10", [], None)
        self.assertTrue(risk)
        # 已有面板 Key / 真 Key / 回环 / 显式关鉴权：绝不误报
        self.assertFalse(wb_plus.weak_key_risk(
            "0.0.0.0", [{"key": "sk-real"}], "")[0])
        self.assertFalse(wb_plus.weak_key_risk(
            "0.0.0.0", [], "sk-wb-plus-0123456789abcdef")[0])
        self.assertFalse(wb_plus.weak_key_risk("127.0.0.1", [], "")[0])
        self.assertFalse(wb_plus.weak_key_risk("::1", [], "changeme")[0])
        self.assertFalse(wb_plus.weak_key_risk(
            "0.0.0.0", [], "", auth_disabled=True)[0])

    def test_loopback_detection(self):
        self.assertTrue(wb_plus.host_is_loopback("127.0.0.5"))
        self.assertTrue(wb_plus.host_is_loopback("localhost"))
        self.assertFalse(wb_plus.host_is_loopback("0.0.0.0"))
        self.assertFalse(wb_plus.host_is_loopback(""))
        self.assertFalse(wb_plus.host_is_loopback("example.com"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
