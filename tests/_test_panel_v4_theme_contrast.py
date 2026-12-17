"""Panel v4 visual repair (2026-12-17 real-device screenshot).

Feedback: light theme had dark navy blocks nested inside it, badge
text was unreadable, and the aurora/glow/gradient look read as cheap
AI-generated tech-poster styling. Pins:
1. theme consistency — v4 tokens are opaque neutral surfaces, the
   analytics scoped vars match the root tokens, nested containers /
   table head / rows / modal / dropdown / inputs / badges all ride
   the same variables, and the old navy-glass literals are gone from
   the paths that produced the nested-dark look;
2. contrast — body / secondary / badge / table-head / placeholder
   text is >= WCAG AA 4.5:1 in both themes, computed here from the
   shipped v4 token values (not from a copied palette);
3. de-AI restraint — no aurora, no gradient text, no glow shadows,
   no blue-purple gradients in the v4 layer; liquid glass survives
   only on dock / topbar / bottom bar / modal mask (no new blur).
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8").read()

V4_START = HTML.index('id="wb-glass-v4"')
V4 = HTML[V4_START:HTML.index("</style>", V4_START)]


def tokens(selector):
    m = re.search(re.escape(selector) + r"\{(.*?)\n\}", V4, re.S)
    assert m, selector
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", m.group(1)))


LIGHT = tokens('html[data-ui="next"]')
DARK = tokens('html[data-ui="next"][data-theme="dark"]')
AN_LIGHT = tokens('html[data-ui="next"] #pageAnalytics')
AN_DARK = tokens('html[data-ui="next"][data-theme="dark"] #pageAnalytics')


def parse(value, backdrop=None):
    value = value.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", value)
    if m:
        h = m.group(1)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (1.0,)
    m = re.fullmatch(r"rgba\((\d+),(\d+),(\d+),([\d.]+)\)", value)
    assert m, value
    r, g, b, a = int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4))
    if backdrop is not None:
        br, bg, bb, _ = parse(backdrop)
        r = round(r * a + br * (1 - a))
        g = round(g * a + bg * (1 - a))
        b = round(b * a + bb * (1 - a))
        a = 1.0
    return (r, g, b, a)


def luminance(rgb):
    def chan(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb[:3]
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def ratio(fg, bg, backdrop=None):
    lf = luminance(parse(fg, backdrop))
    lb = luminance(parse(bg, backdrop))
    hi, lo = max(lf, lb), min(lf, lb)
    return (hi + 0.05) / (lo + 0.05)


class ContrastTests(unittest.TestCase):
    def check_theme(self, t, name):
        surfaces = ["--bg", "--panel", "--panel2"]
        # Body / secondary / placeholder / table-head (dim) text.
        for fg in ("--fg", "--dim", "--dim-light"):
            for bg in surfaces:
                self.assertGreaterEqual(
                    ratio(t[fg], t[bg]), 4.5, f"{name} {fg} on {bg}")
        # Badge / status small text on its soft tint over a card, and
        # directly on card / nested surface.
        for fg, soft in (("--accent", "--accent-soft"),
                         ("--accent2", "--accent2-soft"),
                         ("--warn", "--warn-soft"),
                         ("--think", "--think-soft"),
                         ("--bad", "--bad-soft")):
            self.assertGreaterEqual(
                ratio(t[fg], t[soft], backdrop=t["--panel"]), 4.5,
                f"{name} badge {fg} on {soft}")
            for bg in ("--panel", "--panel2"):
                self.assertGreaterEqual(
                    ratio(t[fg], t[bg]), 4.5, f"{name} {fg} on {bg}")
        # Filled primary button: white label on the fill colour.
        self.assertGreaterEqual(ratio("#ffffff", t["--accent-fill"]), 4.5, name)
        self.assertGreaterEqual(
            ratio("#ffffff", t["--accent-fill-hover"]), 4.5, name)
        # Selected nav / segmented label: accent on selected tint.
        self.assertGreaterEqual(
            ratio(t["--accent"], t["--accent-selected-bg"],
                  backdrop=t["--panel"]), 4.5, name)
        # Terminal text follows the theme and stays readable.
        self.assertGreaterEqual(
            ratio(t["--terminal-fg"], t["--terminal-bg"]), 4.5, name)
        self.assertGreaterEqual(
            ratio(t["--terminal-dim"], t["--terminal-bg"]), 4.5, name)

    def test_light_contrast_aa(self):
        self.check_theme(LIGHT, "light")

    def test_dark_contrast_aa(self):
        self.check_theme(DARK, "dark")


class ConsistencyTests(unittest.TestCase):
    def test_surfaces_opaque_neutral(self):
        for t in (LIGHT, DARK):
            for key in ("--bg", "--panel", "--panel2", "--panel3",
                        "--glass-grad", "--row-bg", "--field-bg"):
                self.assertEqual(parse(t[key])[3], 1.0, key)
        # No navy glass: light surfaces are near-neutral, dark ones too.
        for t in (LIGHT, DARK):
            for key in ("--bg", "--panel", "--panel2", "--panel3"):
                r, g, b, _ = parse(t[key])
                self.assertLessEqual(max(r, g, b) - min(r, g, b), 6,
                                     f"{key}={t[key]} is tinted")

    def test_analytics_tokens_match_root(self):
        for root, scoped in ((LIGHT, AN_LIGHT), (DARK, AN_DARK)):
            for key in ("--panel", "--panel2", "--panel3", "--line",
                        "--fg", "--dim", "--accent", "--chart-bar",
                        "--hm0", "--hm4"):
                self.assertEqual(scoped[key], root[key], key)

    def test_nested_surfaces_use_tokens(self):
        for marker in ("background:var(--panel)!important",
                       "background:var(--panel2)!important",
                       "background:transparent!important; color:var(--dim)!important",
                       "background:var(--field-bg)!important",
                       "color:var(--dim-light); opacity:1",
                       "background:var(--accent2-soft); color:var(--accent2)",
                       "background:var(--think-soft); color:var(--think)"):
            self.assertIn(marker, V4)
        # Base badge/realm rules ride semantic vars in every preset.
        self.assertIn(".badge.ok{color:var(--accent2)", HTML)
        self.assertIn(".badge.s{color:var(--accent)", HTML)
        self.assertIn(".realm-badge-intl{color:var(--accent)", HTML)
        self.assertIn(".realm-badge-cn{color:var(--bad)", HTML)
        self.assertNotIn("#5b3fa0", HTML)
        self.assertNotIn("background:rgba(124,58,237", HTML)
        self.assertNotIn("rgba(183,121,31,.35)", HTML)

    def test_gate_opaque_neutral(self):
        self.assertIn('background:#f5f5f7!important; background-color:#f5f5f7!important', V4)
        self.assertIn('background:#000000!important; background-color:#000000!important', V4)
        self.assertGreater(V4_START, HTML.index('id="wb-glass-v3"'))


class RestraintTests(unittest.TestCase):
    def test_no_aurora_gradient_text_or_glow(self):
        self.assertIn("body::before, html[data-ui=\"next\"] body::after", V4)
        self.assertIn("display:none!important; animation:none!important", V4)
        self.assertNotIn("radial-gradient", V4)
        self.assertNotIn("background-clip:text", V4)
        self.assertIn("-webkit-text-fill-color:currentColor", V4)
        # Only flat fills in v4: no decorative linear gradients at all.
        self.assertNotIn("linear-gradient", V4)
        for glow in ("#38bdf8", "#2dd4bf", "#a78bfa", "shadowBlur"):
            self.assertNotIn(glow, V4)
        # Canvas charts lost their teal glow / rainbow line too.
        self.assertNotIn("shadowBlur", HTML)
        self.assertNotIn("'#2dd4bf'", HTML)

    def test_no_new_blur_surfaces(self):
        # v4 adds no backdrop blur; it only removes it. The surviving
        # blur surfaces stay the v3 set (dock/topbar/mask/bottom bar).
        for selector, decls in re.findall(r"([^{}]+)\{([^{}]*)\\}", V4):
            self.assertNotIn("backdrop-filter:blur", decls, selector.strip()[:80])

    def test_flat_table_and_solid_accent(self):
        self.assertIn("border-collapse:collapse!important", V4)
        self.assertIn("background:var(--accent-fill)!important", V4)
        self.assertIn("box-shadow:none!important", V4)


if __name__ == "__main__":
    unittest.main()
