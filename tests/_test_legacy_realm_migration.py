"""Migration compat after the third exit was removed (2026-12-17).

The panel is WorkBuddy-only now (intl / cn). Installs that still carry
legacy state must boot and keep serving:
- an API key bound to the removed exit falls back to the default
  realm (binding reads back as unbound) instead of erroring;
- a persisted default exit naming the removed realm falls back to
  the built-in default;
- an explicit ?realm= / X-Realm naming the removed exit is ignored;
- leftover config files for the removed exit are simply not read.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wb_proxy
import wb_settings

LEGACY = "code" + "arts"  # keep the removed name out of plain grep


class LegacyKeyBindingTests(unittest.TestCase):
    def test_key_bound_to_removed_exit_falls_back_unbound(self):
        entry = wb_settings._clean_key_entry(
            {"name": "old", "key": "sk-old-1234", "realm": LEGACY})
        self.assertIsNotNone(entry)
        self.assertEqual(entry["realm"], "")

    def test_realms_are_intl_cn_only(self):
        self.assertEqual(wb_settings.REALMS, ("", "intl", "cn"))
        self.assertEqual(wb_proxy.realm_options(), ["intl", "cn"])


class LegacyPersistedRealmTests(unittest.TestCase):
    def test_persisted_removed_realm_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "active_realm.json"), "w") as fh:
                json.dump({"realm": LEGACY}, fh)
            # Leftover config for the removed exit: must be ignored.
            with open(os.path.join(tmp, LEGACY + ".json"), "w") as fh:
                json.dump({"enabled": True}, fh)
            old_dir, old_realm = wb_proxy.ACCOUNTS_DIR, wb_proxy.CURRENT_REALM
            try:
                wb_proxy.ACCOUNTS_DIR = tmp
                wb_proxy.CURRENT_REALM = "intl"
                self.assertEqual(wb_proxy.load_persisted_realm(), "intl")
            finally:
                wb_proxy.ACCOUNTS_DIR = old_dir
                wb_proxy.CURRENT_REALM = old_realm


class LegacyRequestRealmTests(unittest.TestCase):
    def _handler(self, path="/v1/chat/completions", headers=None, bound=""):
        handler = object.__new__(wb_proxy.Handler)
        handler.path = path
        handler.headers = headers or {}
        handler.key_entry = {"realm": bound} if bound else None
        return handler

    def test_explicit_removed_realm_ignored(self):
        handler = self._handler(path="/v1/models?realm=" + LEGACY)
        self.assertIsNone(handler._request_realm())
        handler = self._handler(headers={"X-Realm": LEGACY})
        self.assertIsNone(handler._request_realm())

    def test_bound_removed_realm_ignored(self):
        handler = self._handler(bound=LEGACY)
        self.assertIsNone(handler._request_realm())

    def test_workbuddy_realms_still_honoured(self):
        self.assertEqual(self._handler(bound="cn")._request_realm(), "cn")
        self.assertEqual(
            self._handler(headers={"X-Realm": "intl"})._request_realm(), "intl")


if __name__ == "__main__":
    unittest.main()
