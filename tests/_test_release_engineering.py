"""Release engineering pins (M6 F1-F3).

The workflows, Dockerfile and compose file are text artifacts nothing else in
the suite executes; these assertions keep the release discipline from silently
disappearing (checksums asset, tag == source version, healthcheck, PUID/PGID).
The last class keeps merge leftovers (conflict markers) out of the tree.

Run with: python _test_release_engineering.py
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class VersionStringTests(unittest.TestCase):
    def test_source_version_strings_agree(self):
        # VERSION 文件是单一事实源；wb_version 回退字面量与 OpenWrt
        # Makefile 的 PKG_VERSION 必须与它一致。
        version = read("VERSION").strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        fallback = re.search(r'FALLBACK_VERSION\s*=\s*"([^"]+)"',
                             read("wb_version.py"))
        self.assertIsNotNone(fallback, "wb_version fallback not found")
        self.assertEqual(fallback.group(1), version)
        pkg = re.search(r"^PKG_VERSION:=(\S+)",
                        read("wrt", "openwrt", "workbuddy2api", "Makefile"),
                        re.M)
        self.assertIsNotNone(pkg, "PKG_VERSION not found")
        self.assertEqual(pkg.group(1), version)


class WorkflowTests(unittest.TestCase):
    def test_pipeline_asserts_tag_against_source(self):
        # One pipeline: the version job asserts tag == VERSION (and the
        # fallback literal / OpenWrt Makefile) before anything builds.
        text = read(".github", "workflows", "pipeline.yml")
        self.assertIn('tags: ["v*"]', text)
        self.assertIn("tag matches source version", text)
        self.assertIn("VERSION", text)
        self.assertIn("FALLBACK_VERSION", text)
        self.assertNotIn("branches:", text)

    def test_checksums_asset_is_made_in_the_same_run(self):
        # checksums.txt used to be a separate workflow on release publish,
        # which fanned one release out into another Actions record.
        text = read(".github", "workflows", "pipeline.yml")
        self.assertIn("checksums.txt", text)
        self.assertIn("sha256sum *.zip *.ipk *.apk SHA256SUMS > checksums.txt", text)
        self.assertIn("dist/checksums.txt", text)


class DockerTests(unittest.TestCase):
    def test_healthcheck_probes_the_health_endpoint(self):
        text = read("Dockerfile")
        self.assertIn("HEALTHCHECK", text)
        self.assertIn("/health", text)

    def test_compose_supports_puid_pgid(self):
        text = read("docker-compose.yml")
        self.assertIn("${PUID:-", text)
        self.assertIn("${PGID:-", text)


class ReadmeTests(unittest.TestCase):
    def test_readme_suite_count_matches_the_tree(self):
        names = [n for n in os.listdir(os.path.join(ROOT, "tests"))
                 if n.startswith("_test_") and n.endswith((".py", ".js"))]
        py = len([n for n in names if n.endswith(".py")])
        js = len([n for n in names if n.endswith(".js")])
        expected = "%d 个套件：%d 个 Python + %d 个 JS" % (len(names), py, js)
        self.assertIn(expected, read("README.md"))


class RepoHygieneTests(unittest.TestCase):
    """解冲突没解干净的残留（冲突标记）不许留在仓库里。

    main 上已经发生过三次：#131 专门清过一次 dashboard 的残留，README 又在
    #243/#245 那批合并里被提交进 12~15 行冲突标记。没有测试盯它的时候，
    Python 文件是直接 SyntaxError，HTML/JS 则是静默坏掉；回滚检查（revert
    guard）还会把「合并时顺手整理掉这些行」算成弄丢 main 的改动（见 #245）。
    """

    MARKER = re.compile(r"^(<{7}|>{7}|\|{7})(\s|$)")

    # 运行时数据与打包产物（.gitignore 里那些）：它们不是源码，不该被扫。
    SKIP_DIRS = (".git", "__pycache__", "node_modules", "accounts", "usage",
                 "logs", "suite-logs", "dist", "python", ".sdk-cache")

    def test_no_conflict_markers_in_the_tree(self):
        offenders = []
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS]
            for name in files:
                path = os.path.join(base, name)
                try:
                    if os.path.getsize(path) > 4 * 1024 * 1024:
                        continue
                    with open(path, "rb") as fh:
                        raw = fh.read()
                except OSError:
                    continue
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue                    # 二进制，跳过
                for line in text.splitlines():
                    if self.MARKER.match(line):
                        offenders.append("%s: %s"
                                         % (os.path.relpath(path, ROOT), line[:60]))
                        break
        self.assertEqual(
            offenders, [],
            "冲突标记残留（解冲突没解干净，两边都要留）：\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
