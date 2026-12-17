"""媒体能力单一事实源：目录里有带标签的模型，才有对应能力。

四种情形：目录无媒体模型 / 只有生图 / 只有生视频 / 双 realm 各自对应。
钉住：/v1/media/models 的 capabilities 与 routes_live 同源派生；没有
模型时不许把开关打开（settings save 守卫）；页面文案不再指向设置页。
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TMP = tempfile.TemporaryDirectory(prefix="wb-media-caps-")
os.environ["ACCOUNTS_DIR"] = os.path.join(_TMP.name, "accounts")
os.environ["WB_PROXY_USAGE_DIR"] = os.path.join(_TMP.name, "usage")
os.environ["WB_MEDIA_DIR"] = os.path.join(_TMP.name, "media")
os.makedirs(os.environ["ACCOUNTS_DIR"], exist_ok=True)

import wb_media as M
import wb_proxy as P
import wb_settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def payload(*entries):
    return {"code": 0, "data": {"models": [
        {"id": "glm-5.3", "name": "GLM-5.3", "tags": ["craft"]}] + list(entries)}}


IMG = {"id": "img-1", "name": "Img", "tags": ["text-to-image"]}
EDIT = {"id": "img-edit", "name": "Edit", "tags": ["image-to-image"]}
VID = {"id": "vid-1", "name": "Vid", "tags": ["text-to-video", "image-to-video"],
       "videoGeneration": {"minSeconds": 3, "maxSeconds": 15,
                           "resolutions": ["720P"], "defaultResolution": "720P"}}


class FakeHandler(P.Handler):
    def __init__(self, body=None):
        self.sent = None
        self.path = "/v1/media/models"
        self.key_entry = {"id": "k-1"}
        self._body = body

    def _json(self, code, obj):
        self.sent = (code, obj)
        return obj

    def _error(self, code, message, err_type="server_error"):
        self.sent = (code, message, err_type)
        return None

    def _authorized(self):
        return True

    def _payload_or_error(self):
        return self._body


class CapabilitySourceTests(unittest.TestCase):
    def setUp(self):
        self.saved_catalog = dict(P._catalog_raw)
        self.saved_media = dict(
            wb_settings.load(os.environ["ACCOUNTS_DIR"]).get("media") or {})
        P._catalog_raw.clear()

    def tearDown(self):
        P._catalog_raw.clear()
        P._catalog_raw.update(self.saved_catalog)
        data = dict(wb_settings.load(os.environ["ACCOUNTS_DIR"]))
        data["media"] = self.saved_media
        wb_settings.save(os.environ["ACCOUNTS_DIR"], data)

    def set_media(self, **kw):
        base = {"enabled": False, "realm": "cn", "identity": "desktop"}
        base.update(kw)
        wb_settings.set_media_config(os.environ["ACCOUNTS_DIR"], base)

    def models(self, realm=None):
        handler = FakeHandler()
        handler._get_media_models({"realm": [realm]} if realm else {})
        code, body = handler.sent
        self.assertEqual(code, 200, body)
        return body

    def save(self, media):
        handler = FakeHandler(body={"media": media})
        handler._handle_settings_save()
        return handler.sent

    def test_no_media_models_no_capability_no_enable(self):
        P._catalog_raw["cn"] = payload()
        self.set_media(enabled=False)
        body = self.models()
        self.assertEqual(body["models"], [])
        self.assertFalse(body["capabilities"]["any"])
        self.assertEqual(body["routes_live"], {"images": False, "videos": False})
        self.assertIn("没有", body["catalog_reason"])
        # 开关守卫：没有模型不许开
        code, message = self.save({"enabled": True, "realm": "cn"})[:2]
        self.assertEqual(code, 400)
        self.assertIn("不能开启", message)
        self.assertFalse(
            wb_settings.media_config(os.environ["ACCOUNTS_DIR"])["enabled"])

    def test_image_only(self):
        P._catalog_raw["cn"] = payload(IMG, EDIT)
        self.set_media(enabled=True)
        body = self.models()
        caps = body["capabilities"]
        self.assertTrue(caps["text-to-image"]["available"])
        self.assertTrue(caps["image-to-image"]["available"])
        self.assertFalse(caps["text-to-video"]["available"])
        self.assertTrue(caps["image"])
        self.assertFalse(caps["video"])
        self.assertEqual(body["routes_live"], {"images": True, "videos": False})

    def test_video_only(self):
        P._catalog_raw["cn"] = payload(VID)
        self.set_media(enabled=True)
        body = self.models()
        caps = body["capabilities"]
        self.assertFalse(caps["image"])
        self.assertTrue(caps["video"])
        self.assertEqual(body["routes_live"], {"images": False, "videos": True})

    def test_dual_realm_each_own_catalog(self):
        P._catalog_raw["cn"] = payload(IMG)
        P._catalog_raw["intl"] = payload(VID)
        self.set_media(enabled=True, realm="cn")
        cn = self.models("cn")
        intl = self.models("intl")
        self.assertTrue(cn["capabilities"]["image"])
        self.assertFalse(cn["capabilities"]["video"])
        self.assertFalse(intl["capabilities"]["image"])
        self.assertTrue(intl["capabilities"]["video"])
        # 配置出口是 cn：intl 只是预览，路由不算 live
        self.assertEqual(cn["routes_live"], {"images": True, "videos": False})
        self.assertEqual(intl["routes_live"], {"images": False, "videos": False})
        self.assertEqual(intl["configured_realm"], "cn")
        # 切到有模型的 intl 放行；切到没模型的区拦截
        code = self.save({"enabled": True, "realm": "intl"})[0]
        self.assertEqual(code, 200)
        P._catalog_raw["cn"] = payload()
        code, message = self.save({"enabled": True, "realm": "cn"})[:2]
        self.assertEqual(code, 400)

    def test_disabled_preview_still_lists_models(self):
        P._catalog_raw["cn"] = payload(IMG, VID)
        self.set_media(enabled=False)
        body = self.models()
        self.assertEqual(len(body["models"]), 2)
        self.assertTrue(body["capabilities"]["any"])
        self.assertEqual(body["routes_live"], {"images": False, "videos": False})

    def test_capabilities_pure_function(self):
        caps = M.media_capabilities([{"id": "a", "tags": ["text-to-video"]}])
        self.assertEqual(caps["text-to-video"]["models"], ["a"])
        self.assertFalse(caps["image"])
        self.assertTrue(caps["any"])


class DashboardMediaSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_no_settings_page_pointer(self):
        self.assertNotIn("生图 / 生视频的开关在「设置」页", self.html)

    def test_switch_disabled_by_catalog(self):
        self.assertIn("enabledEl.disabled = noModels", self.html)
        self.assertIn('id="mediaCaps"', self.html)
        self.assertIn("routes_live", self.html)
        # 双出口分别读取，不拿一区的目录证明另一区
        self.assertIn("['cn', 'intl'].map", self.html)


if __name__ == "__main__":
    unittest.main()
