"""v2.5.4 四小项：媒体幂等键 / X-Private-Data 覆盖 / 面板登录锁定 /
会话成本维度。

    python tests/_test_v254.py
"""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _isolated_dirs import isolated_data_dirs  # noqa: E402

_TMP = isolated_data_dirs("wb-v254-")

import wb_accounts  # noqa: E402
import wb_media_tasks  # noqa: E402
import wb_proxy as proxy  # noqa: E402
import wb_settings  # noqa: E402


class IdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = wb_media_tasks.IdempotencyStore(out_dir=self.dir)

    def test_claim_replay_conflict_inprogress(self):
        scope = self.store.scope_of("k1", "/v1/images/generations", "abc")
        fp = self.store.fingerprint_of({"prompt": "cat"})
        self.assertEqual(self.store.claim(scope, fp)[0], "claimed")
        self.assertEqual(self.store.claim(scope, fp)[0], "in_progress")
        self.store.complete(scope, 200, {"data": [{"url": "u"}]})
        state, rec = self.store.claim(scope, fp)
        self.assertEqual(state, "replay")
        self.assertEqual(rec["body"]["data"][0]["url"], "u")
        other = self.store.fingerprint_of({"prompt": "dog"})
        self.assertEqual(self.store.claim(scope, other)[0], "conflict")

    def test_release_allows_retry_and_persistence(self):
        scope = self.store.scope_of("k1", "/v1/videos", "v1")
        fp = self.store.fingerprint_of({"prompt": "x"})
        self.store.claim(scope, fp)
        self.store.release(scope)
        self.assertEqual(self.store.claim(scope, fp)[0], "claimed")
        self.store.complete(scope, 202, {"id": "task-1"})
        reopened = wb_media_tasks.IdempotencyStore(out_dir=self.dir)
        state, rec = reopened.claim(scope, fp)
        self.assertEqual(state, "replay")
        self.assertEqual(rec["body"]["id"], "task-1")

    def test_scope_separates_keys_and_paths(self):
        a = self.store.scope_of("k1", "/v1/videos", "same")
        b = self.store.scope_of("k2", "/v1/videos", "same")
        c = self.store.scope_of("k1", "/v1/images/generations", "same")
        self.assertEqual(len({a, b, c}), 3)


class PrivateDataTests(unittest.TestCase):
    def _account(self, tmp, private_data):
        acct = wb_accounts.Account.__new__(wb_accounts.Account)
        acct.uid = "u1"
        acct.realm = "cn"
        acct.enterprise_id = ""
        acct.domain = ""
        acct.access_token = "tok"
        acct.path = os.path.join(tmp, "u1.json")
        acct.product = "workbuddy"
        acct.proxy = ""
        acct.is_api_key = False
        if private_data != "auto":
            wb_settings.set_identity_private_data(tmp, private_data)
        return acct

    def test_explicit_true_covers_billing_and_web(self):
        tmp = tempfile.mkdtemp()
        acct = self._account(tmp, "true")
        self.assertEqual(acct.headers("billing").get("X-Private-Data"), "true")
        self.assertEqual(acct.web_headers().get("X-Private-Data"), "true")

    def test_auto_keeps_official_shape(self):
        tmp = tempfile.mkdtemp()
        acct = self._account(tmp, "auto")
        self.assertNotIn("X-Private-Data", acct.headers("billing"))
        self.assertNotIn("X-Private-Data", acct.web_headers())


class PanelLockoutTests(unittest.TestCase):
    def setUp(self):
        proxy._login_attempts.clear()
        proxy._login_lockouts.clear()
        self.addCleanup(proxy._login_attempts.clear)
        self.addCleanup(proxy._login_lockouts.clear)

    def test_settings_defaults_and_validation(self):
        tmp = tempfile.mkdtemp()
        cfg = wb_settings.safety_config(tmp)
        self.assertEqual(cfg["panel_login_lock_threshold"], 20)
        self.assertEqual(cfg["panel_login_lock_minutes"], 30)
        with self.assertRaises(ValueError):
            wb_settings.set_safety_config(
                tmp, {"panel_login_lock_threshold": 999})
        out = wb_settings.set_safety_config(
            tmp, {"panel_login_lock_threshold": 0})
        self.assertEqual(out["panel_login_lock_threshold"], 0)

    def test_unlock_clears(self):
        proxy._login_lockouts["1.2.3.4"] = time.time() + 600
        proxy._login_attempts["1.2.3.4"] = [time.time()]
        self.assertEqual(len(proxy.panel_login_lockouts()), 1)
        self.assertTrue(proxy.panel_login_unlock("1.2.3.4"))
        self.assertEqual(proxy.panel_login_lockouts(), [])


class SessionCostTests(unittest.TestCase):
    def test_session_hash_shapes(self):
        h, src = proxy.session_hash("conv-123")
        self.assertEqual(len(h), 16)
        self.assertEqual(src, "explicit")
        self.assertNotIn("conv-123", h)
        h2, src2 = proxy.session_hash("pfx-abcdef")
        self.assertEqual(src2, "prefix")
        self.assertEqual(proxy.session_hash(None), ("", ""))

    def test_by_session_aggregation(self):
        rows = [
            {"at": 1000, "model": "m1", "account": "a1", "key": "k1",
             "session": "s1", "session_src": "explicit",
             "prompt_tokens": 100, "completion_tokens": 50,
             "total_tokens": 150, "cached_tokens": 10, "credit": 2.0,
             "realm": "cn", "outcome": "completed"},
            {"at": 1100, "model": "m1", "account": "a2", "key": "k1",
             "session": "s1", "session_src": "explicit",
             "prompt_tokens": 100, "completion_tokens": 50,
             "total_tokens": 150, "cached_tokens": 10, "credit": 3.0,
             "realm": "cn", "outcome": "completed"},
            {"at": 1200, "model": "m2", "account": "a1", "key": "",
             "session": "", "session_src": "",
             "total_tokens": 10, "credit": 0.5,
             "realm": "cn", "outcome": "completed"},
            {"at": 1300, "model": "m2", "account": "a1",
             "total_tokens": 20, "credit": 0.5,
             "realm": "cn", "outcome": "completed"},
        ]
        tmp = tempfile.mkdtemp()
        log = os.path.join(tmp, "usage.jsonl")
        with open(log, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")
        with mock.patch.object(proxy, "USAGE_LOG", log):
            proxy._by_session_cache.clear()
            data = proxy.usage_by_session(realm="all")
        self.assertEqual(data["total_sessions"], 1)
        entry = data["sessions"][0]
        self.assertEqual(entry["window"]["requests"], 2)
        self.assertEqual(entry["window"]["credit"], 5.0)
        self.assertEqual(entry["accounts"], 2)
        self.assertEqual(data["unattributed"]["none"]["requests"], 1)
        self.assertEqual(data["unattributed"]["before"]["requests"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
