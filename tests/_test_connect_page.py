"""接入方式在设置「API 与出口」子页右列，不再是独立一级页。

左列 API Key（紧凑列表行），右列接入方式（Base URL / 四条端点 /
cURL / 折叠的环境变量片段），两列配对等高；账号代理槽通栏在下方。
旧 ?tab=connect 书签落到设置 API 子页。
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConnectInSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_no_standalone_connect_page_or_nav(self):
        for marker in ('id="pageConnect"', 'id="btnNavConnect"',
                       'data-next-tab="connect"', "nextGo('connect')",
                       "'gateway','connect','accounts'",
                       "'gateway', 'connect', 'accounts'",
                       "connect: { title: '接入'"):
            self.assertNotIn(marker, self.html)
        # 旧书签兜底：tab=connect 改落设置 API 子页
        self.assertIn("q === 'connect'", self.html)
        self.assertIn("function gotoSettingsConnect()", self.html)

    def test_connect_section_in_settings_api_pair(self):
        settings = self.html.split('id="pageSettings"', 1)[1]
        pair = settings.split('class="wb-api-pair"', 1)[1].split(
            '账号代理槽', 1)[0]
        # 左 Key 右接入：顺序即左右
        self.assertLess(pair.index('API Key'), pair.index('接入方式'))
        for marker in ("connectBaseUrl", "connectCurl", "connectOpenaiEnv",
                       "connectAnthropicEnv", "GET /v1/models",
                       "POST /v1/chat/completions", "POST /v1/responses",
                       "POST /v1/messages", 'id="settingsConnectSection"',
                       "copyApiKeyExample('base'", "copyApiKeyExample('curl'"):
            self.assertIn(marker, pair)
        # 环境变量折叠，不再层层叠卡
        self.assertIn('<details class="connect-env">', pair)
        # 代理槽通栏，不再独占右列
        self.assertIn('class="wb-span-full"', settings)
        # 分组映射含接入方式
        self.assertIn("items: ['API Key', '接入方式', '账号代理槽'", self.html)

    def test_no_dead_links_to_connect_page(self):
        self.assertNotIn('去接入页', self.html)
        self.assertNotIn('已独立到「接入」页', self.html)
        self.assertNotIn("switchMainTab('connect')", self.html)
        # 智能体页互链改锚点到设置 API 子页
        self.assertIn('onclick="gotoSettingsConnect()"', self.html)

    def test_settings_masonry_no_blank_columns(self):
        # 瀑布流两列 + 通栏配对行，短卡不被长卡撑出空白
        self.assertIn('columns:2; column-gap:16px', self.html)
        self.assertIn('column-span:all', self.html)
        self.assertIn(
            'html[data-ui="next"] #pageSettings .page-nav-body{align-items:start}',
            self.html)
        # Key 紧凑行：去嵌套卡片边框
        self.assertIn('#keyList .key-card{', self.html)
        self.assertIn('border-top:1px solid var(--line)', self.html)


if __name__ == "__main__":
    unittest.main()
