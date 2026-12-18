"""版本号体系与自动更新开关（v2.1.0 定版）。

钉住：
  * VERSION 文件是单一事实源，wb_version 回退字面量与之相等；
  * 版本解析/比较只认 vX.Y.Z，2.1.0 > 2.0.1（旧部署能被提醒）；
  * 环境注入 WB_VERSION / WB_BUILD_SHA 优先，展示形如 v2.1.0 · abc1234；
  * 自动安装开关默认关、显式开启才为真；
  * 发现新版回调只在 newer 时触发，回调抛错不影响检查结论；
  * Dockerfile / compose 带版本注入与 Watchtower 标签（默认不启用）。
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import wb_settings  # noqa: E402
import wb_updates  # noqa: E402
import wb_version  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class VersionSourceTests(unittest.TestCase):
    def test_version_file_is_single_source(self):
        version = read("VERSION").strip()
        self.assertEqual(wb_version.FALLBACK_VERSION, version)
        self.assertEqual(wb_version.current_version(), version)

    def test_parse_and_compare(self):
        self.assertEqual(wb_version.parse_version("v2.1.0"), (2, 1, 0))
        self.assertEqual(wb_version.parse_version("2.1.0"), (2, 1, 0))
        self.assertIsNone(wb_version.parse_version("2.1"))
        self.assertIsNone(wb_version.parse_version("v2.1.0-rc1"))
        self.assertIsNone(wb_version.parse_version(""))
        self.assertTrue(wb_version.is_newer("2.1.0", "2.0.1"))
        self.assertFalse(wb_version.is_newer("2.0.1", "2.1.0"))
        self.assertFalse(wb_version.is_newer("2.1.0", "2.1.0"))
        # wb_updates 的比较与 wb_version 必须同口径
        self.assertEqual(wb_updates.is_newer("2.1.0", "2.0.1"),
                         wb_version.is_newer("2.1.0", "2.0.1"))

    def test_env_injection_wins(self):
        old = {k: os.environ.get(k) for k in ("WB_VERSION", "WB_BUILD_SHA")}
        try:
            os.environ["WB_VERSION"] = "v9.9.9"
            os.environ["WB_BUILD_SHA"] = "ABCDEF1234567890"
            self.assertEqual(wb_version.current_version(), "9.9.9")
            self.assertEqual(wb_version.build_sha(), "abcdef1")
            self.assertEqual(wb_version.display_version(), "v9.9.9 · abcdef1")
            os.environ["WB_VERSION"] = "not-a-version"
            os.environ["WB_BUILD_SHA"] = "xyz"
            self.assertEqual(wb_version.current_version(),
                             read("VERSION").strip())
            self.assertEqual(wb_version.build_sha(), "")
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class AutoInstallSwitchTests(unittest.TestCase):
    def test_default_off_and_explicit_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(wb_settings.update_auto_install_enabled(tmp))
            wb_settings.set_update_auto_install_enabled(tmp, True)
            self.assertTrue(wb_settings.update_auto_install_enabled(tmp))
            wb_settings.set_update_auto_install_enabled(tmp, False)
            self.assertFalse(wb_settings.update_auto_install_enabled(tmp))

    def test_callback_fires_only_when_newer(self):
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            checker = wb_updates.UpdateChecker(
                current_version="2.0.1", settings_dir=tmp,
                fetcher=lambda url, timeout: (
                    '[{"tag_name": "v2.1.0", "draft": false,'
                    ' "prerelease": false,'
                    ' "html_url": "https://github.com/x/y/releases/tag/v2.1.0",'
                    ' "published_at": "2026-12-17T00:00:00Z"}]'),
                on_update_available=seen.append)
            status = checker.check(manual=True)
            self.assertTrue(status["update_available"])
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0]["latest_tag"], "v2.1.0")

    def test_callback_failure_does_not_break_check(self):
        def boom(status):
            raise RuntimeError("boom")
        with tempfile.TemporaryDirectory() as tmp:
            checker = wb_updates.UpdateChecker(
                current_version="2.0.1", settings_dir=tmp,
                fetcher=lambda url, timeout: (
                    '[{"tag_name": "v2.1.0", "draft": false,'
                    ' "prerelease": false,'
                    ' "html_url": "https://github.com/x/y/releases/tag/v2.1.0",'
                    ' "published_at": ""}]'),
                on_update_available=boom)
            status = checker.check(manual=True)
            self.assertTrue(status["update_available"])
            self.assertEqual(status["last_error"], "")


class DockerWiringTests(unittest.TestCase):
    def test_dockerfile_injects_version_and_sha(self):
        text = read("Dockerfile")
        self.assertIn("ARG WB_VERSION", text)
        self.assertIn("ARG WB_BUILD_SHA", text)
        self.assertIn("org.opencontainers.image.version", text)
        self.assertIn("org.opencontainers.image.revision", text)
        self.assertIn("COPY wb_*.py dashboard.html VERSION ./", text)

    def test_compose_watchtower_opt_in(self):
        text = read("docker-compose.yml")
        self.assertIn("com.centurylinklabs.watchtower.enable=true", text)
        self.assertIn("profiles:", text)
        self.assertIn("autoupdate", text)

    def test_workflows_deduplicated_branch_vs_tag(self):
        # Branch push: tests only. Tag push: image + release only.
        # Release publish must not rebuild the image a second time.
        docker = read(".github", "workflows", "docker-build-main.yml")
        self.assertIn('tags: [ "v*" ]', docker)
        self.assertNotIn("branches: [ main ]", docker)
        tests = read(".github", "workflows", "tests.yml")
        self.assertIn("branches: [main]", tests)
        self.assertNotIn('tags: ["v*"]', tests)
        publish = read(".github", "workflows", "docker-publish.yml")
        self.assertNotIn("types: [ published ]", publish)
        self.assertIn("workflow_dispatch:", publish)
        # The image has exactly one tag, :latest - no version/sha/browser
        # tags from either build workflow.
        for text in (docker, publish):
            self.assertIn("type=raw,value=latest", text)
            self.assertNotIn("type=sha", text)
            self.assertNotIn("type=ref,event=tag", text)
            self.assertNotIn("value=${{ github.event.release.tag_name }}", text)
            self.assertNotIn(":browser", text)

    def test_tag_build_updates_latest_and_version_args(self):
        text = read(".github", "workflows", "docker-build-main.yml")
        self.assertIn("WB_VERSION=${{ steps.ver.outputs.version }}", text)
        self.assertIn("WB_BUILD_SHA=${{ github.sha }}", text)
        self.assertIn("startsWith(github.ref, 'refs/tags/v')", text)


if __name__ == "__main__":
    unittest.main()
