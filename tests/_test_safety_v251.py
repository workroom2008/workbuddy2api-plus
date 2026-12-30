"""v2.5.1 stop-loss batch: linux identity off=legacy, journal, gates."""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_accounts
import wb_identity
import wb_settings


def make_account(d, uid="u1", **kw):
    data = {"uid": uid, "realm": "cn", "accessToken": "a.b.c",
            "refreshToken": "r-old", "expiresAt": time.time() + 3600}
    data.update(kw)
    acc = wb_accounts.Account(data)
    acc.path = os.path.join(d, uid + ".json")
    acc.accounts_dir = d
    return acc


class SafetySettingsTests(unittest.TestCase):
    def test_defaults_conservative_linux_off(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = wb_settings.safety_config(d)
            self.assertFalse(cfg["cn_linux_identity"])
            self.assertTrue(cfg["expiry_two_layer"])
            self.assertEqual(cfg["sticky_session_cap"], 20)
            self.assertEqual(cfg["proxy_slot_account_cap"], 3)

    def test_roundtrip_validation(self):
        with tempfile.TemporaryDirectory() as d:
            out = wb_settings.set_safety_config(
                d, {"cn_linux_identity": True, "sticky_session_cap": 5})
            self.assertTrue(out["cn_linux_identity"])
            self.assertEqual(out["sticky_session_cap"], 5)
            with self.assertRaises(ValueError):
                wb_settings.set_safety_config(d, {"cn_linux_identity": "yes"})
            with self.assertRaises(ValueError):
                wb_settings.set_safety_config(d, {"sticky_session_cap": -1})


class LinuxIdentityTests(unittest.TestCase):
    def tearDown(self):
        wb_identity.configure_cn_linux_identity(False)

    def test_off_is_legacy(self):
        wb_identity.configure_cn_linux_identity(False)
        self.assertEqual(wb_identity.desktop_version("cn"), "5.13.1")
        self.assertIn("5.13.1", wb_identity.desktop_ua("cn"))
        self.assertEqual(wb_identity.desktop_triple("cn")[0], "5.13.1")

    def test_on_switches_cn_only(self):
        wb_identity.configure_cn_linux_identity(True)
        self.assertEqual(wb_identity.desktop_version("cn"), "5.11.8")
        self.assertIn("5.11.8", wb_identity.desktop_ua("cn"))
        self.assertEqual(wb_identity.desktop_version("intl"), "5.12.5")
        with tempfile.TemporaryDirectory() as d:
            acc = make_account(d)
            self.assertEqual(acc._device_token(), "")


class JournalTests(unittest.TestCase):
    def test_result_recovery_applies(self):
        with tempfile.TemporaryDirectory() as d:
            acc = make_account(d)
            acc.save(d)
            acc._journal_result("new.access.token", "r-new")
            acc2 = make_account(d)
            self.assertEqual(acc2.recover_refresh_journal(), "applied")
            self.assertEqual(acc2.access_token, "new.access.token")
            self.assertEqual(acc2.refresh_token, "r-new")
            self.assertFalse(os.path.exists(acc2._journal_path()))

    def test_intent_recovery_ambiguous_grace(self):
        with tempfile.TemporaryDirectory() as d:
            acc = make_account(d)
            acc.save(d)
            acc._journal_intent()
            acc2 = make_account(d)
            self.assertEqual(acc2.recover_refresh_journal(), "ambiguous")
            self.assertTrue(acc2._refresh_grace_active())

    def test_mismatch_not_applied(self):
        with tempfile.TemporaryDirectory() as d:
            acc = make_account(d, uid="u1")
            acc.save(d)
            with open(acc._journal_path(), "w") as fh:
                json.dump({"v": 1, "state": "result", "uid": "other",
                           "realm": "cn", "accessToken": "x.y.z"}, fh)
            self.assertEqual(acc.recover_refresh_journal(), "mismatch")
            self.assertEqual(acc.access_token, "a.b.c")
            self.assertTrue(os.path.exists(acc._journal_path()))


class GateTests(unittest.TestCase):
    def test_checkin_blocked_state_and_midnight(self):
        self.assertEqual(
            wb_accounts.checkin_state(0, "操作频繁，请稍后再试"), "blocked")
        with tempfile.TemporaryDirectory() as d:
            acc = make_account(d)
            acc.save(d)
            acc._note_checkin_blocked()
            self.assertGreater(acc.checkin_blocked_until, time.time())
            self.assertFalse(acc.can_checkin())
            res = acc.checkin()
            self.assertEqual(res["state"], "blocked")

    def test_import_default_tasks_off_explicit_respected(self):
        row = {"uid": "u9", "accessToken": "a.b.c", "realm": "cn"}
        self.assertFalse(wb_accounts.normalise_import_row(row)["tasksEnabled"])
        row2 = dict(row, tasksEnabled=True)
        self.assertTrue(wb_accounts.normalise_import_row(row2)["tasksEnabled"])

    def test_warmup_and_proxy_cap_and_sticky_count(self):
        with tempfile.TemporaryDirectory() as d:
            pool = wb_accounts.AccountPool(d)
            acc = make_account(d, uid="u1")
            pool.add(acc)
            self.assertTrue(acc.in_warmup())
            pool.set_proxy_slot("u1", "slot-a")
            for i in range(2, 5):
                pool.add(make_account(d, uid="u%d" % i))
            pool.set_proxy_slot("u2", "slot-a")
            pool.set_proxy_slot("u3", "slot-a")
            with self.assertRaises(ValueError):
                pool.set_proxy_slot("u4", "slot-a")
            pool.affinity.bind("s1", "u1")
            pool.affinity.bind("s2", "u1")
            self.assertEqual(pool.affinity.count_for("u1"), 2)

    def test_login_rate_limit(self):
        with tempfile.TemporaryDirectory() as d:
            wb_settings.set_safety_config(
                d, {"login_rate_limit_per_hour": 1})
            pool = wb_accounts.AccountPool(d)
            pool._login_start_hist = [time.time()]
            with self.assertRaises(wb_accounts.LoginRateLimitError):
                pool.start_login(realm="cn")


if __name__ == "__main__":
    unittest.main()
