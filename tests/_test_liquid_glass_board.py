"""Liquid Glass theme + usage-board module wiring.

Pins: glass is a selectable preset and the default style, dark is the
default appearance, the glass layer carries backdrop-filter with an
@supports fallback and reduced-motion handling, and the board-extra
module reads only existing /usage/perf + /usage/timeseries endpoints.
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8").read()
README = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()


class LiquidGlassTests(unittest.TestCase):
    def test_glass_preset_and_defaults(self):
        self.assertIn("glass: {label:'Liquid Glass'", HTML)
        self.assertIn("data-theme-style-option=\"glass\"", HTML)
        self.assertIn("return 'glass'", HTML)
        self.assertIn("localStorage.getItem(THEME_KEY) || 'dark'", HTML)

    def test_glass_material_with_fallback(self):
        self.assertIn('id="wb-liquid-glass"', HTML)
        # v3 性能预算：卡片去模糊，只剩 Dock/顶栏/弹窗小表面保留。
        self.assertIn('id="wb-glass-v3"', HTML)
        self.assertIn("backdrop-filter:none!important", HTML)
        self.assertIn("backdrop-filter:blur(16px) saturate(160%)", HTML)
        self.assertIn("@supports not ((backdrop-filter:blur(1px))", HTML)
        self.assertIn("prefers-reduced-motion:reduce", HTML)
        self.assertIn("--glass-spec", HTML)

    def test_board_module_uses_existing_endpoints(self):
        for marker in ('id="boardExtra"', 'id="boardTtftP50"',
                       'id="boardCache24"', 'id="boardHeat"',
                       "loadBoardExtras()",
                       "/usage/perf?realm=all",
                       "/usage/timeseries?realm=all&range=week"):
            self.assertIn(marker, HTML)
        # No magpie Node service / bridge / ECharts bundle smuggled in.
        self.assertNotIn("echarts", HTML.lower())
        self.assertNotIn("/api/overview", HTML)

    def test_v2_structure(self):
        # Structural redesign, not a recolor: floating dock, hero, bento,
        # aurora background, separated glass row-card tables.
        for marker in ("wb-aurora", ".wb-hero", "#boardModules",
                       "border-spacing:0 7px", "seg-thumb",
                       'id="modDistModel"', 'id="modDistAccount"',
                       'id="modDaily"', 'id="modQuota"',
                       'id="boardEditBtn"', "wb-board-layout-v2",
                       "/usage/remaining", "/accounts/credits/grants"):
            self.assertIn(marker, HTML)

    def test_credit_in_readme(self):
        self.assertIn("magpie-community/plugins", README)
        self.assertIn("MIT", README)
        self.assertIn("Sliverkiss/workbuddy2api", README)


if __name__ == "__main__":
    unittest.main()
