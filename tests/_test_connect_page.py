"""接入方式独立成一级入口：导航、页面内容、设置页不留重复折叠块。"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConnectPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_nav_entries(self):
        self.assertIn("'gateway','connect','accounts'", self.html)
        self.assertIn("'gateway', 'connect', 'accounts'", self.html)
        self.assertIn('data-next-tab="connect"', self.html)
        self.assertIn('id="btnNavConnect"', self.html)
        self.assertIn("['connect', btnConnect, pageConnect]", self.html)
        self.assertIn("connect: { title: '接入'", self.html)

    def test_page_content(self):
        page = self.html.split('id="pageConnect"', 1)[1].split(
            'id="pageAccounts"', 1)[0]
        for marker in ("connectBaseUrl", "connectCurl", "connectOpenaiEnv",
                       "connectAnthropicEnv", "GET /v1/models",
                       "POST /v1/chat/completions", "POST /v1/responses",
                       "POST /v1/messages", "switchMainTab('agents')",
                       "switchMainTab('settings')"):
            self.assertIn(marker, page)

    def test_settings_no_duplicate_fold(self):
        self.assertNotIn('id="apiKeyExamples"', self.html)
        self.assertNotIn("renderApiKeyExamples", self.html)
        self.assertIn("已独立到「接入」页", self.html)

    def test_agents_cross_link(self):
        self.assertIn("只想手动填地址与协议端点，看「接入」页", self.html)

    def test_settings_cards_hug_content(self):
        self.assertIn(
            'html[data-ui="next"] #pageSettings .page-nav-body{align-items:start}',
            self.html)


if __name__ == "__main__":
    unittest.main()
