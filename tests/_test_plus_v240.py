"""v2.4.0 一批专项：凭证预刷新/失效区分、Responses 容错+有状态、
伪流式零内容换号、模型路由表、任务自动全跑/上新到期提醒、
Anthropic 兼容补齐、告警细化。"""
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _isolated_dirs import isolated_data_dirs  # noqa: E402
_TMP = isolated_data_dirs("wb-plus-v240-")

import wb_accounts as A  # noqa: E402
import wb_plus  # noqa: E402
import wb_proxy as P  # noqa: E402
import wb_settings  # noqa: E402
import wb_tasks  # noqa: E402

NOW = 1_800_000_000.0


def make_account(uid="u1", realm="cn", refresh="", expires=0, token="x.y.z"):
    acc = A.Account({"uid": uid, "accessToken": token, "refreshToken": refresh,
                     "expiresAt": expires, "nickname": uid, "enabled": True,
                     "realm": realm})
    return acc


class CredentialStateTests(unittest.TestCase):
    def test_four_states(self):
        cs = wb_plus.credential_state
        self.assertEqual(cs(has_refresh=True, expires_at=NOW + 86400, now=NOW), "ok")
        self.assertEqual(cs(has_refresh=True, expires_at=NOW + 3600, now=NOW),
                         "expiring_refreshable")
        self.assertEqual(cs(has_refresh=True, expires_at=NOW - 10, now=NOW),
                         "expiring_refreshable")
        self.assertEqual(cs(has_refresh=False, expires_at=NOW + 3600, now=NOW),
                         "nonrenewable_usable")
        self.assertEqual(cs(has_refresh=False, expires_at=NOW - 10, now=NOW),
                         "invalid")
        self.assertEqual(cs(has_token=False, now=NOW), "invalid")
        self.assertEqual(cs(is_api_key=True, now=NOW), "static_key")
        self.assertEqual(cs(has_refresh=True, expires_at=NOW + 86400,
                            token_expired=True, now=NOW), "invalid")

    def test_nonrenewable_usable_stays_in_pool_until_expiry(self):
        acc = make_account(expires=time.time() + 60)  # 临期、无 refresh
        self.assertEqual(acc.credential_state(), "nonrenewable_usable")
        self.assertTrue(acc.ready())  # 不提前踢出
        self.assertEqual(acc.unavailable_reason(), "")
        acc.token_expired = True  # 旧逻辑误标也不踢
        self.assertTrue(acc.ready())
        acc2 = make_account(uid="u2", expires=time.time() - 60)
        self.assertEqual(acc2.credential_state(), "invalid")
        self.assertFalse(acc2.ready())  # 已失效退出选号
        self.assertEqual(acc2.unavailable_reason(), "凭证已过期")

    def test_refresh_without_token_only_invalid_after_expiry(self):
        acc = make_account(expires=time.time() + 3600)
        self.assertFalse(acc.refresh())
        self.assertFalse(acc.token_expired)
        acc2 = make_account(uid="u2", expires=time.time() - 60)
        self.assertFalse(acc2.refresh())
        self.assertTrue(acc2.token_expired)

    def test_checkin_401_self_heal(self):
        acc = make_account(refresh="r1", expires=time.time() + 3600)
        calls = []
        def fake_upstream():
            calls.append(1)
            if len(calls) == 1:
                return {"ok": False, "error": "HTTP 401", "code": 401}
            return {"ok": True, "state": "checked", "code": 0, "msg": "ok"}
        with mock.patch.object(acc, "_checkin_upstream", side_effect=fake_upstream), \
             mock.patch.object(acc, "refresh", return_value=True) as refresh:
            res = acc.checkin(trigger="scheduler")
        self.assertTrue(res["ok"])
        self.assertTrue(res["healed_401"])
        refresh.assert_called_once()
        self.assertEqual(len(calls), 2)

    def test_checkin_401_no_heal_when_refresh_fails(self):
        acc = make_account(refresh="r1", expires=time.time() + 3600)
        with mock.patch.object(acc, "_checkin_upstream",
                               return_value={"ok": False, "error": "HTTP 401"}), \
             mock.patch.object(acc, "refresh", return_value=False):
            res = acc.checkin()
        self.assertFalse(res["ok"])

    def test_public_exposes_state(self):
        acc = make_account(expires=time.time() + 3600)
        pub = acc.public()
        self.assertEqual(pub["credentialState"], "nonrenewable_usable")
        self.assertIn("不可续期", pub["credentialStateLabel"])


class ResponsesStateTests(unittest.TestCase):
    def test_store_replay_ttl_cap(self):
        store = wb_plus.ResponseStateStore(ttl_s=100, max_entries=2)
        store.put("resp_1", [{"type": "message", "role": "user", "content": "hi"}],
                  [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": "yo"}]}],
                  now=NOW)
        row = store.get("resp_1", now=NOW + 10)
        replayed = wb_plus.responses_replay_input(row, "next")
        self.assertEqual(len(replayed), 3)
        self.assertEqual(replayed[-1]["content"], "next")
        self.assertIsNone(store.get("resp_1", now=NOW + 200))  # TTL
        for i in range(3):
            store.put("resp_%d" % i, [], [], now=NOW + i)
        self.assertEqual(store.snapshot(now=NOW + 3)["entries"], 2)

    def test_tolerant_translation(self):
        # 未知 item 类型保留文本、未知 role 降级、arguments dict、input dict
        msgs = P._responses_input_to_messages({"input": [
            {"type": "future_item", "text": "keep me"},
            {"type": "message", "role": "weird", "content": "hello"},
            {"type": "function_call", "call_id": "c1", "name": "f",
             "arguments": {"a": 1}},
        ]})
        texts = [m.get("content") for m in msgs]
        self.assertIn("keep me", texts)
        self.assertIn("hello", texts)
        tc = [m for m in msgs if m.get("tool_calls")][0]["tool_calls"][0]
        self.assertEqual(json.loads(tc["function"]["arguments"]), {"a": 1})
        msgs2 = P._responses_input_to_messages(
            {"instructions": [{"type": "input_text", "text": "sys"}],
             "input": {"type": "message", "role": "user", "content": "one"}})
        self.assertEqual(msgs2[0], {"role": "system", "content": "sys"})
        self.assertEqual(msgs2[1]["content"], "one")

    def test_replay_end_to_end_translation(self):
        wb_plus.RESPONSES_STATE.clear()
        wb_plus.RESPONSES_STATE.put(
            "resp_x",
            [{"type": "message", "role": "user", "content": "first"}],
            [{"type": "message", "role": "assistant",
              "content": [{"type": "output_text", "text": "answer1"}]}])
        stored = wb_plus.RESPONSES_STATE.get("resp_x")
        payload = {"model": "m", "previous_response_id": "resp_x",
                   "input": [{"type": "message", "role": "user",
                              "content": "second"}]}
        payload["input"] = wb_plus.responses_replay_input(stored, payload["input"])
        chat = P.responses_to_chat(payload)
        contents = [m["content"] for m in chat["messages"]]
        self.assertEqual(contents, ["first", "answer1", "second"])
        wb_plus.RESPONSES_STATE.clear()


class PseudoStreamTests(unittest.TestCase):
    def test_chunk_has_content(self):
        self.assertFalse(wb_plus.chunk_has_content(
            {"choices": [{"delta": {"role": "assistant"}}]}))
        self.assertFalse(wb_plus.chunk_has_content(
            {"choices": [{"delta": {}, "finish_reason": "stop"}],
             "usage": {"total_tokens": 1}}))
        self.assertTrue(wb_plus.chunk_has_content(
            {"choices": [{"delta": {"content": "hi"}}]}))
        self.assertTrue(wb_plus.chunk_has_content(
            {"choices": [{"delta": {"tool_calls": [{"id": "1"}]}}]}))

    def _run_stream(self, lines, reopen):
        out = io.BytesIO()
        handler = P.Handler.__new__(P.Handler)
        handler.wfile = out
        handler.key_entry = None
        account = types.SimpleNamespace(uid="acc1", proxy="",
                                        chat_base_url=lambda: "http://x")
        stream = io.BytesIO(b"".join(lines))
        with mock.patch.object(P.wb_settings, "egress_backoff_enabled",
                               return_value=False), \
             mock.patch.object(P, "record_upstream_usage"), \
             mock.patch.object(P, "record_error"):
            P.Handler._chat_stream_response(
                handler, stream, "model", None, account, time.time(),
                reopen=reopen, headers_sent=True)
        return out.getvalue()

    def test_zero_content_empty_completion_rotates(self):
        empty = [b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n',
                 b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
                 b'data: [DONE]\n\n']
        good = io.BytesIO(
            b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            b'data: [DONE]\n\n')
        acc2 = types.SimpleNamespace(uid="acc2", proxy="",
                                     chat_base_url=lambda: "http://x")
        calls = []
        def reopen():
            calls.append(1)
            return good, acc2, None
        body = self._run_stream(empty, reopen)
        self.assertEqual(len(calls), 1)          # 换号重试了一次
        self.assertIn(b"hello", body)            # 客户端只看到新号内容
        self.assertNotIn(b"zero_output", body)

    def test_zero_content_abort_rotates(self):
        class Boom:
            def __iter__(self):
                yield b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
                raise ConnectionResetError("dropped")
            def close(self):
                pass
        out = io.BytesIO()
        handler = P.Handler.__new__(P.Handler)
        handler.wfile = out
        handler.key_entry = None
        account = types.SimpleNamespace(uid="acc1", proxy="",
                                        chat_base_url=lambda: "http://x")
        good = io.BytesIO(
            b'data: {"choices":[{"delta":{"content":"recovered"}}]}\n\n'
            b'data: [DONE]\n\n')
        acc2 = types.SimpleNamespace(uid="acc2", proxy="",
                                     chat_base_url=lambda: "http://x")
        with mock.patch.object(P.wb_settings, "egress_backoff_enabled",
                               return_value=False), \
             mock.patch.object(P, "record_upstream_usage"), \
             mock.patch.object(P, "record_error"):
            P.Handler._chat_stream_response(
                handler, Boom(), "model", None, account, time.time(),
                reopen=lambda: (good, acc2, None), headers_sent=True)
        self.assertIn(b"recovered", out.getvalue())


class ModelRouteTests(unittest.TestCase):
    def test_parse_variants(self):
        routes = wb_plus.parse_model_routes(
            "fast -> cn:model-a, intl:model-b\n"
            "smart = model-c\n"
            "# comment\nbad line\n")
        self.assertEqual(routes["fast"], [{"realm": "cn", "model": "model-a"},
                                          {"realm": "intl", "model": "model-b"}])
        self.assertEqual(routes["smart"], [{"realm": "", "model": "model-c"}])
        routes2 = wb_plus.parse_model_routes({"x": ["cn:a", "b"]})
        self.assertEqual(routes2["x"][0]["realm"], "cn")
        self.assertEqual(wb_plus.model_route_candidates("FAST", routes),
                         routes["fast"])
        self.assertEqual(wb_plus.model_route_candidates("nope", routes), [])

    def test_candidate_fallthrough_and_pin_realm(self):
        seen = []
        def fake_open(payload, session_key=None, target_realm=None, **kw):
            seen.append((payload["model"], target_realm))
            if payload["model"] == "model-a":
                raise P.RateLimited(None, "limited", wait=5)
            return ("resp", "acc", None)
        with tempfile.TemporaryDirectory() as d:
            wb_settings.set_plus_config(
                d, {"model_routes": "fast -> cn:model-a, intl:model-b"})
            with mock.patch.object(P, "ACCOUNTS_DIR", d), \
                 mock.patch.object(P, "open_upstream", side_effect=fake_open):
                out = P.open_upstream_with_fallback(
                    {"model": "fast", "messages": []}, target_realm="cn")
        self.assertEqual(out[0], "resp")
        self.assertEqual(seen, [("model-a", "cn"), ("model-b", "intl")])


class TaskAutoTests(unittest.TestCase):
    def test_pool_changes_new_and_expiring(self):
        tasks = [{"task_code": "a", "name": "A"},
                 {"task_code": "b", "name": "B",
                  "end_time": NOW + 2 * 86400},
                 {"task_code": "c", "name": "C", "status": "claimed",
                  "end_time": NOW + 86400}]
        first = wb_plus.task_pool_changes(None, tasks, now=NOW)
        self.assertEqual(first["new"], [])  # 首次只建基线
        self.assertEqual([r["task_code"] for r in first["expiring"]], ["b"])
        second = wb_plus.task_pool_changes(["a"], tasks, now=NOW)
        self.assertEqual({r["task_code"] for r in second["new"]}, {"b", "c"})

    def test_baseline_persisted(self):
        with tempfile.TemporaryDirectory() as d:
            acc = make_account()
            acc.accounts_dir = d
            c1 = wb_tasks.task_pool_changes(acc, [{"task_code": "x"}])
            self.assertEqual(c1["new"], [])
            c2 = wb_tasks.task_pool_changes(
                acc, [{"task_code": "x"}, {"task_code": "y", "name": "Y"}])
            self.assertEqual([r["task_code"] for r in c2["new"]], ["y"])

    def test_can_growth_tasks_daily_gate(self):
        acc = make_account()
        self.assertTrue(acc.can_growth_tasks())
        acc.last_growth_tasks = time.strftime("%Y-%m-%d %H:%M:%S")
        self.assertFalse(acc.can_growth_tasks())
        acc.last_growth_tasks = "2020-01-01 00:00:00"
        self.assertTrue(acc.can_growth_tasks())
        intl = make_account(uid="i1", realm="intl")
        self.assertFalse(intl.can_growth_tasks())


class AnthropicCompatTests(unittest.TestCase):
    def test_models_list_shape_and_pagination(self):
        out = wb_plus.anthropic_models_list(
            [("m1", {"name": "Model One"}), ("m2", {}), ("m3", {})], limit=2)
        self.assertEqual(out["data"][0],
                         {"type": "model", "id": "m1",
                          "display_name": "Model One",
                          "created_at": "2025-01-01T00:00:00Z"})
        self.assertTrue(out["has_more"])
        self.assertEqual(out["first_id"], "m1")
        self.assertEqual(out["last_id"], "m2")
        page2 = wb_plus.anthropic_models_list(
            [("m1", {}), ("m2", {}), ("m3", {})], after_id="m2")
        self.assertEqual([r["id"] for r in page2["data"]], ["m3"])
        self.assertFalse(page2["has_more"])

    def test_failed_tool_result_preserved(self):
        chat = P.messages_to_chat({
            "model": "m", "max_tokens": 10,
            "messages": [
                {"role": "user", "content": "run it"},
                {"role": "assistant", "content": [
                    {"type": "tool_use", "id": "t1", "name": "bash",
                     "input": {"cmd": "false"}}]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "t1",
                     "is_error": True,
                     "content": [{"type": "text", "text": "exit 1: boom"}]}]},
                {"role": "user", "content": [
                    {"type": "tool_result", "is_error": True,
                     "content": {"error": "orphan failure detail"}}]},
            ]})
        tool_msgs = [m for m in chat["messages"] if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertIn("error:", tool_msgs[0]["content"])
        self.assertIn("exit 1: boom", tool_msgs[0]["content"])
        all_text = json.dumps(chat["messages"], ensure_ascii=False)
        self.assertIn("orphan failure detail", all_text)  # 无 id 不丢

    def test_dual_auth_candidates(self):
        handler = P.Handler.__new__(P.Handler)
        handler.headers = {"Authorization": "Bearer placeholder",
                           "x-api-key": "real-key"}
        handler.path = "/v1/models"
        keys = handler._supplied_keys()
        self.assertIn("placeholder", keys)
        self.assertIn("real-key", keys)


class AlertDetailTests(unittest.TestCase):
    def test_all_rules(self):
        alerts = wb_plus.evaluate_alerts({
            "pool_usage_pct": 92, "pool_usage_threshold": 85,
            "expiry_days": 3,
            "expiring": [{"uid": "u1", "days": 2, "credit": 100},
                         {"uid": "u2", "days": 9, "credit": 100}],
            "daily_budget": [{"uid": "u1", "used": 90, "budget": 100},
                             {"uid": "u2", "used": 100, "budget": 100},
                             {"uid": "u3", "used": 10, "budget": 100}],
            "credentials": [{"uid": "u4", "state": "invalid"},
                            {"uid": "u5", "state": "nonrenewable_usable"}],
            "task_new": [{"task_code": "n1", "name": "新活动"}],
            "task_expiring": [{"task_code": "e1", "name": "限时", "days": 1.5}],
        })
        rules = [a["rule"] for a in alerts]
        for expected in ("pool_pct_high", "credit_expiring",
                         "daily_budget_near", "daily_budget_exceeded",
                         "credential_invalid", "credential_nonrenewable",
                         "task_new", "task_expiring"):
            self.assertIn(expected, rules)
        self.assertEqual(rules.count("credit_expiring"), 1)  # 9 天不报


class PlusConfigTests(unittest.TestCase):
    def test_v240_defaults_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = wb_settings.plus_config(d)
            self.assertTrue(cfg["tasks_auto_daily"])
            self.assertTrue(cfg["responses_state_enabled"])
            self.assertTrue(cfg["pseudo_stream_retry"])
            self.assertEqual(cfg["alert_expiry_days"], 3)
            wb_settings.set_plus_config(d, {
                "model_routes": "fast -> cn:a, intl:b",
                "alert_daily_budget_credit": 500,
                "tasks_auto_daily": False})
            cfg = wb_settings.plus_config(d)
            self.assertIn("fast", cfg["model_routes"])
            self.assertEqual(cfg["alert_daily_budget_credit"], 500)
            self.assertFalse(cfg["tasks_auto_daily"])


if __name__ == "__main__":
    unittest.main()
