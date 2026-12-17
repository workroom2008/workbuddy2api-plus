"""Agents remote / mounted modes + stations removal regression.

Pins: remote panels get script generation (validated, escaped, LAN
base_url, only the selected key), direct writes stay refused remotely,
WB_AGENTS_HOME mounted mode writes confined to that home preserving
owner/mode, and the removed stations feature no longer routes or lists
models while the WorkBuddy chain is untouched.
"""
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("ACCOUNTS_DIR", tempfile.mkdtemp(prefix="wb-agents-remote-"))
os.environ.setdefault("WB_PROXY_USAGE_DIR", tempfile.mkdtemp(prefix="wb-agents-remote-use-"))

import wb_agents as A  # noqa: E402
import wb_proxy  # noqa: E402
import wb_settings  # noqa: E402


class FakeHandler:
    client_address = ("192.168.1.20", 40000)
    headers = {"Host": "192.168.1.250:8788"}
    server = type("S", (), {"server_address": ("0.0.0.0", 8788)})()
    _agents_mode = wb_proxy.Handler._agents_mode
    _agents_host_base_url = wb_proxy.Handler._agents_host_base_url
    _agents_base_url_hint = wb_proxy.Handler._agents_base_url_hint
    _agents_resolve_key = wb_proxy.Handler._agents_resolve_key

    def __init__(self):
        self.wfile = io.BytesIO()
        self.sent = []

    def send_response(self, code):
        self.sent.append(("status", code))

    def send_header(self, k, v):
        self.sent.append((k, v))

    def end_headers(self):
        pass

    def _error(self, code, msg, kind="invalid_request_error"):
        self.response = (code, msg)
        return (code, msg)

    def _json(self, code, obj):
        self.response = (code, obj)
        return (code, obj)


def script_payload(**kw):
    base = {"client": "dsh", "platform": "posix",
            "base_url": "http://192.168.1.250:8788/v1",
            "key_id": "", "model": "deepseek-v4.1-flash",
            "models": [{"id": "deepseek-v4.1-flash"}]}
    base.update(kw)
    return base


class ScriptGenerationTests(unittest.TestCase):
    def generate(self, **kw):
        h = FakeHandler()
        with mock.patch.object(wb_proxy, "API_KEY", "sk-wb-plus-" + "a" * 32), \
                mock.patch.object(wb_proxy, "configured_keys", return_value=[
                    {"id": "k1", "name": "other", "key": "sk-other-secret",
                     "enabled": True}]):
            wb_proxy.Handler._handle_agents_script(h, script_payload(**kw))
        return h

    def test_posix_script(self):
        h = self.generate()
        data = json.loads(h.wfile.getvalue().decode())
        self.assertEqual(data["filename"], "wb-setup-dsh.sh")
        self.assertIn("http://192.168.1.250:8788/agents/cli", data["script"])
        self.assertIn("--base-url 'http://192.168.1.250:8788/v1'", data["script"])
        self.assertIn("sk-wb-plus-" + "a" * 32, data["script"])
        self.assertNotIn("sk-other-secret", data["script"])
        self.assertIn(("Cache-Control", "no-store"), h.sent)

    def test_windows_script(self):
        h = self.generate(platform="windows", client="claude-code")
        data = json.loads(h.wfile.getvalue().decode())
        self.assertTrue(data["filename"].endswith(".bat"))
        self.assertIn("wb_agents.py", data["script"])
        self.assertIn("--no-models", data["script"])

    def test_validation(self):
        for kw in ({"client": "nope"},
                   {"base_url": "http://x/v1; rm -rf /"},
                   {"base_url": "javascript:alert(1)"},
                   {"model": "a'; rm -rf /"},
                   {"platform": "plan9"},
                   {"models": []}):
            h = self.generate(**kw)
            self.assertEqual(h.response[0], 400, kw)

    def test_key_escaping_posix(self):
        h = FakeHandler()
        with mock.patch.object(wb_proxy, "API_KEY", "a'b$(id)"), \
                mock.patch.object(wb_proxy, "configured_keys", return_value=[]):
            wb_proxy.Handler._handle_agents_script(h, script_payload())
        script = json.loads(h.wfile.getvalue().decode())["script"]
        self.assertIn("'a'\\''b$(id)'", script)


class ModeTests(unittest.TestCase):
    def test_modes(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WB_AGENTS_HOME", None)
            self.assertEqual(wb_proxy.agents_mode(("192.168.1.20", 1)), "remote")
        with mock.patch.dict(os.environ, {"WB_AGENTS_HOME": "/agents-home"}):
            self.assertEqual(wb_proxy.agents_mode(("192.168.1.20", 1)), "mounted")
            self.assertEqual(wb_proxy.agents_home_env(), os.path.abspath("/agents-home"))


class MountedWriteTests(unittest.TestCase):
    def test_dsh_apply_preserves_mode_and_confines(self):
        home = tempfile.mkdtemp(prefix="wb-mounted-home-")
        acct = tempfile.mkdtemp(prefix="wb-mounted-acct-")
        dsh = os.path.join(home, ".dsh")
        profile = os.path.join(dsh, "profiles", "web")
        os.makedirs(profile)
        cred = os.path.join(dsh, ".credentials.yaml")
        patch = os.path.join(profile, "cordis.patch.yml")
        with open(cred, "w") as fh:
            fh.write("existing: true\n")
        with open(patch, "w") as fh:
            fh.write("# profile\n")
        os.chmod(cred, 0o640)
        os.chmod(patch, 0o600)
        A.integrate(acct, "dsh", "http://192.168.1.250:8788/v1", "sk-test",
                    models=[{"id": "deepseek-v4.1-flash"}],
                    home=home, confine_home=home, preserve_owner=True)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(cred).st_mode), 0o640)
            self.assertEqual(stat.S_IMODE(os.stat(patch).st_mode), 0o600)
            self.assertEqual(os.stat(cred).st_uid, os.geteuid())
        status = A.dsh_gateway_status(home)
        self.assertTrue(status["present"] and status["configured"], status)
        self.assertIn("192.168.1.250", status["base_url"] or "")
        A.restore(acct, "dsh", home=home, confine_home=home,
                  preserve_owner=True)
        with open(cred) as fh:
            self.assertEqual(fh.read(), "existing: true\n")

    def test_confine_rejects_escape(self):
        home = tempfile.mkdtemp(prefix="wb-mounted-home-")
        acct = tempfile.mkdtemp(prefix="wb-mounted-acct-")
        with mock.patch.dict(os.environ, {"CODEX_HOME": "/tmp/elsewhere-codex"}):
            with self.assertRaises(A.AgentConfigError):
                A.integrate(acct, "codex", "http://192.168.1.250:8788/v1",
                            "sk-test", home=home, confine_home=home,
                            preserve_owner=True)

    def test_chown_failure_refuses_and_keeps_original(self):
        if os.name != "posix":
            self.skipTest("posix only")
        home = tempfile.mkdtemp(prefix="wb-mounted-home-")
        acct = tempfile.mkdtemp(prefix="wb-mounted-acct-")
        dsh = os.path.join(home, ".dsh")
        os.makedirs(dsh)
        cred = os.path.join(dsh, ".credentials.yaml")
        with open(cred, "w") as fh:
            fh.write("keep: me\n")
        real_stat = os.stat

        def fake_stat(path, *a, **kw):
            st = real_stat(path, *a, **kw)
            if str(path).endswith(".credentials.yaml"):
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev,
                                       st.st_nlink, 424242, 424242,
                                       st.st_size, st.st_atime, st.st_mtime,
                                       st.st_ctime))
            return st

        with mock.patch.object(A.os, "stat", fake_stat), \
                mock.patch.object(A.os, "chown",
                                  side_effect=PermissionError("nope")):
            with self.assertRaises(A.AgentConfigError):
                A.integrate(acct, "dsh", "http://192.168.1.250:8788/v1",
                            "sk-test", models=[{"id": "m"}],
                            home=home, confine_home=home,
                            preserve_owner=True)
        with open(cred) as fh:
            self.assertEqual(fh.read(), "keep: me\n")


class StationsRemovedTests(unittest.TestCase):
    def test_no_stations_module_or_routes(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, "wb_stations.py")))
        src = open(os.path.join(ROOT, "wb_proxy.py"), encoding="utf-8").read()
        self.assertNotIn("wb_stations", src)
        self.assertNotIn('"/stations', src)
        html = open(os.path.join(ROOT, "dashboard.html"), encoding="utf-8").read()
        self.assertNotIn("pageStations", html)
        self.assertNotIn("公益站", html)

    def test_station_model_name_not_routed(self):
        # A former station model id now takes the plain WorkBuddy path:
        # model resolution has no station branch left to hit.
        src = open(os.path.join(ROOT, "wb_proxy.py"), encoding="utf-8").read()
        self.assertNotIn("_station_dispatch", src)
        self.assertNotIn("models_entries", src)


class DefaultModelSelectionTests(unittest.TestCase):
    FIVE = ["deepseek-v4.1-flash", "deepseek-v4-pro", "glm-5.4",
            "glm-5.3-flash", "hy4flash-free"]

    def test_default_five_in_order(self):
        self.assertEqual(list(wb_settings.DEFAULT_AGENT_MODELS), self.FIVE)

    def test_never_saved_uses_defaults_missing_skipped(self):
        acct = tempfile.mkdtemp(prefix="wb-default-models-")
        self.assertIsNone(wb_settings.agent_model_selection(acct))
        self.assertEqual(
            wb_settings.effective_agent_model_selection(acct), self.FIVE)
        self.assertEqual(
            wb_settings.effective_agent_model_selection(
                acct, ["glm-5.4", "other", "deepseek-v4.1-flash"]),
            ["deepseek-v4.1-flash", "glm-5.4"])

    def test_saved_selection_wins_and_empty_stays_empty(self):
        acct = tempfile.mkdtemp(prefix="wb-default-models-")
        wb_settings.set_agent_model_selection(acct, ["model-x"])
        self.assertEqual(
            wb_settings.effective_agent_model_selection(acct, self.FIVE),
            ["model-x"])
        wb_settings.set_agent_model_selection(acct, [])
        self.assertEqual(
            wb_settings.effective_agent_model_selection(acct, self.FIVE), [])

    def test_script_embeds_effective_models(self):
        gen = ScriptGenerationTests()
        h = gen.generate(models=self.FIVE)
        data = json.loads(h.wfile.getvalue().decode())
        self.assertIn("--models " + ",".join(self.FIVE), data["script"])
        self.assertIn("--models " + ",".join(self.FIVE), data["command"])

    def test_script_without_models_uses_defaults(self):
        gen = ScriptGenerationTests()
        payload = script_payload()
        del payload["models"]
        h = FakeHandler()
        acct = tempfile.mkdtemp(prefix="wb-default-models-")
        with mock.patch.object(wb_proxy, "API_KEY", "sk-wb-plus-" + "a" * 32), \
                mock.patch.object(wb_proxy, "ACCOUNTS_DIR", acct), \
                mock.patch.object(wb_proxy.Handler, "_agents_models",
                                  return_value=[{"id": m} for m in self.FIVE]):
            wb_proxy.Handler._handle_agents_script(h, payload)
        data = json.loads(h.wfile.getvalue().decode())
        self.assertIn("--models " + ",".join(self.FIVE), data["script"])

    def test_cli_fetch_filters_to_selection_in_order(self):
        payload = {"data": [{"id": "glm-5.4"}, {"id": "other"},
                            {"id": "deepseek-v4.1-flash"}]}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(payload).encode()

        with mock.patch.object(A.urllib.request, "urlopen",
                               return_value=Resp()):
            models = A.fetch_models_from_gateway(
                "http://127.0.0.1:8788/v1", "sk-test", only=self.FIVE)
        self.assertEqual([m["id"] for m in models],
                         ["deepseek-v4.1-flash", "glm-5.4"])
    DISPLAY = {
        "deepseek-v4.1-flash": "DeepSeek-V4.1-Flash",
        "deepseek-v4-pro": "DeepSeek-V4-Pro",
        "glm-5.4": "GLM-5.4",
        "glm-5.3-flash": "GLM-5.3-Flash",
        "hy4flash-free": "Xiaomi MiMo-V2.6-Pro",
    }

    def test_display_name_mapping_all_copies(self):
        self.assertEqual(wb_settings.MODEL_DISPLAY_NAMES, self.DISPLAY)
        self.assertEqual(A.MODEL_DISPLAY_NAMES, self.DISPLAY)
        html = open(os.path.join(ROOT, "dashboard.html"),
                    encoding="utf-8").read()
        for mid, display in self.DISPLAY.items():
            self.assertIn("'%s': '%s'" % (mid, display), html)
            # 目录 name 不一致时也以映射为准；非五者用目录 name / 回退 id。
            self.assertEqual(
                wb_settings.model_display_name(mid, "Hy4 flash"), display)
            self.assertEqual(A.model_display_name(mid, "Hy4 flash"), display)
        self.assertEqual(
            wb_settings.model_display_name("other", "Other Name"),
            "Other Name")
        self.assertEqual(wb_settings.model_display_name("other"), "other")

    def test_written_config_id_unchanged_name_is_display(self):
        home = tempfile.mkdtemp(prefix="wb-display-home-")
        models = [{"id": mid, "name": "Hy4 flash"} for mid in self.FIVE]
        for client in ("dsh", "crush", "opencode"):
            built = A.plan(client, "http://127.0.0.1:8788/v1", "sk-test",
                           model="deepseek-v4.1-flash", models=models,
                           home=home)
            text = "\n".join(f["content"] for f in built["files"])
            for mid, display in self.DISPLAY.items():
                self.assertIn(mid, text, client)
                self.assertIn(display, text, client)
            self.assertNotIn("Hy4 flash", text, client)

    def test_gateway_model_entry_display_name(self):
        entry = wb_proxy.model_entry(
            "hy4flash-free", {"name": "Hy4 flash"}, realm="intl")
        self.assertEqual(entry["id"], "hy4flash-free")
        self.assertEqual(entry["name"], "Xiaomi MiMo-V2.6-Pro")
        self.assertEqual(entry["display_name"], "Xiaomi MiMo-V2.6-Pro")



if __name__ == "__main__":
    unittest.main()
