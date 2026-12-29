"""上游连接池：身份优先级（x-user-id 稳定分键）+ 全局空闲上限。

身份：token 旋转不换池键（x-user-id > x-refresh-token > authorization），
不同账号仍隔离，空 uid 落到下一优先级。
全局上限：WB_UPSTREAM_POOL_TOTAL（默认 64）封顶空闲 socket 总数，超限
按最旧淘汰并当场 close，stats 可观测（idle_total/idle_cap/evicted_global）。

单元层用假连接直接驱动 _KeepAlivePool，不碰网络；真 TCP 的复用/回收
行为由 _test_upstream_pool.py 覆盖。
"""
import os
import sys
import unittest
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_upstream_pool as pool  # noqa: E402


class FakeConn(object):
    def __init__(self, name):
        self.name = name
        self.closed = False
        self.sock = None

    def close(self):
        self.closed = True


def discriminator(headers):
    req = urllib.request.Request("https://www.workbuddy.ai/v2/chat",
                                 headers=headers)
    return pool._identity_discriminator(req)


class IdentityPriorityTests(unittest.TestCase):
    def test_user_id_wins_over_rotating_tokens(self):
        before = discriminator({"Authorization": "Bearer tok-1",
                                "X-Refresh-Token": "r-1",
                                "X-User-Id": "uid-1"})
        after = discriminator({"Authorization": "Bearer tok-2",
                               "X-Refresh-Token": "r-2",
                               "X-User-Id": "uid-1"})
        self.assertTrue(before.startswith("x-user-id:"))
        self.assertEqual(before, after, "token 旋转不该换池键")

    def test_different_users_isolated_even_with_same_token(self):
        a = discriminator({"Authorization": "Bearer shared",
                           "X-User-Id": "uid-a"})
        b = discriminator({"Authorization": "Bearer shared",
                           "X-User-Id": "uid-b"})
        self.assertNotEqual(a, b)

    def test_refresh_token_before_authorization(self):
        a = discriminator({"Authorization": "Bearer tok-1",
                           "X-Refresh-Token": "r-1"})
        b = discriminator({"Authorization": "Bearer tok-2",
                           "X-Refresh-Token": "r-1"})
        self.assertTrue(a.startswith("x-refresh-token:"))
        self.assertEqual(a, b)

    def test_authorization_fallback_and_anonymous(self):
        a = discriminator({"Authorization": "Bearer tok-1"})
        b = discriminator({"Authorization": "Bearer tok-2"})
        self.assertTrue(a.startswith("authorization:"))
        self.assertNotEqual(a, b)
        self.assertEqual(discriminator({}), "")

    def test_blank_user_id_falls_through(self):
        blank = discriminator({"X-User-Id": "   ",
                               "Authorization": "Bearer tok-1"})
        self.assertTrue(blank.startswith("authorization:"),
                        "空 uid 不能把所有请求挤进同一个键")

    def test_exact_headers_path_same_priority(self):
        req = urllib.request.Request("https://www.workbuddy.ai/v2/chat")
        exact = [("Authorization", "Bearer tok-1"),
                 ("X-User-Id", "uid-1")]
        self.assertTrue(
            pool._identity_discriminator(req, exact).startswith("x-user-id:"))


class PoolTotalEnvTests(unittest.TestCase):
    def test_default_and_invalid_and_floor(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WB_UPSTREAM_POOL_TOTAL", None)
            self.assertEqual(pool._pool_total(), 64)
        for raw, want in (("8", 8), ("abc", 64), ("0", 1), ("-5", 1)):
            with mock.patch.dict(os.environ,
                                 {"WB_UPSTREAM_POOL_TOTAL": raw}):
                self.assertEqual(pool._pool_total(), want, raw)


class GlobalCapTests(unittest.TestCase):
    def setUp(self):
        self.pool = pool._KeepAlivePool()

    def key(self, n):
        return ("https", "www.workbuddy.ai", 443, "", "x-user-id:%d" % n)

    def release(self, n, name):
        conn = FakeConn(name)
        self.pool.release(self.key(n), conn)
        return conn

    def test_global_cap_evicts_oldest_across_keys(self):
        with mock.patch.dict(os.environ, {"WB_UPSTREAM_POOL_TOTAL": "3"}):
            conns = [self.release(i, "c%d" % i) for i in range(5)]
            snapshot = self.pool.snapshot_stats()
            self.assertEqual(snapshot["idle_total"], 3)
            self.assertEqual(snapshot["idle_cap"], 3)
            self.assertEqual(snapshot["evicted_global"], 2)
            self.assertTrue(conns[0].closed and conns[1].closed,
                            "最旧的两条被淘汰并 close，不泄漏")
            self.assertFalse(any(c.closed for c in conns[2:]))
            self.assertEqual(sum(self.pool.idle_counts().values()), 3)

    def test_per_key_cap_still_applies_without_global_eviction(self):
        with mock.patch.dict(os.environ, {"WB_UPSTREAM_POOL_TOTAL": "64"}):
            conns = [self.release(1, "c%d" % i) for i in range(3)]
            snapshot = self.pool.snapshot_stats()
            self.assertEqual(snapshot["idle_total"], 2, "每键默认上限 2")
            self.assertEqual(snapshot["evicted_global"], 0)
            self.assertTrue(conns[0].closed)

    def test_lowered_cap_enforced_on_next_acquire(self):
        with mock.patch.dict(os.environ, {"WB_UPSTREAM_POOL_TOTAL": "64"}):
            conns = [self.release(i, "c%d" % i) for i in range(4)]
        with mock.patch.dict(os.environ, {"WB_UPSTREAM_POOL_TOTAL": "2"}):
            # acquire 的全局扫描先把存量压回上限，再取最新的一条复用。
            with mock.patch.object(pool, "_connection_looks_alive",
                                   lambda conn: True):
                for conn in conns:
                    conn.sock = mock.Mock()
                got, reused = self.pool.acquire(
                    self.key(3), 5, lambda: FakeConn("new"))
            snapshot = self.pool.snapshot_stats()
            self.assertTrue(reused)
            self.assertIs(got, conns[3])
            self.assertEqual(snapshot["evicted_global"], 2)
            self.assertTrue(conns[0].closed and conns[1].closed)
            self.assertEqual(snapshot["idle_total"], 1)

    def test_stats_snapshot_shape(self):
        with mock.patch.dict(os.environ, {"WB_UPSTREAM_POOL_TOTAL": "7"}):
            self.release(1, "a")
            self.release(2, "b")
            snapshot = self.pool.snapshot_stats()
            for field in ("created", "reused", "evicted", "evicted_global",
                          "dead", "discarded", "idle_total", "idle_keys",
                          "idle_cap"):
                self.assertIn(field, snapshot)
            self.assertEqual(snapshot["idle_total"], 2)
            self.assertEqual(snapshot["idle_keys"], 2)
            self.assertEqual(snapshot["idle_cap"], 7)


if __name__ == "__main__":
    unittest.main()
