"""Panel v3 fixes (2026-12-17 real-device feedback).

Pins the three reported problems so they cannot regress silently:
1. usage layout tidy — default module order pairs half-width cards,
   orphan half cards render full width, rows stretch to equal height,
   old v1 layout archives are invalidated by the v2 storage key;
2. login gate opaque — gate background is an opaque aurora gradient
   (both themes), the whole shell is visibility:hidden while locked,
   rendered data is cleared on session loss / logout, and board data
   loaders refuse to fetch while locked;
3. smoothness budget — backdrop-filter survives only on the floating
   dock / topbar / modal mask / mobile bottom bar, cards use a static
   high-opacity gradient, aurora pauses while scrolling or hidden,
   chart resize is debounced.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8").read()

V3_START = HTML.index('id="wb-glass-v3"')
V3 = HTML[V3_START:HTML.index("</style>", V3_START)]


class LayoutTests(unittest.TestCase):
    def test_layout_key_v2_invalidates_v1(self):
        self.assertIn("var BOARD_KEY = 'wb-board-layout-v2';", HTML)
        self.assertIn("localStorage.removeItem(BOARD_KEY_V1)", HTML)

    def test_default_order_has_no_orphan_half(self):
        defs = re.findall(r"\{id:'(\w+)', name:'[^']+', half:(true|false)\}", HTML)
        self.assertEqual(
            [d[0] for d in defs],
            ["modSeries", "modDistModel", "modDistAccount", "modDaily",
             "modRecentPanel", "boardExtra", "modQuota", "modHeatPanel",
             "modDimPanel"])
        halves = [h == "true" for _, h in defs]
        i = 0
        while i < len(halves):
            if halves[i]:
                self.assertTrue(i + 1 < len(halves) and halves[i + 1],
                                "default layout must not contain an orphan half card")
                i += 2
            else:
                i += 1

    def test_orphan_half_promoted_at_render(self):
        self.assertIn("renderHalf", HTML)
        self.assertIn("el.classList.toggle('wb-half', !!renderHalf[id])", HTML)

    def test_series_and_recent_are_separate_modules(self):
        # Cards must move into the wrap before the empty .maingrid shell
        # is removed, or they detach from the document entirely.
        move = HTML.index("wrap.appendChild(series)")
        remove = HTML.index("mainGrid.parentNode.removeChild(mainGrid)")
        self.assertLess(move, remove)
        self.assertNotIn("mainGrid.id = 'modSeries'", HTML)

    def test_equal_height_rows_and_uniform_rows(self):
        self.assertIn("#boardModules{align-items:stretch", V3)
        self.assertIn(".dist-row{min-height:40px}", V3)
        self.assertIn("repeat(auto-fit,minmax(215px,1fr))", V3)


class GateTests(unittest.TestCase):
    def test_gate_background_opaque_both_themes(self):
        self.assertIn('html[data-ui="next"] #panelGate, #panelGate{', V3)
        self.assertIn("background-color:#dbe7f6!important", V3)
        self.assertIn("background-color:#06101f!important", V3)
        self.assertNotIn("#panelGate{background:transparent", V3)
        # v3 block must come after the liquid-glass transparent rule.
        self.assertGreater(V3_START, HTML.index("#panelGate{background:transparent"))

    def test_shell_hidden_while_locked(self):
        self.assertIn("html.wb-locked #nextShell", V3)
        self.assertIn("visibility:hidden!important", V3)
        self.assertIn("document.documentElement.classList.add('wb-locked');", HTML)
        self.assertIn("document.documentElement.classList.remove('wb-locked');", HTML)

    def test_data_cleared_on_session_loss_and_logout(self):
        self.assertIn("function clearPanelData()", HTML)
        lost = HTML[HTML.index("function panelSessionLost()"):]
        self.assertLess(lost.index("clearPanelData();"),
                        lost.index("panelNeedsLogin();", lost.index("clearPanelData();")))
        logout = HTML[HTML.index("async function panelLogout()"):]
        self.assertIn("clearPanelData();", logout[:600])

    def test_board_loaders_refuse_while_locked(self):
        for marker in ("window.loadBoardModules = async function(force){",
                       "async function loadBoardExtras(force){"):
            body = HTML[HTML.index(marker):HTML.index(marker) + 400]
            self.assertIn("classList.contains('wb-locked')", body, marker)
            self.assertLess(body.index("wb-locked"),
                            body.index("getJSON") if "getJSON" in body else len(body))


class PerfTests(unittest.TestCase):
    def test_blur_only_on_small_surfaces(self):
        allowed = ("#nextSidebar", "#nextTopbar", ".modal-mask", "#nextBottomNav")
        for selector, decls in re.findall(r"([^{}]+)\{([^{}]*)\}", V3):
            if "backdrop-filter:blur" in decls:
                self.assertTrue(
                    any(a in selector for a in allowed),
                    "backdrop blur leaked onto: " + selector.strip()[:120])

    def test_cards_static_gradient_no_blur(self):
        self.assertIn("backdrop-filter:none!important", V3)
        self.assertIn("--glass-grad:linear-gradient(150deg, rgba(255,255,255,.90)", V3)

    def test_aurora_pause_and_resize_debounce(self):
        self.assertIn("html.wb-scrolling", V3)
        self.assertIn("animation-play-state:paused", V3)
        self.assertIn("installAuroraPause", HTML)
        self.assertIn("_analyticsResizeTimer", HTML)
        self.assertIn("content-visibility:auto", V3)


if __name__ == "__main__":
    unittest.main()
