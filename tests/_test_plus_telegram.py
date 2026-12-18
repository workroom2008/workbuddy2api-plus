"""v2.3.1 Telegram 告警通道：mock 发送、逐通道结果、token 脱敏、
专属代理（http/socks5 选择 + 本地假 SOCKS5 握手）、设置持久化与旧配置兼容。
全程 mock / 本地回环，不真发 Telegram。"""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _isolated_dirs import isolated_data_dirs  # noqa: E402
_TMP = isolated_data_dirs("wb-plus-telegram-")

import wb_plus  # noqa: E402
import wb_settings  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALERT = [{"rule": "test", "uid": "", "title": "标题", "body": "正文"}]


class Resp:
    status = 200
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class TelegramChannelTests(unittest.TestCase):
    def setUp(self):
        wb_plus._ALERT_SENT.clear()

    def test_telegram_send_url_payload_and_channels(self):
        sent = []
        def opener(req, timeout=10):
            sent.append((req.full_url, json.loads(req.data.decode())))
            return Resp()
        r = wb_plus.send_alerts(ALERT, "https://hook.example/x", "pp-tok",
                                opener=opener, dedupe_s=0,
                                telegram_bot_token="123:ABC", telegram_chat_id="-1001")
        self.assertEqual(len(sent), 3)
        tg = [s for s in sent if "api.telegram.org" in s[0]][0]
        self.assertEqual(tg[0], "https://api.telegram.org/bot123:ABC/sendMessage")
        self.assertEqual(tg[1], {"chat_id": "-1001", "text": "标题\n正文"})
        for name in ("webhook", "pushplus", "telegram"):
            self.assertTrue(r["channels"][name]["configured"], name)
            self.assertTrue(r["channels"][name]["ok"], name)

    def test_unconfigured_and_failure_scrubs_token(self):
        def opener(req, timeout=10):
            raise OSError("boom https://api.telegram.org/bot123:ABC/sendMessage")
        r = wb_plus.send_alerts(ALERT, opener=opener, dedupe_s=0,
                                telegram_bot_token="123:ABC", telegram_chat_id="42")
        self.assertFalse(r["channels"]["webhook"]["configured"])
        self.assertIsNone(r["channels"]["webhook"]["ok"])
        self.assertFalse(r["channels"]["telegram"]["ok"])
        self.assertNotIn("123:ABC", json.dumps(r))
        self.assertIn("***", r["channels"]["telegram"]["error"])

    def test_dedupe_unchanged_with_telegram(self):
        calls = []
        def opener(req, timeout=10):
            calls.append(req.full_url)
            return Resp()
        kw = dict(opener=opener, telegram_bot_token="t", telegram_chat_id="1")
        wb_plus.send_alerts(ALERT, **kw)
        r2 = wb_plus.send_alerts(ALERT, **kw)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(r2["skipped"]), 1)

    def test_http_proxy_only_for_telegram(self):
        seen = {}
        class FakeOpener:
            def open(self, req, timeout=10):
                seen["url"] = req.full_url
                return Resp()
        def fake_build(handler):
            seen["proxies"] = handler.proxies
            return FakeOpener()
        with mock.patch.object(wb_plus.urllib.request, "build_opener", fake_build):
            wb_plus._telegram_post("tok", "1", "hi",
                                   proxy="http://192.168.1.250:20171")
        self.assertEqual(seen["proxies"]["https"], "http://192.168.1.250:20171")
        self.assertIn("api.telegram.org", seen["url"])

    def test_socks5_proxy_routed_and_bad_scheme_rejected(self):
        with mock.patch.object(wb_plus, "_socks5_post_json",
                               return_value=200) as m:
            wb_plus._telegram_post("tok", "1", "hi", proxy="socks5://127.0.0.1:1080")
        self.assertEqual(m.call_args[0][2], "socks5://127.0.0.1:1080")
        with self.assertRaises(ValueError):
            wb_plus._telegram_post("tok", "1", "hi", proxy="ftp://127.0.0.1:21")

    def test_socks5_handshake_against_local_fake(self):
        # 假 SOCKS5 代理：握手后把连接桥到本地假 HTTP 服务
        http_srv = socket.socket()
        http_srv.bind(("127.0.0.1", 0))
        http_srv.listen(1)
        http_port = http_srv.getsockname()[1]
        got = {}
        def serve_http():
            conn, _ = http_srv.accept()
            data = b""
            while b"\r\n\r\n" not in data or len(data) < 200:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
                if b'"chat_id"' in data:
                    break
            got["req"] = data
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
            conn.close()
        socks_srv = socket.socket()
        socks_srv.bind(("127.0.0.1", 0))
        socks_srv.listen(1)
        socks_port = socks_srv.getsockname()[1]
        def serve_socks():
            conn, _ = socks_srv.accept()
            greet = conn.recv(4)
            assert greet[0] == 5
            conn.sendall(b"\x05\x00")
            req = conn.recv(512)
            assert req[1] == 1 and req[3] == 3  # CONNECT + domain
            got["connect"] = req
            conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            upstream = socket.create_connection(("127.0.0.1", http_port))
            def pump(a, b):
                try:
                    while True:
                        chunk = a.recv(4096)
                        if not chunk:
                            break
                        b.sendall(chunk)
                except OSError:
                    pass
            t = threading.Thread(target=pump, args=(upstream, conn), daemon=True)
            t.start()
            pump(conn, upstream)
            conn.close()
        threading.Thread(target=serve_http, daemon=True).start()
        threading.Thread(target=serve_socks, daemon=True).start()
        status = wb_plus._socks5_post_json(
            "http://example.test/sendMessage", {"chat_id": "1", "text": "hi"},
            "socks5://127.0.0.1:%d" % socks_port, timeout=5)
        self.assertEqual(status, 200)
        self.assertIn(b"example.test", got["connect"])
        self.assertIn(b'"chat_id"', got["req"])

    def test_settings_persistence_and_legacy_compat(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = wb_settings.plus_config(d)  # 旧配置（无 plus 段）兼容
            self.assertEqual(cfg["alert_telegram_bot_token"], "")
            self.assertEqual(cfg["alert_telegram_proxy"], "")
            wb_settings.set_plus_config(d, {
                "alert_telegram_bot_token": "123:ABC",
                "alert_telegram_chat_id": "-1001",
                "alert_telegram_proxy": "http://192.168.1.250:20171"})
            cfg = wb_settings.plus_config(d)
            self.assertEqual(cfg["alert_telegram_chat_id"], "-1001")
            self.assertEqual(cfg["alert_telegram_proxy"],
                             "http://192.168.1.250:20171")

    def test_dashboard_and_masking_wiring(self):
        html = open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8").read()
        for marker in ("plusTgToken", "plusTgChat", "plusTgProxy",
                       "plusAlertTest", "alert_telegram_bot_token"):
            self.assertIn(marker, html)
        proxy_src = open(os.path.join(ROOT, "wb_proxy.py"), encoding="utf-8").read()
        self.assertIn('masked["alert_telegram_bot_token"] = "***"', proxy_src)
        self.assertIn('patch.pop("alert_telegram_bot_token")', proxy_src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
