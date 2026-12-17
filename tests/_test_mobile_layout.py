"""Mobile layout static assertions for dashboard.html (v2.1.1).

The mobile layer lives in <style id="wb-mobile-v211"> at the end of <head>,
fully isolated inside @media (max-width:860px) so PC layout cannot regress.
These checks pin the contract: bottom-nav clearance, safe-area insets,
>=40px touch targets, single-column grids, near-fullscreen modals, and
no new backdrop-filter surfaces.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8").read()


def mobile_block():
    m = re.search(r'<style id="wb-mobile-v211">(.*?)</style>', HTML, re.S)
    assert m, "wb-mobile-v211 style block missing"
    return m.group(1)


class MobileLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = mobile_block()

    def test_block_is_last_style_in_head(self):
        head = HTML.split("</head>")[0]
        self.assertTrue(head.rstrip().endswith("</style>"))
        self.assertIn('id="wb-mobile-v211"', head[head.rfind("<style"):])

    def test_all_rules_inside_mobile_media_query(self):
        # Strip comments, then every rule must sit inside a max-width block:
        # nothing may leak to PC widths.
        css = re.sub(r"/\*.*?\*/", "", self.css, flags=re.S)
        depth = 0
        media_depths = []
        for tok in re.finditer(r"@media[^{]*\{|[{}]", css):
            t = tok.group(0)
            if t.startswith("@media"):
                self.assertIn("max-width", t)
                media_depths.append(depth)
                depth += 1
            elif t == "{":
                self.assertTrue(media_depths, "rule outside @media block")
                depth += 1
            else:
                depth -= 1
                if media_depths and depth == media_depths[-1]:
                    media_depths.pop()
        self.assertEqual(depth, 0)

    def test_bottom_nav_clearance_and_safe_area(self):
        self.assertIn("env(safe-area-inset-bottom", self.css)
        self.assertRegex(
            self.css,
            r"#nextContent > main[^}]*padding:[^}]*104px \+ env\(safe-area-inset-bottom")
        self.assertRegex(
            self.css,
            r"#nextBottomNav\{[^}]*bottom:calc\(12px \+ env\(safe-area-inset-bottom")

    def test_touch_targets_at_least_40px(self):
        self.assertIn("button,.btn,summary,select,.cs-trigger{min-height:40px!important}",
                      self.css)
        self.assertRegex(self.css, r"\.next-bottom-item\{[^}]*height:54px")
        self.assertRegex(self.css, r"\.page-nav-item[^{]*\{[^}]*min-height:40px")
        self.assertRegex(self.css, r"\.next-settings-group\{[^}]*min-height:42px")

    def test_body_font_floor_and_input_zoom_guard(self):
        self.assertRegex(self.css, r"\.hint[^{]*\{font-size:13px\}")
        self.assertIn("font-size:16px", self.css)  # iOS focus-zoom guard

    def test_single_column_grids_and_modal(self):
        self.assertIn(".realm-cards-grid{grid-template-columns:1fr!important;", self.css)
        self.assertIn("#boardModules{grid-template-columns:1fr}", self.css)
        self.assertRegex(self.css, r"\.modal\{width:100%;max-width:100%;"
                                   r"max-height:calc\(100dvh - 20px\)")

    def test_drawer_scroll_lock(self):
        self.assertIn("body.next-sidebar-open,body.next-more-open{", self.css)
        self.assertIn("overflow:hidden!important;overscroll-behavior:none", self.css)
        self.assertIn("overscroll-behavior:contain", self.css)
        self.assertIn("body.next-sidebar-open #nextBottomNav{display:none!important}",
                      self.css)

    def test_model_list_compact_rows(self):
        self.assertIn('grid-template-areas:"id id rate" "caps ctx out" '
                      '"effort effort sample"', self.css)
        self.assertIn('#modelsTable td[data-label="名称"]{display:none}', self.css)

    def test_drawer_width_capped_narrow(self):
        # v2.1.3: drawer is min(232px, 60vw) — icon+label only, never
        # ~80% of a phone screen. No wider drawer width may remain.
        widths = re.findall(r"#nextSidebar\{[^}]*?width:min\((\d+)px,(\d+)vw\)",
                            self.css, re.S)
        self.assertTrue(widths, "mobile drawer width rule missing")
        for px, vw in widths:
            self.assertLessEqual(int(px), 240)
            self.assertLessEqual(int(vw), 60)
        self.assertIn("width:min(232px,60vw)", self.css)
        self.assertNotIn("84vw", self.css)
        self.assertNotIn("86vw", self.css)

    def test_drawer_close_button_mobile_only(self):
        # Button exists in brand row, closes via nextOpenSidebar(false),
        # >=40px touch target, i18n aria-label + label (zh/Hant/en).
        m = re.search(r'<button[^>]*id="nextSidebarClose"[^>]*>', HTML)
        self.assertIsNotNone(m, "nextSidebarClose button missing")
        tag = m.group(0)
        self.assertIn('onclick="nextOpenSidebar(false)"', tag)
        self.assertIn('aria-label="收起导航"', tag)
        brand = HTML[HTML.index('class="next-brand"'):HTML.index('class="next-nav-label"')]
        self.assertIn('id="nextSidebarClose"', brand)
        self.assertIn("<span>收起</span>", brand)
        # PC: hidden by the base (non-mobile) rule.
        self.assertIn('html[data-ui="next"] .next-sidebar-close{display:none}',
                      HTML)
        # Mobile layer: shown with >=40px touch target.
        self.assertRegex(
            self.css,
            r"\.next-sidebar-close\{[^}]*display:inline-flex[^}]*"
            r"min-width:40px;min-height:40px")
        # i18n dictionaries carry both strings.
        self.assertIn("'收起导航': 'Collapse navigation'", HTML)
        self.assertIn("'收起': 'Collapse'", HTML)
        self.assertIn('"收起导航": "收起導航"', HTML)

    def test_brand_text_wraps_in_narrow_drawer(self):
        self.assertRegex(
            self.css,
            r"\.next-brand-text > span\{[^}]*white-space:normal")
        self.assertRegex(
            self.css,
            r"\.next-brand-text\{flex:1 1 auto;min-width:0\}")

    def test_brand_shows_version_only(self):
        # v2.1.3: sidebar brand is just vX.Y.Z — no 'gateway console',
        # no build SHA (SHA stays in settings runtime info + /health).
        brand = HTML[HTML.index('class="next-brand"'):HTML.index('class="next-nav-label"')]
        self.assertNotIn("gateway console", brand)
        self.assertIn('<span id="nextBrandVersion">-</span>', brand)
        # Neither brand setter may assign version_display (carries SHA).
        self.assertNotRegex(HTML, r"brandVer\.textContent = data\.version_display")
        self.assertNotRegex(HTML, r"brand\.textContent = data\.version_display")
        self.assertIn("brandVer.textContent = data.version ? ('v' + data.version)", HTML)
        self.assertIn("? ('v' + data.current_version)", HTML)
        # Settings runtime info still shows the full display version.
        self.assertIn("set('setVersion', data.version_display || data.version)", HTML)
        self.assertIn("set('setUpdateCurrent', data.version_display)", HTML)

    def test_no_new_backdrop_filter(self):
        self.assertNotIn("backdrop-filter", re.sub(r"/\*.*?\*/", "", self.css, flags=re.S))


if __name__ == "__main__":
    unittest.main(verbosity=2)
