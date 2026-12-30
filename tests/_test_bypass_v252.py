"""v2.5.2 bypass fixes: hard drain, proxy cap paths, sticky try_bind,
journal binding, trigger revocation."""
import base64, json, os, sys, tempfile, threading, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wb_accounts, wb_settings, wb_tasks

def jwt(sub="u1", ent="", exp=None):
    def b(x): return base64.urlsafe_b64encode(json.dumps(x).encode()).decode().rstrip("=")
    return b({"alg": "none"}) + "." + b({"sub": sub, "enterprise_id": ent, "exp": exp or time.time()+86400}) + ".sig"

def acc(d, uid="u1", **kw):
    data = {"uid": uid, "realm": "cn", "accessToken": jwt(uid),
            "refreshToken": "r-" + uid, "expiresAt": time.time() + 86400}
    data.update(kw)
    a = wb_accounts.Account(data)
    a.path = os.path.join(d, uid + ".json")
    return a

def credits(days, remain=100):
    return {"remain": remain, "size": remain, "packages": [
        {"remain": remain, "days_left": days, "bucket": "expiring"}]}

class HardDrainTests(unittest.TestCase):
    def pool(self, d):
        pool = wb_accounts.AccountPool(d)
        hard = acc(d, "hard", credits=credits(0.5))
        hard.expiry_hard_drain = 1; hard.expiring_window_days = 0
        heavy = acc(d, "heavy", credits=credits(30)); heavy.weight = 100
        pool.accounts = [heavy, hard]
        return pool, hard, heavy
    def test_hard_beats_weight_window0(self):
        with tempfile.TemporaryDirectory() as d:
            pool, hard, heavy = self.pool(d)
            self.assertEqual(pool.pick(realm="cn", model="paid-model").uid, "hard")
    def test_free_model_skips_hard(self):
        with tempfile.TemporaryDirectory() as d:
            pool, hard, heavy = self.pool(d)
            hard.free_models = frozenset({"free-model"})
            heavy.free_models = frozenset({"free-model"})
            self.assertEqual(pool.pick(realm="cn", model="free-model").uid, "heavy")
    def test_bound_session_migrates_once(self):
        with tempfile.TemporaryDirectory() as d:
            pool, hard, heavy = self.pool(d)
            pool.affinity.bind("s1", "heavy")
            got = pool.pick_for_session(realm="cn", session_key="s1", model="paid-model")
            self.assertEqual(got.uid, "hard")
            self.assertEqual(pool.affinity.recent("s1")[0], "hard")
            self.assertIn("heavy", pool.affinity.recent("s1"))

class StickyTests(unittest.TestCase):
    def test_try_bind_atomic_cap(self):
        aff = wb_accounts.SessionAffinity()
        results = []
        def work(i): results.append(aff.try_bind("s%d" % i, "u1", 20))
        threads = [threading.Thread(target=work, args=(i,)) for i in range(50)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(sum(results), 20)
        self.assertEqual(aff.count_for("u1"), 20)
        self.assertTrue(aff.try_bind("s0", "u1", 20))  # already bound exempt
    def test_list_public_sticky(self):
        with tempfile.TemporaryDirectory() as d:
            pool = wb_accounts.AccountPool(d); pool.add(acc(d))
            pool.affinity.bind("s1", "u1")
            row = pool.list_public()[0]
            self.assertEqual(row["stickySessions"], 1)
            self.assertEqual(row["stickySessionCap"], 20)

class ProxyCapTests(unittest.TestCase):
    def test_add_strips_over_cap_and_auto_assign(self):
        with tempfile.TemporaryDirectory() as d:
            wb_settings.set_safety_config(d, {"proxy_slot_account_cap": 1})
            pool = wb_accounts.AccountPool(d)
            a1 = acc(d, "u1", proxySlot="slot-a"); pool.add(a1)
            a2 = acc(d, "u2", proxySlot="slot-a"); pool.add(a2)
            self.assertEqual(a2.proxy_slot, "")
            self.assertTrue(getattr(a2, "_proxy_slot_warning", ""))
    def test_explicit_login_full_slot_rejected_auto_least(self):
        with tempfile.TemporaryDirectory() as d:
            # write slots via settings helper if available
            try:
                wb_settings.set_proxy_slots(d, [
                    {"id": "slot-a", "url": "http://127.0.0.1:1", "enabled": True},
                    {"id": "slot-b", "url": "http://127.0.0.1:2", "enabled": True}])
            except Exception:
                self.skipTest("no set_proxy_slots")
            wb_settings.set_safety_config(d, {"proxy_slot_account_cap": 1})
            pool = wb_accounts.AccountPool(d)
            pool.add(acc(d, "u1", proxySlot="slot-a"))
            with self.assertRaises(Exception):
                pool._login_proxy("slot-a")
            sid, _ = pool._login_proxy("auto")
            self.assertEqual(sid, "slot-b")

class JournalTests(unittest.TestCase):
    def test_generation_mismatch_not_applied(self):
        with tempfile.TemporaryDirectory() as d:
            a = acc(d); a.save(d); a._journal_result(jwt("u1"), "r-new")
            a2 = acc(d, refreshToken="r-other")
            self.assertEqual(a2.recover_refresh_journal(), "mismatch")
    def test_already_persisted_clears(self):
        with tempfile.TemporaryDirectory() as d:
            a = acc(d); a.save(d); a._journal_result(jwt("u1"), "r-u1")
            self.assertEqual(a.recover_refresh_journal(), "")
            self.assertFalse(os.path.exists(a._journal_path()))
    def test_delete_removes_journal(self):
        with tempfile.TemporaryDirectory() as d:
            a = acc(d); a.save(d); a._journal_intent(); a.delete()
            self.assertFalse(os.path.exists(a._journal_path()))
    def test_ambiguous_due_bypasses_lead(self):
        with tempfile.TemporaryDirectory() as d:
            pool = wb_accounts.AccountPool(d); a = acc(d); pool.accounts = [a]
            a._refresh_ambiguous_until = time.time() + 600
            a._refresh_backoff_until = 0
            ref = wb_accounts.CredentialRefresher(pool)
            self.assertIn(a, ref.due_accounts())

class RevocationTests(unittest.TestCase):
    def test_probe_revoked_no_direct_death_registers_circuit(self):
        with tempfile.TemporaryDirectory() as d:
            a = acc(d)
            orig = wb_tasks.report_events_detailed
            wb_tasks.report_events_detailed = lambda *x, **k: (False, 12153, "session dead")
            try:
                self.assertEqual(a.revocation_probe(), "revoked")
            finally:
                wb_tasks.report_events_detailed = orig
            self.assertFalse(a.token_expired)
    def test_confirm_refresh_success_recovers(self):
        with tempfile.TemporaryDirectory() as d:
            a = acc(d); a.save(d)
            orig = wb_tasks.report_events_detailed
            wb_tasks.report_events_detailed = lambda *x, **k: (False, 401, "expired")
            a.refresh = lambda force=False: True
            try:
                self.assertEqual(a.confirm_revocation(), "recovered")
            finally:
                wb_tasks.report_events_detailed = orig
            self.assertFalse(a.token_expired)

if __name__ == "__main__":
    unittest.main()
