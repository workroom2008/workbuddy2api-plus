"""API key minting format: sk-wb-plus-<32 hex>, old formats still accepted.

Run with: python _test_api_key_format.py
"""
import json
import os
import re
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, ROOT)
import wb_settings  # noqa: E402

NEW_RE = re.compile(r"^sk-wb-plus-[0-9a-f]{32}$")


class GenerateApiKeyTests(unittest.TestCase):
    def test_format_and_length(self):
        for _ in range(50):
            key = wb_settings.generate_api_key()
            self.assertRegex(key, NEW_RE)
            self.assertEqual(len(key), 43)

    def test_keys_are_unique(self):
        keys = {wb_settings.generate_api_key() for _ in range(200)}
        self.assertEqual(len(keys), 200)

    def test_ensure_launcher_key_mints_new_format(self):
        with tempfile.TemporaryDirectory() as d:
            key, created = wb_settings.ensure_launcher_key(d)
            self.assertTrue(created)
            self.assertRegex(key, NEW_RE)
            again, created2 = wb_settings.ensure_launcher_key(d)
            self.assertFalse(created2)
            self.assertEqual(again, key)

    def test_existing_old_launcher_key_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            old = "wb-legacyLauncherKeyValue_1234567890"
            with open(os.path.join(d, "settings.json"), "w", encoding="utf-8") as fh:
                json.dump({"launcher_key": old}, fh)
            key, created = wb_settings.ensure_launcher_key(d)
            self.assertFalse(created)
            self.assertEqual(key, old)


class OldFormatsStillAcceptedTests(unittest.TestCase):
    def _match(self, stored, supplied):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "settings.json"), "w", encoding="utf-8") as fh:
                json.dump({"api_keys": [{"id": "k1", "name": "t", "key": stored,
                                         "enabled": True, "realm": ""}]}, fh)
            return wb_settings.match_api_key(d, supplied)

    def test_bare_36_hex_key_still_matches(self):
        old = "0123456789abcdef0123456789abcdef0123"  # 36 hex, panel's old mint
        self.assertIsNotNone(self._match(old, old))

    def test_wb_prefixed_key_still_matches(self):
        old = "wb-someLegacyRandomValue_1234567890ab"
        self.assertIsNotNone(self._match(old, old))

    def test_new_format_key_matches_and_wrong_key_rejected(self):
        new = wb_settings.generate_api_key()
        self.assertIsNotNone(self._match(new, new))
        self.assertIsNone(self._match(new, new + "x"))
        self.assertIsNone(self._match(new, ""))


class DashboardGeneratorTests(unittest.TestCase):
    def test_random_key_value_mints_new_format(self):
        with open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8") as fh:
            html = fh.read()
        start = html.index("function randomKeyValue(){")
        body = html[start:html.index("\n}", start)]
        # 16 random bytes -> 32 hex chars, with the project prefix on both
        # the crypto path and the fallback path.
        self.assertIn("new Uint8Array(16)", body)
        self.assertIn("'sk-wb-plus-' + raw", body)
        self.assertIn("'sk-wb-plus-' + fallback.slice(0, 32)", body)
        self.assertNotIn("Uint8Array(18)", body)

    def test_new_key_row_and_regenerate_use_the_generator(self):
        with open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8") as fh:
            html = fh.read()
        # Prefilled value when opening the new-key editor, and the
        # "随机生成" button refresh, both go through randomKeyValue().
        self.assertIn("key: randomKeyValue()", html)
        self.assertIn("el.value = randomKeyValue()", html)


if __name__ == "__main__":
    unittest.main()
