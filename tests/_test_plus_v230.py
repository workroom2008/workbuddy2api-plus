"""v2.3.0 第0-5批专项：错误码表/亲和/零输出/回执告警/搜索接入逻辑/
调度因子/运维安全/指纹对齐。"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _isolated_dirs import isolated_data_dirs  # noqa: E402
_TMP = isolated_data_dirs("wb-plus-v230-")

import wb_accounts as A  # noqa: E402
import wb_fingerprint  # noqa: E402
import wb_identity  # noqa: E402
import wb_plus  # noqa: E402
import wb_proxy as P  # noqa: E402
import wb_settings  # noqa: E402
import wb_tasks  # noqa: E402


def make_account(uid, realm="intl"):
    return A.Account({"uid": uid, "accessToken": "x.y.z", "nickname": uid[:8],
                      "enabled": True, "realm": realm})


class FingerprintTests(unittest.TestCase):
    def test_official_versions(self):
        self.assertEqual(wb_identity.desktop_version("cn"), "5.13.1")
        self.assertEqual(wb_identity.desktop_version("intl"), "5.12.5")
        self.assertIn("CLI/2.185.0", wb_identity.desktop_ua("cn"))
        self.assertIn("CLI/2.181.0", wb_identity.desktop_ua("intl"))
        fp = wb_fingerprint.get_desktop_fingerprint("u1", realm="cn")
        self.assertEqual(fp["ideVersion"], "5.13.1")
        self.assertTrue(fp["commit"].startswith("61cd03a9"))
        fp2 = wb_fingerprint.get_desktop_fingerprint("u1", realm="intl")
        self.assertEqual(fp2["ideVersion"], "5.12.5")


class ErrorPolicyTests(unittest.TestCase):
    def test_table(self):
        self.assertEqual(wb_plus.error_policy(11134)["penalty"], "none")
        self.assertEqual(wb_plus.error_policy(14003)["scope"], "model")
        self.assertEqual(wb_plus.error_policy(6021)["action"], "same")
        self.assertEqual(wb_plus.error_policy(6020)["action"], "same")
        self.assertEqual(wb_plus.error_policy(11158)["penalty"], "model")
        self.assertEqual(wb_plus.error_policy(11102)["action"], "stop")
        self.assertGreater(wb_plus.queue_wait_seconds(6020), 0)

    def _drive(self, accounts, failures):
        pool = A.AccountPool.__new__(A.AccountPool)
        # minimal pool stub via real pool in tmp dir
        import tempfile as tf
        pool = A.AccountPool(tf.mkdtemp(prefix="plus-pool-"))
        for acc in accounts:
            pool.accounts.append(acc)
        old_pool, old_urlopen = P.POOL, A.urlopen
        calls = {"n": 0}
        def fake(req, timeout=30, proxy=""):
            calls["n"] += 1
            item = failures[min(calls["n"] - 1, len(failures) - 1)]
            if isinstance(item, Exception):
                raise item
            return item
        A.urlopen = fake
        P.POOL = pool
        wb_plus.MODEL_UNAVAILABLE.clear()
        try:
            with mock.patch.object(P.time, "sleep", lambda *_: None):
                return P.open_upstream(
                    {"model": "deepseek-v4.1-flash",
                     "messages": [{"role": "user", "content": "hi"}]},
                    target_realm="intl"), calls
        finally:
            P.POOL, A.urlopen = old_pool, old_urlopen

    def _http(self, code, body_code):
        return urllib.error.HTTPError(
            "https://up", code, "err", {},
            io.BytesIO(json.dumps({"code": body_code, "msg": "x"}).encode()))

    def test_6020_waits_and_retries_same_account(self):
        acc = make_account("11111111-aaaa-bbbb-cccc-ddddeeee0001")
        ok = io.BytesIO(b"data: [DONE]\n\n")
        ok.headers = {}
        (resp, used, _), calls = self._drive([acc], [self._http(429, 6020), ok])
        self.assertEqual(calls["n"], 2)
        self.assertEqual(used.uid, acc.uid)
        self.assertEqual(acc.fails, 0)

    def test_11158_parks_model_only_and_rotates(self):
        a1 = make_account("22222222-aaaa-bbbb-cccc-ddddeeee0002")
        a2 = make_account("33333333-aaaa-bbbb-cccc-ddddeeee0003")
        ok = io.BytesIO(b"data: [DONE]\n\n"); ok.headers = {}
        # order of pick unknown: first fails 11158, second succeeds
        (resp, used, _), calls = self._drive([a1, a2], [self._http(400, 11158), ok])
        self.assertEqual(calls["n"], 2)
        failed = a1 if used.uid == a2.uid else a2
        self.assertTrue(failed.model_cooldowns)
        self.assertEqual(failed.fails, 0)
        self.assertTrue(failed.ready(model="another-model"))

    def test_11102_stops_without_penalty(self):
        acc = make_account("44444444-aaaa-bbbb-cccc-ddddeeee0004")
        with self.assertRaises(urllib.error.HTTPError):
            self._drive([acc], [self._http(400, 11102)])
        self.assertEqual(acc.fails, 0)

    def test_model_unavailable_promotion(self):
        reg = wb_plus.ModelUnavailableRegistry(threshold=2, hold_s=60)
        self.assertEqual(reg.note("intl", "m", "u1", 11134), 0)
        self.assertGreater(reg.note("intl", "m", "u2", 11134), 0)
        self.assertGreater(reg.remaining("intl", "m"), 0)


class AffinityZeroTests(unittest.TestCase):
    def test_conversation_id_priority_and_content_fallback(self):
        self.assertEqual(P.extract_session_key({}, {"conversation_id": "c1"}), "c1")
        self.assertEqual(P.extract_session_key({}, {"metadata": {"session_id": "s1"}}), "s1")
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "yo"}]
        self.assertEqual(wb_plus.content_affinity_key(msgs),
                         wb_plus.content_affinity_key(msgs[:2]))

    def test_zero_output(self):
        self.assertTrue(wb_plus.is_zero_output({"choices": [{"message": {"content": ""}}]}))
        self.assertFalse(wb_plus.is_zero_output({"choices": [{"message": {"content": "x"}}]}))
        self.assertFalse(wb_plus.is_zero_output(
            {"choices": [{"message": {"content": "", "tool_calls": [{"id": "1"}]}}]}))


class Batch2Tests(unittest.TestCase):
    def test_receipts_ledger_sweep_rerun(self):
        with tempfile.TemporaryDirectory() as d:
            wb_plus.record_receipt(d, "claim_sweep", uid="u1", credit=100,
                                   items=[{"task_code": "a", "ok": True},
                                          {"task_code": "b", "ok": False}])
            self.assertEqual(wb_plus.read_ledger(d)["total_credit"], 100)
            receipt = wb_plus.read_receipts(d)[0]
            self.assertEqual([i["task_code"] for i in wb_plus.failed_items(receipt)], ["b"])
        tasks = [{"task_code": "a", "status": "completed", "current": 1, "target": 1},
                 {"task_code": "b", "status": "claimed", "current": 1, "target": 1},
                 {"task_code": "c", "status": "in_progress", "current": 2, "target": 2}]
        result = wb_plus.sweep_claims(tasks, lambda c: {"ok": True, "credit": 50})
        self.assertEqual(result["total_credit"], 100)
        self.assertEqual(result["claimed"], 2)

    def test_alerts_evaluate_and_send_dedupe(self):
        alerts = wb_plus.evaluate_alerts({
            "checkin_failures": ["u1"], "expiring": [{"uid": "u2", "days": 2, "credit": 100}],
            "pool_usage_pct": 90, "degraded": ["u3"]})
        self.assertEqual({a["rule"] for a in alerts},
                         {"checkin_failed", "credit_expiring", "pool_pct_high", "account_degraded"})
        sent = []
        class Resp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def opener(req, timeout=10):
            sent.append(req.full_url)
            return Resp()
        wb_plus._ALERT_SENT.clear()
        r1 = wb_plus.send_alerts(alerts[:1], "https://hook.example/x", "tok", opener=opener)
        r2 = wb_plus.send_alerts(alerts[:1], "https://hook.example/x", "tok", opener=opener)
        self.assertEqual(len(r1["sent"]), 1)
        self.assertEqual(len(r2["skipped"]), 1)
        self.assertEqual(len(sent), 2)  # webhook + pushplus

    def test_new_task_code_registry(self):
        wb_tasks.DISCOVERED_TASK_CODES.clear()
        new = wb_tasks.register_discovered_task_codes(
            [{"task_code": "brand_new_task", "name": "新任务", "target": 1},
             {"task_code": "chat_5", "target": 5}])
        self.assertEqual(new, ["brand_new_task"])


class Batch345Tests(unittest.TestCase):
    def test_static_import_blacklist_paid(self):
        rows, errors = wb_plus.parse_static_key_import(
            "ck_abcdefgh1234,cn,备注1\npt_xyz12345678 intl\nbad line\nck_abcdefgh1234\n")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["realm"], "cn")
        self.assertEqual(len(errors), 1)
        self.assertTrue(wb_plus.model_blacklisted("gpt-6", ["gpt-*"]))
        self.assertTrue(wb_plus.paid_variant_label("m-sg", False, True)["paid"])

    def test_scheduling_factors(self):
        ewma = wb_plus.LatencyEWMA()
        ewma.note("a", 1000); ewma.note("b", 9000)
        self.assertGreater(ewma.score("a"), ewma.score("b"))
        now = time.time()
        self.assertLess(wb_plus.window_avoidance_factor(now + 30, now), 0.5)
        self.assertEqual(wb_plus.window_avoidance_factor(now + 9999, now), 1.0)
        self.assertLess(wb_plus.reserve_soft_factor(150, 100), 1.0)
        pacer = wb_plus.OutboundPacer(1.0)
        self.assertEqual(pacer.wait_seconds("u", now=100.0), 0)
        self.assertGreater(pacer.wait_seconds("u", now=100.2), 0)
        trend = wb_plus.balance_trend([(0, 1000), (86400 * 10, 500)])
        self.assertEqual(trend["direction"], "down")
        self.assertAlmostEqual(trend["days_to_empty"], 10.0, delta=0.2)
        page = wb_plus.paginate([{"group": "g1"}, {"group": "g2"}, {"group": "g1"}],
                                page=1, page_size=1, group="g1")
        self.assertEqual((page["total"], page["pages"]), (2, 2))

    def test_security_backup_ip_csrf_key(self):
        blob = wb_plus.make_encrypted_backup({"settings.json": b'{"a":1}'}, "secret1")
        self.assertEqual(wb_plus.read_encrypted_backup(blob, "secret1"),
                         {"settings.json": b'{"a":1}'})
        with self.assertRaises(ValueError):
            wb_plus.read_encrypted_backup(blob, "wrong-pass")
        with tempfile.TemporaryDirectory() as d:
            written = wb_plus.restore_backup({"settings.json": b"{}"}, d)
            self.assertEqual(written, ["settings.json"])
        self.assertTrue(wb_plus.ip_blacklisted("10.0.0.5", ["10.0.0.0/24"]))
        self.assertFalse(wb_plus.ip_blacklisted("10.0.1.5", ["10.0.0.0/24"]))
        self.assertTrue(wb_plus.csrf_origin_ok("http://127.0.0.1:8788", "127.0.0.1:8788"))
        self.assertFalse(wb_plus.csrf_origin_ok("http://evil.example", "127.0.0.1:8788"))
        self.assertTrue(wb_plus.key_expired({"expires_at": time.time() - 1}))
        self.assertEqual(wb_plus.key_quota_exceeded({"token_limit": 10}, used_tokens=10),
                         "token_limit")

    def test_plus_config_and_key_fields(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = wb_settings.set_plus_config(d, {"ip_blacklist": ["1.2.3.4"],
                                                  "outbound_pace_s": 0.5})
            self.assertEqual(cfg["ip_blacklist"], ["1.2.3.4"])
            keys = wb_settings.set_api_keys(d, [{
                "name": "k", "key": "sk-wb-plus-" + "a" * 32,
                "expires_at": time.time() + 3600, "token_limit": 1000}])
            self.assertEqual(keys[0]["token_limit"], 1000)
            self.assertGreater(keys[0]["expires_at"], time.time())


if __name__ == "__main__":
    unittest.main(verbosity=2)
