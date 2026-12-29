"""桌面指纹硬件字段按 uid 稳定派生（cpuCores/memorySize/arch/osVersion）。

同账号恒定、不同账号有差异、组合相关性合理（低核不配大内存、arm64
只配 Win11 新 build、osVersion 只取正式版 build）；ideVersion/commit/
releaseDate 版本对齐与 machineId/sessionId 派生不随硬件派生变化。
"""
import os
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_fingerprint  # noqa: E402
import wb_identity  # noqa: E402

RELEASE_BUILDS = {"10.0.19045", "10.0.22621", "10.0.22631",
                  "10.0.26100", "10.0.26200"}


def hardware(uid):
    fp = wb_fingerprint.get_desktop_fingerprint(uid, realm="cn")
    return (fp["cpuCores"], fp["memorySize"], fp["arch"], fp["osVersion"])


class HardwareProfileTests(unittest.TestCase):
    def test_same_account_is_stable(self):
        first = hardware("uid-stable-1")
        for _ in range(5):
            self.assertEqual(hardware("uid-stable-1"), first)

    def test_accounts_differ(self):
        combos = Counter(hardware("uid-%d" % i) for i in range(500))
        self.assertGreater(len(combos), 20,
                           "500 个账号不该挤在少数几个硬件组合上: %r"
                           % combos.most_common(3))
        # 旧实现全账号统一 (20, 24, x64, 10.0.26220)：新派生里它至多是
        # 组合表的一行，不能再是全体账号的规格单。
        self.assertLess(combos.get((20, 24, "x64", "10.0.26220"), 0), 5)

    def test_combination_correlation_is_plausible(self):
        for i in range(1000):
            cores, memory, arch, os_version = hardware("acct-%d" % i)
            self.assertIn(os_version, RELEASE_BUILDS)
            self.assertIn(arch, ("x64", "arm64"))
            if cores <= 6:
                self.assertLessEqual(memory, 16,
                                     "低核不配大内存: %r" % ((cores, memory),))
            if memory >= 64:
                self.assertGreaterEqual(cores, 20,
                                        "64G 只配高核: %r" % ((cores, memory),))
            if arch == "arm64":
                self.assertIn(os_version, ("10.0.26100", "10.0.26200"))
                self.assertIn(cores, (10, 12))
            if os_version == "10.0.19045":
                self.assertLessEqual(cores, 8, "Win10 老 build 配老机器")

    def test_version_alignment_and_ids_unchanged(self):
        ver, commit, release = wb_identity.desktop_triple("cn")
        for uid in ("uid-a", "uid-b", "uid-c"):
            fp = wb_fingerprint.get_desktop_fingerprint(uid, realm="cn")
            self.assertEqual(fp["ideVersion"], ver)
            self.assertEqual(fp["extVersion"], ver)
            self.assertEqual(fp["commit"], commit)
            self.assertEqual(fp["releaseDate"], release)
            self.assertEqual(fp["machineId"],
                             wb_fingerprint.derive_id(uid, "machine"))
            self.assertEqual(fp["sessionId"],
                             wb_fingerprint.session_id(uid))

    def test_empty_uid_is_stable(self):
        self.assertEqual(hardware(""), hardware(""))


if __name__ == "__main__":
    unittest.main()
