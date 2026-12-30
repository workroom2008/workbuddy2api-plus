# -*- coding: utf-8 -*-
"""wb_plus.py — v2.3.0 第 1–5 批的共享逻辑（自写实现）。

把错误码处置、模型整体不可用提升、延迟 EWMA、出站节拍、告警、
回执/积分流水、加密备份、IP 黑名单、Key 到期/限额等纯逻辑收在一处，
wb_proxy / wb_tasks / wb_scheduler 只做接线。出处只提原始项目
Sliverkiss/workbuddy2api；思路参考同类项目的公开说明，代码独立完成。
"""
import base64
import fnmatch
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
import zipfile

# ---------------------------------------------------------------- 第1批 错误码表
# scope: model=只停账号×模型 / channel=渠道容量(不罚号) / request=请求本身问题
# penalty: none=零惩罚 / model=模型冷却 / account=账号冷却
# action: rotate=换号 / same=同号等待重试 / stop=停手交回客户端
UPSTREAM_ERROR_POLICY = {
    11134: {"scope": "channel", "penalty": "none", "action": "rotate",
            "cooldown_s": 0, "label": "provider temporarily unavailable",
            "hint": "上游模型供应商暂时不可用，不是账号问题；已换号重试，仍失败请稍后重试或换模型。"},
    14003: {"scope": "model", "penalty": "model", "action": "rotate",
            "cooldown_s": 60, "label": "model busy / too many requests",
            "hint": "该账号的这个模型正忙；只停「账号×模型」组合，其余模型与账号不受影响。"},
    # 14024 = UsageLimitExceededModelPool：模型池用量超限，scope 只到
    # 「账号×模型」，不是账号级限额。冷却参考 14003 量级取 60s
    # （同类项目 12-26~12-30 共同补入；上游未给重置墙钟时不编造更长窗口）。
    14024: {"scope": "model", "penalty": "model", "action": "rotate",
            "cooldown_s": 60, "label": "model pool usage limit exceeded",
            "hint": "该账号的这个模型池用量已超限（14024）；只停「账号×模型」组合并换号，其余模型与账号不受影响。"},
    6021: {"scope": "channel", "penalty": "none", "action": "same",
           "cooldown_s": 0, "wait_s": 2.0, "label": "queue.full",
           "hint": "上游准入队列已满（渠道级容量），不是账号问题，换号无意义；已在请求内短暂等待重试。"},
    6020: {"scope": "channel", "penalty": "none", "action": "same",
           "cooldown_s": 0, "wait_s": 3.0, "label": "queue.waiting",
           "hint": "上游排队中；已在请求内等待后同号重试，不罚号。"},
    11158: {"scope": "model", "penalty": "model", "action": "rotate",
            "cooldown_s": 3600, "label": "model not allowed for this user type",
            "hint": "这个账号的档位不能用该模型；只停「账号×模型」组合并换号，不罚整个账号。"},
    11102: {"scope": "request", "penalty": "none", "action": "stop",
            "cooldown_s": 0, "label": "service/model info not found",
            "hint": "上游找不到这个模型 id（大小写敏感，display name 也算不存在）；换号无用，请核对模型 id。"},
    11129: {"scope": "request", "penalty": "none", "action": "stop",
            "cooldown_s": 0, "label": "invalid function parameters",
            "hint": "工具/函数参数不合法；不罚号，请修正请求参数。"},
    11150: {"scope": "request", "penalty": "none", "action": "stop",
            "cooldown_s": 0, "label": "reasoning effort unsupported",
            "hint": "该模型不支持所请求的 reasoning effort；不罚号。"},
}
QUEUE_WAIT_CODES = frozenset((6020, 6021))
QUEUE_WAIT_MAX_TOTAL_S = 12.0
QUEUE_WAIT_MAX_ROUNDS = 3


def error_policy(code):
    try:
        return UPSTREAM_ERROR_POLICY.get(int(code))
    except (TypeError, ValueError):
        return None


def queue_wait_seconds(code, round_no=0):
    pol = error_policy(code) or {}
    base = float(pol.get("wait_s") or 0)
    return min(base * (1.5 ** max(0, round_no)), 6.0)


# ------------------------------------------------- 整体不可用模型提升（第1批）
class ModelUnavailableRegistry:
    """同一 (realm, model) 在窗口内被多个账号报 11134/11102 等渠道级错误时，
    提升为「整体不可用」：短期内快速失败 + /v1/models 标注，避免每个请求
    都把整个池子遍历一遍。"""

    def __init__(self, window_s=120.0, threshold=3, hold_s=180.0):
        self.window_s = window_s
        self.threshold = threshold
        self.hold_s = hold_s
        self._lock = threading.Lock()
        self._hits = {}    # (realm,model) -> {uid: epoch}
        self._until = {}   # (realm,model) -> epoch

    def note(self, realm, model, uid, code, now=None):
        if code not in (11134, 6021):
            return 0.0
        now = time.time() if now is None else now
        key = (realm or "", model or "")
        with self._lock:
            hits = {u: t for u, t in self._hits.get(key, {}).items()
                    if now - t <= self.window_s}
            hits[str(uid or "-")] = now
            self._hits[key] = hits
            if len(hits) >= self.threshold:
                self._until[key] = max(self._until.get(key, 0.0), now + self.hold_s)
                return self._until[key]
            return 0.0

    def remaining(self, realm, model, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return max(0.0, self._until.get((realm or "", model or ""), 0.0) - now)

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return [{"realm": r, "model": m, "retry_after_s": int(u - now)}
                    for (r, m), u in sorted(self._until.items()) if u > now]

    def clear(self):
        with self._lock:
            self._hits.clear()
            self._until.clear()


MODEL_UNAVAILABLE = ModelUnavailableRegistry()

# ------------------------------------------------- 12153 会话吊销熔断门
SESSION_DEAD_CODE = 12153


class SessionDeadCircuit:
    """12153（会话被吊销）短窗多号熔断的纯逻辑注册表。

    同一 realm 在 window_s 内有 >= threshold 个**不同**账号报 12153，
    判定为上游成片吊销会话：熔断 hold_s 秒，期间派发层零上游快速失败。
    规则钉死三条：
      * 单号 12153 不触发整池熔断（走既有单号 401/失效处置）；
      * 已熔断期间新 12153 不续期（until 只在触发瞬间定死）；
      * 任意账号上游成功即解除熔断并清事件窗。
    """

    def __init__(self, window_s=60.0, threshold=2, hold_s=120.0):
        self.window_s = window_s
        self.threshold = threshold
        self.hold_s = hold_s
        self._lock = threading.Lock()
        self._hits = {}    # realm -> {uid: epoch}
        self._until = {}   # realm -> epoch

    def note_dead(self, realm, uid, now=None):
        """登记一次 12153；触发/已熔断时返回熔断截止 epoch，否则 0。"""
        now = time.time() if now is None else now
        realm = realm or ""
        with self._lock:
            until = self._until.get(realm, 0.0)
            if until > now:
                return until          # 已熔断：不续期、不延长
            hits = {u: t for u, t in self._hits.get(realm, {}).items()
                    if now - t <= self.window_s}
            hits[str(uid or "-")] = now
            self._hits[realm] = hits
            if len(hits) >= self.threshold:
                self._until[realm] = now + self.hold_s
                return self._until[realm]
            return 0.0

    def note_success(self, realm, uid=None, now=None):
        """任意账号上游成功：解除该 realm 熔断并清事件窗。返回是否曾熔断。"""
        realm = realm or ""
        with self._lock:
            was = self._until.pop(realm, 0.0) > 0
            self._hits.pop(realm, None)
            return was

    def remaining(self, realm, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return max(0.0, self._until.get(realm or "", 0.0) - now)

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return [{"realm": r, "retry_after_s": int(u - now)}
                    for r, u in sorted(self._until.items()) if u > now]

    def clear(self):
        with self._lock:
            self._hits.clear()
            self._until.clear()


SESSION_DEAD_CIRCUIT = SessionDeadCircuit()

# ------------------------------------------------- 非回环弱 key 闸（纯判定）
_PLACEHOLDER_KEYS = frozenset((
    "", "changeme", "change-me", "change_me", "placeholder", "your-api-key",
    "your_api_key", "your-key", "sk-xxxx", "xxxx", "xxxxxxxx", "example",
    "default", "admin", "password", "test", "demo", "none", "null",
))


def host_is_loopback(host):
    """监听地址是否确证回环。空/通配/主机名一律按非回环（无法确证）。"""
    host = str(host or "").strip().strip("[]").lower()
    if host in ("localhost", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def weak_key_risk(host, panel_keys, effective_key, auth_disabled=False):
    """非回环监听且没有任何真 Key 时的暴露风险判定。

    仅当三条同时成立才报风险，绝不误伤已有 Key 的现网部署：
      * 监听非回环；
      * 面板 Key 列表为空；
      * 生效 Key（env API_KEY / 启动器生成 / 面板覆盖后的实际值）
        为空或占位符。
    auth_disabled 是运营者显式关鉴权，不重复告警。
    返回 (risk: bool, reason: str)。
    """
    if auth_disabled:
        return False, ""
    if host_is_loopback(host):
        return False, ""
    if panel_keys:
        return False, ""
    key = str(effective_key or "").strip()
    if key.lower() not in _PLACEHOLDER_KEYS:
        return False, ""
    return True, ("non-loopback bind (%s) with no panel API key and an "
                  "empty/placeholder gateway key" % (host or "0.0.0.0"))

# ------------------------------------------------- 缓存亲和：会话键（第1批）
def session_key_from(headers, payload):
    """conversation_id 优先，其次 session/prompt_cache_key/metadata；都没有
    返回 None，调用方再用内容前缀哈希兜底（affinity_route）。"""
    payload = payload or {}
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    candidates = []
    if headers is not None:
        for name in ("X-Conversation-Id", "Conversation-Id", "X-Session-Id",
                     "Session-Id", "X-Prompt-Cache-Key"):
            try:
                candidates.append(headers.get(name))
            except Exception:
                pass
    candidates += [payload.get("conversation_id"), payload.get("conversationId"),
                   payload.get("session_id"), payload.get("sessionId"),
                   payload.get("prompt_cache_key"),
                   meta.get("conversation_id"), meta.get("session_id"),
                   meta.get("prompt_cache_key")]
    for value in candidates:
        if value is not None and str(value).strip():
            return str(value).strip()[:200]
    return None


def content_affinity_key(messages):
    """内容回退哈希：system + 首条 user（稳定前缀），同对话每轮同键。"""
    msgs = messages or []
    if not msgs:
        return None
    head = msgs[:2]
    blob = json.dumps(head, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return "pfx-" + hashlib.sha256(blob).hexdigest()[:16]


def is_zero_output(result):
    """非流式聚合结果是否零输出（无正文/推理/工具调用）。"""
    if not isinstance(result, dict):
        return True
    choices = result.get("choices") or []
    if not choices:
        return True
    msg = (choices[0] or {}).get("message") or {}
    if str(msg.get("content") or "").strip():
        return False
    if str(msg.get("reasoning_content") or "").strip():
        return False
    if msg.get("tool_calls"):
        return False
    return True


# ------------------------------------------------- 第4批 调度：EWMA/避让/节拍
class LatencyEWMA:
    def __init__(self, alpha=0.3):
        self.alpha = alpha
        self._lock = threading.Lock()
        self._vals = {}   # uid -> (ewma_ms, samples)

    def note(self, uid, ms):
        if not uid or ms is None or ms < 0:
            return
        with self._lock:
            old, n = self._vals.get(uid, (None, 0))
            val = float(ms) if old is None else old + self.alpha * (float(ms) - old)
            self._vals[uid] = (val, n + 1)

    def get(self, uid):
        with self._lock:
            return self._vals.get(uid, (None, 0))[0]

    def score(self, uid, base=1.0):
        """权重修正因子：延迟越低因子越大，钳制在 [0.5, 2.0]，无样本为 1。"""
        val = self.get(uid)
        if not val:
            return base
        return base * max(0.5, min(2.0, 3000.0 / max(val, 1.0)))

    def snapshot(self):
        with self._lock:
            return {u: {"ewma_ms": round(v, 1), "samples": n}
                    for u, (v, n) in self._vals.items()}

    def clear(self):
        with self._lock:
            self._vals.clear()


LATENCY = LatencyEWMA()


def window_avoidance_factor(reset_at, now=None, horizon_s=300.0):
    """模型窗口临近重置时避让：越接近重置越降权（留给重置后新窗口），
    已过重置或无窗口信息不降。返回 (0.2..1.0] 因子。"""
    if not reset_at:
        return 1.0
    now = time.time() if now is None else now
    remain = float(reset_at) - now
    if remain <= 0 or remain > horizon_s:
        return 1.0
    return max(0.2, remain / horizon_s)


def reserve_soft_factor(balance, reserve):
    """保留积分软线：余额在保留线 2 倍以内线性降权而非硬停；低于保留线
    仍给 0.1（硬停由既有 reserve 守卫决定，这里只做软调度）。"""
    try:
        balance = float(balance)
        reserve = float(reserve)
    except (TypeError, ValueError):
        return 1.0
    if reserve <= 0 or balance >= reserve * 2:
        return 1.0
    if balance <= reserve:
        return 0.1
    return 0.1 + 0.9 * (balance - reserve) / reserve


class OutboundPacer:
    """出站节拍：同一账号两次出站的最小间隔，避免突发打爆上游。"""

    def __init__(self, min_interval_s=0.0):
        self.min_interval_s = max(0.0, float(min_interval_s or 0))
        self._lock = threading.Lock()
        self._last = {}

    def wait_seconds(self, uid, now=None):
        if self.min_interval_s <= 0:
            return 0.0
        now = time.time() if now is None else now
        with self._lock:
            last = self._last.get(uid, 0.0)
            wait = max(0.0, last + self.min_interval_s - now)
            self._last[uid] = now + wait
            return wait


PACER = OutboundPacer(float(os.environ.get("WB_OUTBOUND_PACE_S", "0") or 0))


def balance_trend(points, now=None):
    """余额趋势：近 7 天点线性回归斜率/日、预计耗尽天数、方向。

    points=[(epoch, balance)] 或 [(epoch, balance, expiring)]。
    只用近 7 天的点回归（旧点不拖斜率）；点不足 2 个或跨度太短
    时方向 unknown。latest_expiring 带出最近一点的临期量。
    """
    now = time.time() if now is None else now
    pts = []
    for row in points or []:
        try:
            t, b = float(row[0]), float(row[1])
        except (TypeError, ValueError, IndexError):
            continue
        exp = None
        if len(row) > 2 and row[2] is not None:
            try:
                exp = float(row[2])
            except (TypeError, ValueError):
                exp = None
        pts.append((t, b, exp))
    pts.sort()
    recent = [p for p in pts if p[0] >= now - 7 * 86400] or pts[-2:]
    if len(recent) < 2:
        return {"points": len(recent), "slope_per_day": None,
                "days_to_empty": None, "direction": "unknown",
                "latest": recent[-1][1] if recent else None,
                "latest_expiring": recent[-1][2] if recent else None}
    n = len(recent)
    xs = [(t - recent[0][0]) / 86400.0 for t, _b, _e in recent]
    ys = [b for _t, b, _e in recent]
    mx, my = sum(xs) / n, sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    slope = (sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
             if denom > 1e-12 else 0.0)
    latest = ys[-1]
    days_to_empty = (latest / -slope) if slope < 0 and latest > 0 else None
    return {"points": n, "slope_per_day": round(slope, 2),
            "days_to_empty": round(days_to_empty, 1) if days_to_empty else None,
            "direction": "down" if slope < -0.01 else ("up" if slope > 0.01 else "flat"),
            "latest": latest, "latest_expiring": recent[-1][2]}


def expiry_batches(rows, window_days):
    """到期提醒批次：窗口内全包按 账号|到期日 汇总一条。

    rows: [{uid, days, credit, expire_date}]（每包一行）。
    返回 [{uid, days(最近), credit(合计), expire_date, batch_key}]。
    """
    batches = {}
    for row in rows or []:
        days = row.get("days")
        if days is None or float(days) > float(window_days) or float(days) < 0:
            continue
        date = str(row.get("expire_date") or "")
        key = "%s|%s" % (row.get("uid") or "", date)
        batch = batches.setdefault(key, {
            "uid": str(row.get("uid") or ""), "expire_date": date,
            "batch_key": key, "credit": 0.0, "days": float(days)})
        batch["credit"] += float(row.get("credit") or 0)
        batch["days"] = min(batch["days"], float(days))
    out = list(batches.values())
    for batch in out:
        batch["credit"] = round(batch["credit"], 2)
        batch["days"] = round(batch["days"], 1)
    out.sort(key=lambda b: (b["days"], b["uid"]))
    return out


def _expiry_alert_state_path(accounts_dir):
    return os.path.join(accounts_dir, "plus_expiry_alerts.json")


def filter_expiry_alerts(accounts_dir, alerts, max_per_batch=3):
    """到期提醒去重落盘：同一批次最多提醒 max_per_batch 次。

    返回 (可发告警, 被抑制数)。只过滤不计数；发送后调
    mark_expiry_alerts_sent 落盘计数，重启不重置。
    """
    try:
        with open(_expiry_alert_state_path(accounts_dir), encoding="utf-8") as fh:
            state = json.load(fh)
        if not isinstance(state, dict):
            state = {}
    except Exception:
        state = {}
    kept, suppressed = [], 0
    for alert in alerts or []:
        key = alert.get("batch_key")
        if alert.get("rule") == "credit_expiring" and key:
            if int(state.get(key) or 0) >= max_per_batch:
                suppressed += 1
                continue
        kept.append(alert)
    return kept, suppressed


def mark_expiry_alerts_sent(accounts_dir, alerts):
    try:
        with open(_expiry_alert_state_path(accounts_dir), encoding="utf-8") as fh:
            state = json.load(fh)
        if not isinstance(state, dict):
            state = {}
    except Exception:
        state = {}
    for alert in alerts or []:
        key = alert.get("batch_key")
        if alert.get("rule") == "credit_expiring" and key:
            state[key] = int(state.get(key) or 0) + 1
    # 清理过期批次键（到期日已过 7 天以上）
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
    state = {k: v for k, v in state.items()
             if (k.rsplit("|", 1)[-1] or "9999") >= cutoff}
    try:
        os.makedirs(accounts_dir, exist_ok=True)
        tmp = _expiry_alert_state_path(accounts_dir) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
        os.replace(tmp, _expiry_alert_state_path(accounts_dir))
    except OSError:
        pass
    return state


# ------------------------------------------------- 第2批 回执/流水/补领/重跑
def _append_jsonl(path, row):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def _read_jsonl(path, limit=200):
    rows = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except OSError:
        return []
    return rows[-max(1, int(limit)):]


def receipts_path(accounts_dir):
    return os.path.join(accounts_dir, "plus_receipts.jsonl")


def ledger_path(accounts_dir):
    return os.path.join(accounts_dir, "plus_credit_ledger.jsonl")


def record_receipt(accounts_dir, kind, uid="", ok=True, detail="", credit=0,
                   items=None, now=None):
    row = {"at": now or time.time(), "kind": kind, "uid": str(uid or "")[:64],
           "ok": bool(ok), "detail": str(detail or "")[:500],
           "credit": credit or 0, "items": items or []}
    try:
        _append_jsonl(receipts_path(accounts_dir), row)
        if credit:
            _append_jsonl(ledger_path(accounts_dir),
                          {"at": row["at"], "uid": row["uid"], "kind": kind,
                           "credit": credit, "detail": row["detail"]})
    except OSError:
        pass
    return row


def read_receipts(accounts_dir, limit=100):
    return list(reversed(_read_jsonl(receipts_path(accounts_dir), limit)))


def read_ledger(accounts_dir, limit=100):
    rows = _read_jsonl(ledger_path(accounts_dir), limit)
    return {"rows": list(reversed(rows)),
            "total_credit": sum(r.get("credit") or 0 for r in rows)}


def claimable_tasks(tasks):
    """补领清扫对象：已达标/已完成未领的任务。

    已领取、未解锁（locked，Sequential 族每日解锁一环，领也领不到）
    一律跳过不报错；target 必须 >0 才认进度达标（target 缺失/为 0 时
    cur>=tgt 恒真，会把没达标的任务误判可领、刷假失败）。
    """
    out = []
    for t in tasks or []:
        if not isinstance(t, dict) or t.get("locked"):
            continue
        status = str(t.get("status") or "")
        if status == "claimed":
            continue
        try:
            cur = float(t.get("current") or 0)
            tgt = float(t.get("target") or 0)
        except (TypeError, ValueError):
            continue
        if status == "completed" or (tgt > 0 and cur >= tgt):
            out.append(t)
    return out


def sweep_claims(tasks, claim_fn):
    """对每个可补领任务调用 claim_fn(code)->{ok,credit,msg}，返回回执 items。"""
    items, total = [], 0
    for t in claimable_tasks(tasks):
        code = t.get("task_code") or ""
        try:
            res = claim_fn(code) or {}
        except Exception as exc:
            res = {"ok": False, "msg": str(exc)}
        credit = res.get("credit") or 0 if res.get("ok") else 0
        total += credit
        items.append({"task_code": code, "ok": bool(res.get("ok")),
                      "credit": credit, "msg": str(res.get("msg") or "")[:200]})
    return {"items": items, "total_credit": total,
            "claimed": sum(1 for i in items if i["ok"])}


def failed_items(receipt):
    """只重跑失败项：从一条回执里挑出失败的 items。"""
    return [i for i in (receipt or {}).get("items") or [] if not i.get("ok")]


# ------------------------------------------------- 第2批 告警 webhook + PushPlus + Telegram
_ALERT_SENT = {}
_ALERT_LOCK = threading.Lock()


def evaluate_alerts(snapshot, now=None):
    """snapshot: {checkin_failures:[uid], expiring:[{uid,days,credit}],
    pool_usage_pct, degraded:[uid]} -> 告警列表（纯函数，可测）。"""
    now = time.time() if now is None else now
    alerts = []
    for uid in snapshot.get("checkin_failures") or []:
        alerts.append({"rule": "checkin_failed", "uid": str(uid),
                       "title": "签到失败", "body": "账号 %s 签到/任务执行失败" % str(uid)[:8]})
    expiry_days = float(snapshot.get("expiry_days") or 3)
    for row in snapshot.get("expiring") or []:
        days = row.get("days")
        if days is not None and days <= expiry_days:
            alerts.append({"rule": "credit_expiring", "uid": str(row.get("uid") or ""),
                           "batch_key": row.get("batch_key") or "",
                           "title": "积分到期提醒",
                           "body": "账号 %s 有 %s 积分将在 %s 天内到期%s"
                                   % (str(row.get("uid") or "")[:8], row.get("credit"), days,
                                      ("（到期日 %s）" % row["expire_date"])
                                      if row.get("expire_date") else "")})
    # 池告警口径：预计耗尽天数 / 临期占比优先，旧使用率口径兜底
    days_to_empty = snapshot.get("days_to_empty")
    if days_to_empty is not None and float(days_to_empty) <= float(
            snapshot.get("pool_days_threshold") or 7):
        alerts.append({"rule": "pool_days_low", "uid": "",
                       "title": "额度池预计耗尽告警",
                       "body": "按近 7 天趋势，额度池预计 %.1f 天后耗尽"
                               % float(days_to_empty)})
    expiring_ratio = snapshot.get("expiring_ratio_pct")
    if expiring_ratio is not None and float(expiring_ratio) >= float(
            snapshot.get("expiring_ratio_threshold") or 30):
        alerts.append({"rule": "pool_expiring_ratio_high", "uid": "",
                       "title": "临期积分占比告警",
                       "body": "临期积分占额度池 %.1f%%，注意优先消耗"
                               % float(expiring_ratio)})
    pct = snapshot.get("pool_usage_pct")
    if days_to_empty is None and expiring_ratio is None \
            and pct is not None and pct >= float(snapshot.get("pool_usage_threshold") or 85):
        alerts.append({"rule": "pool_pct_high", "uid": "",
                       "title": "额度池使用率告警",
                       "body": "额度池使用率已达 %.1f%%" % pct})
    for uid in snapshot.get("degraded") or []:
        alerts.append({"rule": "account_degraded", "uid": str(uid),
                       "title": "账号劣化",
                       "body": "账号 %s 处于劣化/熔断状态" % str(uid)[:8]})
    # v2.4.0 告警细化：单账号每日预算 / 凭证失效与不可续期 / 任务池上新与活动到期
    for row in snapshot.get("daily_budget") or []:
        used, budget = row.get("used"), row.get("budget")
        if budget and used is not None and float(used) >= float(budget):
            alerts.append({"rule": "daily_budget_exceeded",
                           "uid": str(row.get("uid") or ""),
                           "title": "单账号每日预算已用满",
                           "body": "账号 %s 今日已用 %s 积分，达到每日预算 %s"
                                   % (str(row.get("uid") or "")[:8], used, budget)})
        elif budget and used is not None and float(used) >= 0.8 * float(budget):
            alerts.append({"rule": "daily_budget_near",
                           "uid": str(row.get("uid") or ""),
                           "title": "单账号每日预算接近上限",
                           "body": "账号 %s 今日已用 %s/%s 积分（≥80%%）"
                                   % (str(row.get("uid") or "")[:8], used, budget)})
    for row in snapshot.get("credentials") or []:
        state = row.get("state")
        if state == "invalid":
            alerts.append({"rule": "credential_invalid",
                           "uid": str(row.get("uid") or ""),
                           "title": "凭证已失效",
                           "body": "账号 %s 凭证已失效并退出选号，请重新登录"
                                   % str(row.get("uid") or "")[:8]})
        elif state == "nonrenewable_usable":
            alerts.append({"rule": "credential_nonrenewable",
                           "uid": str(row.get("uid") or ""),
                           "title": "凭证不可续期",
                           "body": "账号 %s 无 refresh token，到期后将退出选号；当前仍可用"
                                   % str(row.get("uid") or "")[:8]})
    for row in snapshot.get("task_new") or []:
        alerts.append({"rule": "task_new", "uid": str(row.get("uid") or ""),
                       "title": "任务池上新",
                       "body": "新任务「%s」（%s）已出现"
                               % (row.get("name") or row.get("task_code"),
                                  row.get("task_code"))})
    for row in snapshot.get("task_expiring") or []:
        alerts.append({"rule": "task_expiring", "uid": str(row.get("uid") or ""),
                       "title": "活动任务将到期",
                       "body": "任务「%s」（%s）将在 %s 天内到期"
                               % (row.get("name") or row.get("task_code"),
                                  row.get("task_code"), row.get("days"))})
    return alerts


def _post_json(url, payload, opener=None, timeout=10):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:
        return getattr(resp, "status", 200)


def _scrub(text, *secrets_):
    out = str(text or "")
    for secret in secrets_:
        if secret:
            out = out.replace(str(secret), "***")
    return out[:200]


def _socks5_post_json(url, payload, proxy, timeout=10):
    """标准库自写 SOCKS5 客户端（urllib ProxyHandler 不支持 socks5，
    项目无第三方依赖，不为此新增依赖）：握手（无认证/用户名密码）→
    CONNECT 目标 → https 时 TLS 包装 → 发 HTTP POST，返回状态码。
    只供 Telegram 告警通道使用。"""
    p = urllib.parse.urlparse(proxy)
    if not p.hostname or not p.port:
        raise ValueError("Telegram 代理地址不完整，需形如 socks5://host:port")
    target = urllib.parse.urlparse(url)
    host = target.hostname or ""
    port = target.port or (443 if target.scheme == "https" else 80)
    sock = socket.create_connection((p.hostname, p.port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        methods = b"\x00\x02" if p.username else b"\x00"
        sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
        head = sock.recv(2)
        if len(head) != 2 or head[0] != 5 or head[1] == 0xFF:
            raise OSError("SOCKS5 代理握手失败")
        if head[1] == 2:
            user = urllib.parse.unquote(p.username or "").encode()
            pw = urllib.parse.unquote(p.password or "").encode()
            sock.sendall(b"\x01" + bytes([len(user)]) + user +
                         bytes([len(pw)]) + pw)
            auth = sock.recv(2)
            if len(auth) != 2 or auth[1] != 0:
                raise OSError("SOCKS5 代理认证失败")
        host_b = host.encode("idna")
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b +
                     port.to_bytes(2, "big"))
        reply = sock.recv(4)
        if len(reply) != 4 or reply[1] != 0:
            raise OSError("SOCKS5 代理 CONNECT 失败（code=%s）"
                          % (reply[1] if len(reply) > 1 else "?"))
        atyp = reply[3]
        if atyp == 1:
            sock.recv(4)
        elif atyp == 3:
            sock.recv(sock.recv(1)[0])
        elif atyp == 4:
            sock.recv(16)
        sock.recv(2)  # bound port
        if target.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(
                sock, server_hostname=host)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        path = target.path or "/"
        if target.query:
            path += "?" + target.query
        req = ("POST %s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\n"
               "Content-Length: %d\r\nConnection: close\r\n\r\n"
               % (path, host, len(data))).encode() + data
        sock.sendall(req)
        status_line = b""
        while b"\r\n" not in status_line and len(status_line) < 8192:
            chunk = sock.recv(1024)
            if not chunk:
                break
            status_line += chunk
        m = re.match(rb"HTTP/\d\.\d (\d{3})", status_line)
        if not m:
            raise OSError("Telegram 响应不可解析")
        status = int(m.group(1))
        if status >= 400:
            raise OSError("Telegram HTTP %d" % status)
        return status
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _telegram_post(bot_token, chat_id, text, proxy="", opener=None, timeout=10):
    """发 Telegram 消息；proxy 只作用于本请求（http/https 走 ProxyHandler，
    socks5/socks5h 走 _socks5_post_json），留空直连。Token 只进 URL 路径，
    异常信息由调用方 _scrub，绝不回显。"""
    url = "https://api.telegram.org/bot%s/sendMessage" % bot_token
    payload = {"chat_id": chat_id, "text": text}
    proxy = str(proxy or "").strip()
    if opener is not None:  # 测试注入 / 调用方自带 opener 时优先
        return _post_json(url, payload, opener=opener, timeout=timeout)
    if not proxy:
        return _post_json(url, payload, timeout=timeout)
    if "://" not in proxy:
        proxy = "http://" + proxy
    scheme = urllib.parse.urlparse(proxy).scheme.lower()
    if scheme in ("http", "https"):
        opener_ = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return _post_json(url, payload, opener=opener_.open, timeout=timeout)
    if scheme in ("socks5", "socks5h"):
        return _socks5_post_json(url, payload, proxy, timeout=timeout)
    raise ValueError("Telegram 代理只支持 http:// 或 socks5:// 地址")


def send_alerts(alerts, webhook_url="", pushplus_token="", opener=None,
                dedupe_s=86400.0, now=None, telegram_bot_token="",
                telegram_chat_id="", telegram_proxy=""):
    """发告警到已配置通道（webhook JSON / PushPlus / Telegram 并列）；
    同 rule+uid 在 dedupe 窗口内不重发。返回逐通道结果 channels，
    错误信息已脱敏（不含任何 token）。"""
    now = time.time() if now is None else now
    sent, skipped = [], []
    channels = {
        "webhook": {"configured": bool(webhook_url), "ok": None, "error": ""},
        "pushplus": {"configured": bool(pushplus_token), "ok": None, "error": ""},
        "telegram": {"configured": bool(telegram_bot_token and telegram_chat_id),
                     "ok": None, "error": ""},
    }

    def note(name, error=""):
        ch = channels[name]
        if error:
            ch["ok"] = False
            ch["error"] = error
        elif ch["ok"] is not False:
            ch["ok"] = True

    for alert in alerts or []:
        key = (alert.get("rule"), alert.get("uid"))
        with _ALERT_LOCK:
            last = _ALERT_SENT.get(key, 0)
            if dedupe_s and now - last < dedupe_s:
                skipped.append(key)
                continue
            _ALERT_SENT[key] = now
        ok = False
        if webhook_url:
            try:
                _post_json(webhook_url, {"title": alert["title"], "body": alert["body"],
                                         "rule": alert["rule"], "uid": alert["uid"]},
                           opener=opener)
                ok = True
                note("webhook")
            except Exception as exc:
                note("webhook", _scrub(exc, pushplus_token, telegram_bot_token))
        if pushplus_token:
            try:
                _post_json("https://www.pushplus.plus/send",
                           {"token": pushplus_token, "title": alert["title"],
                            "content": alert["body"], "template": "txt"},
                           opener=opener)
                ok = True
                note("pushplus")
            except Exception as exc:
                note("pushplus", _scrub(exc, pushplus_token, telegram_bot_token))
        if telegram_bot_token and telegram_chat_id:
            try:
                _telegram_post(telegram_bot_token, telegram_chat_id,
                               "%s\n%s" % (alert["title"], alert["body"]),
                               proxy=telegram_proxy, opener=opener)
                ok = True
                note("telegram")
            except Exception as exc:
                note("telegram", _scrub(exc, telegram_bot_token, pushplus_token))
        (sent if ok else skipped).append(key)
    return {"sent": [list(k) for k in sent], "skipped": [list(k) for k in skipped],
            "channels": channels}


# ------------------------------------------------- 第3批 模型黑名单/付费标注/静态Key
def model_blacklisted(model, patterns):
    model = str(model or "").lower()
    for pat in patterns or []:
        pat = str(pat or "").strip().lower()
        if pat and fnmatch.fnmatch(model, pat):
            return True
    return False


def paid_variant_label(model_id, is_paid, base_exists=False):
    """付费变体标注：-sg/-paid 等付费兄弟或目录标 paid 的模型。"""
    mid = str(model_id or "")
    if is_paid or mid.endswith(("-sg", "-paid", "-pro")):
        return {"paid": True, "label": "付费变体" if base_exists else "付费"}
    return {"paid": False, "label": "免费"}


_STATIC_KEY_RE = re.compile(r"^(ck|pt)_[A-Za-z0-9_\-]{8,}$")


def parse_static_key_import(text):
    """静态 Key 导入补齐：每行一个 ck_/pt_，支持 `key,realm,备注` 与空白分隔，
    去重、跳过注释/空行，返回 (rows, errors)。"""
    rows, errors, seen = [], [], set()
    for lineno, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in re.split(r"[,;\s]+", line) if p.strip()]
        key = parts[0] if parts else ""
        if not _STATIC_KEY_RE.match(key):
            errors.append({"line": lineno, "error": "不是 ck_/pt_ 静态 Key"})
            continue
        if key in seen:
            continue
        seen.add(key)
        realm = ""
        note = ""
        for part in parts[1:]:
            if part.lower() in ("cn", "intl"):
                realm = part.lower()
            else:
                note = (note + " " + part).strip()
        rows.append({"key": key, "realm": realm, "note": note[:64]})
    return rows, errors


# ------------------------------------------------- 第5批 IP黑名单/CSRF/Key期限
def ip_blacklisted(client_ip, patterns):
    if not client_ip:
        return False
    for pat in patterns or []:
        pat = str(pat or "").strip()
        if not pat:
            continue
        try:
            if "/" in pat:
                if ipaddress.ip_address(client_ip) in ipaddress.ip_network(pat, strict=False):
                    return True
            elif pat == client_ip or fnmatch.fnmatch(client_ip, pat):
                return True
        except ValueError:
            if fnmatch.fnmatch(client_ip, pat):
                return True
    return False


def csrf_origin_ok(origin, host):
    """CSRF 核对：带 Origin 时必须与 Host 同源；无 Origin（非浏览器客户端）
    放行——面板本身另有 X-Panel-Token 头校验（自定义头跨站发不出）。"""
    if not origin:
        return True
    m = re.match(r"^https?://([^/]+)", str(origin))
    if not m:
        return False
    return m.group(1).lower() == str(host or "").lower()


def key_expired(entry, now=None):
    exp = (entry or {}).get("expires_at")
    if not exp:
        return False
    now = time.time() if now is None else now
    try:
        return float(exp) <= now
    except (TypeError, ValueError):
        return False


def key_quota_exceeded(entry, used_tokens=0, used_credits=0):
    entry = entry or {}
    token_limit = entry.get("token_limit") or 0
    credit_limit = entry.get("credit_limit") or 0
    if token_limit and used_tokens >= token_limit:
        return "token_limit"
    if credit_limit and used_credits >= credit_limit:
        return "credit_limit"
    return ""


# ------------------------------------------------- 第5批 加密备份 ZIP + 回滚
def _derive_key(password, salt):
    return hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, 120000, 32)


def _xor_stream(data, key, nonce):
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        out.extend(hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest())
        counter += 1
    return bytes(a ^ b for a, b in zip(data, out))


def make_encrypted_backup(files, password):
    """files: {arcname: bytes} -> 加密 ZIP 字节（内层 zip 经口令派生密钥流
    XOR + HMAC 校验；外层 zip 只含 manifest 与密文）。"""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted((files or {}).items()):
            zf.writestr(name, data)
    plain = inner.getvalue()
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(16)
    key = _derive_key(password, salt)
    cipher = _xor_stream(plain, key, nonce)
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).hexdigest()
    manifest = {"format": "wb-plus-backup-v1", "salt": base64.b64encode(salt).decode(),
                "nonce": base64.b64encode(nonce).decode(), "mac": mac,
                "files": sorted((files or {}).keys()), "created_at": time.time()}
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("payload.enc", cipher)
    return outer.getvalue()


def read_encrypted_backup(blob, password):
    """解密并校验；口令错/被篡改抛 ValueError。返回 {arcname: bytes}。"""
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        cipher = zf.read("payload.enc")
    salt = base64.b64decode(manifest["salt"])
    nonce = base64.b64decode(manifest["nonce"])
    key = _derive_key(password, salt)
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, manifest.get("mac") or ""):
        raise ValueError("backup password wrong or payload tampered")
    plain = _xor_stream(cipher, key, nonce)
    out = {}
    with zipfile.ZipFile(io.BytesIO(plain)) as zf:
        for name in zf.namelist():
            if name.startswith("/") or ".." in name.split("/"):
                raise ValueError("unsafe path in backup: %s" % name)
            out[name] = zf.read(name)
    return out


def restore_backup(files, target_dir):
    """回滚：把备份文件写回 target_dir（只允许相对路径），返回写入清单。"""
    written = []
    for name, data in sorted((files or {}).items()):
        if name.startswith("/") or ".." in name.split("/"):
            raise ValueError("unsafe path: %s" % name)
        path = os.path.join(target_dir, name)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".wb-tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        written.append(name)
    return written


# ------------------------------------------------- 第4批 分组批量分页（纯函数）
def paginate(items, page=1, page_size=20, group=None, group_of=None):
    rows = list(items or [])
    if group:
        rows = [r for r in rows if (group_of(r) if group_of else r.get("group")) == group]
    total = len(rows)
    page_size = max(1, min(200, int(page_size or 20)))
    pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(pages, int(page or 1)))
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": total,
            "page": page, "pages": pages, "page_size": page_size}


# ============================================================ v2.4.0 一批
# 思路参考同类项目的公开说明（凭证预刷新/失效区分、Responses 有状态回放、
# 伪流式零内容换号、模型路由表、任务自动全跑、Anthropic 兼容、告警细化），
# 代码独立完成；出处只提原始项目 Sliverkiss/workbuddy2api。

# ------------------------------------------------- 1. 凭证状态区分
def credential_state(is_api_key=False, has_token=True, has_refresh=False,
                     expires_at=0, token_expired=False, now=None,
                     lead_s=6 * 3600):
    """凭证四态（+静态 Key）：

    - ``static_key``：静态 Key，永不过期、不刷新；
    - ``ok``：可用且不在预刷新窗口；
    - ``expiring_refreshable``：进入提前量窗口且有 refresh token，应主动续期；
    - ``nonrenewable_usable``：不可续期（无 refresh token）但 access token
      还没到期——继续留在选号池用到期为止，不提前踢出、不要求重登；
    - ``invalid``：已失效（无 token / 已过期且不可续 / 上游明确判过期），
      退出选号，需重新登录。
    """
    now = time.time() if now is None else now
    if is_api_key:
        return "static_key" if has_token else "invalid"
    if not has_token:
        return "invalid"
    try:
        exp = float(expires_at or 0)
    except (TypeError, ValueError):
        exp = 0.0
    if token_expired and not (exp > now and not has_refresh):
        # 上游已明确判过期；唯一例外是「不可续期但本地时钟还没到期」——
        # 那种 token_expired 多半是旧逻辑在临期刷新失败时误标的，仍可用。
        # 有 refresh token 时 token_expired 是刷新被拒的实证，按失效处理。
        return "invalid"
    if exp and exp <= now:
        return "expiring_refreshable" if has_refresh else "invalid"
    if exp and exp - now <= lead_s:
        return "expiring_refreshable" if has_refresh else "nonrenewable_usable"
    if not has_refresh and exp:
        return "nonrenewable_usable"
    return "ok"


CREDENTIAL_STATE_LABELS = {
    "static_key": "静态 Key",
    "ok": "凭证正常",
    "expiring_refreshable": "临期可续（预刷新）",
    "nonrenewable_usable": "不可续期但可用",
    "invalid": "凭证已失效",
}


# ------------------------------------------------- 2. Responses 有状态回放
class ResponseStateStore:
    """previous_response_id 回放仓：存每轮的 input+output，下一轮拼回。

    内存仓（重启即失，失了走容错：客户端带了完整 input 就照常跑）。
    TTL + 条数上限双封顶，单条序列化超限不存（防大上下文把内存撑爆）。
    """

    def __init__(self, ttl_s=24 * 3600, max_entries=200, max_bytes=2_000_000):
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._rows = {}  # resp_id -> {at, input, output, model}

    def put(self, resp_id, input_items, output_items, model="", now=None):
        if not resp_id:
            return False
        now = time.time() if now is None else now
        row = {"at": now, "input": input_items or [],
               "output": output_items or [], "model": model or ""}
        try:
            if len(json.dumps(row, ensure_ascii=False).encode("utf-8")) > self.max_bytes:
                return False
        except (TypeError, ValueError):
            return False
        with self._lock:
            self._prune(now)
            self._rows[str(resp_id)] = row
            while len(self._rows) > self.max_entries:
                oldest = min(self._rows, key=lambda k: self._rows[k]["at"])
                del self._rows[oldest]
        return True

    def get(self, resp_id, now=None):
        now = time.time() if now is None else now
        with self._lock:
            self._prune(now)
            row = self._rows.get(str(resp_id or ""))
            return dict(row) if row else None

    def _prune(self, now):
        dead = [k for k, v in self._rows.items() if now - v["at"] > self.ttl_s]
        for k in dead:
            del self._rows[k]

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            self._prune(now)
            return {"entries": len(self._rows), "ttl_s": self.ttl_s,
                    "max_entries": self.max_entries}

    def clear(self):
        with self._lock:
            self._rows.clear()


RESPONSES_STATE = ResponseStateStore()


def responses_replay_input(stored, current_input):
    """把存档的 input+output 拼到本轮 input 前面，得到完整历史。

    current_input 可以是 str / list / None；存档 output 里的 reasoning
    项保留（翻译层会折进 assistant 的 reasoning_content）。
    """
    history = []
    if stored:
        history.extend(stored.get("input") or [])
        history.extend(stored.get("output") or [])
    if isinstance(current_input, str):
        cur = [{"type": "message", "role": "user", "content": current_input}] \
            if current_input.strip() else []
    elif isinstance(current_input, list):
        cur = list(current_input)
    else:
        cur = []
    return history + cur


def responses_input_has_content(inp):
    if isinstance(inp, str):
        return bool(inp.strip())
    if isinstance(inp, list):
        return any(isinstance(i, (dict, str)) and i for i in inp)
    return False


# ------------------------------------------------- 3. 伪流式零内容判定
def chunk_has_content(frame):
    """一个 chat 流式帧是否带真实内容（文本/推理/工具调用）。

    只有 role、空 delta、finish_reason、usage 的帧不算内容：伪流式阶段
    这类帧先攒着不发，整流零内容结束/断流时才能丢弃并换号重试，
    客户端一个字节都还没看到。
    """
    if not isinstance(frame, dict):
        return False
    for ch in frame.get("choices") or []:
        if not isinstance(ch, dict):
            continue
        delta = ch.get("delta") or ch.get("message") or {}
        if not isinstance(delta, dict):
            continue
        if delta.get("content") or delta.get("reasoning_content") \
                or delta.get("reasoning") or delta.get("tool_calls") \
                or delta.get("function_call") or delta.get("refusal"):
            return True
    return False


# ------------------------------------------------- 4. 模型路由表
def parse_model_routes(raw):
    """解析模型路由表 -> {裸名小写: [{realm, model}, ...]}（候选有序）。

    接受三种写法：
    - 文本：每行 ``裸名 -> cn:model-a, intl:model-b``（-> / = / : 分隔，
      候选逗号分隔，可带 cn:/intl: 钉域前缀，不带则跟随请求出口）；
    - dict：``{裸名: "cn:model-a,model-b"}`` 或 ``{裸名: [候选...]}``；
    - list：``[{"from": 裸名, "to": [候选...]}]``。
    坏行跳过不报错（手编配置不该把请求打成 500）。
    """
    pairs = []
    if isinstance(raw, str):
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            for sep in ("->", "=>", "="):
                if sep in line:
                    name, _, rest = line.partition(sep)
                    pairs.append((name, rest))
                    break
            else:
                # 「裸名: 候选」但候选本身带 cn: 前缀，只认第一个冒号后有空格
                m = re.match(r"^([^:\s]+)\s*:\s+(.+)$", line)
                if m:
                    pairs.append((m.group(1), m.group(2)))
    elif isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                pairs.append((item.get("from") or item.get("name") or "",
                              item.get("to") or item.get("targets") or ""))
    out = {}
    for name, targets in pairs:
        bare = str(name or "").strip().lower()
        if not bare:
            continue
        if isinstance(targets, (list, tuple)):
            cands = [str(t).strip() for t in targets]
        else:
            cands = [t.strip() for t in str(targets or "").replace(";", ",").split(",")]
        rows = []
        for cand in cands:
            if not cand:
                continue
            realm = ""
            model = cand
            head, sep, tail = cand.partition(":")
            if sep and head.strip().lower() in ("cn", "intl") and tail.strip():
                realm = head.strip().lower()
                model = tail.strip()
            if model and not any(r["model"] == model and r["realm"] == realm
                                 for r in rows):
                rows.append({"realm": realm, "model": model})
        if rows:
            out[bare] = rows
    return out


def model_route_candidates(model, routes):
    """裸名命中的候选清单；未命中返回 []（走原有单模型路径）。"""
    if not model or not routes:
        return []
    return list(routes.get(str(model).strip().lower()) or [])


# ------------------------------------------------- 5. 任务池上新/活动到期
def _task_end_epoch(task):
    for key in ("end_time", "endTime", "expire_time", "expireTime",
                "deadline", "activity_end", "valid_until", "validUntil"):
        raw = task.get(key)
        if raw in (None, ""):
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            try:
                val = time.mktime(time.strptime(str(raw)[:19], "%Y-%m-%d %H:%M:%S"))
            except (TypeError, ValueError, OverflowError):
                continue
        if val > 1e11:  # 毫秒
            val /= 1000.0
        if val > 0:
            return val
    return 0.0


def task_pool_changes(prev_codes, tasks, now=None, expiry_days=3):
    """对比已知任务码集合：新出现的任务 + 将在 expiry_days 内到期的活动。

    prev_codes 为 None 表示首次观察（只建基线，不报上新，免得首跑刷屏）。
    返回 {new:[{task_code,name}], expiring:[{task_code,name,days}],
          codes:[当前全部任务码]}。
    """
    now = time.time() if now is None else now
    rows = [t for t in (tasks or []) if isinstance(t, dict) and t.get("task_code")]
    codes = sorted({str(t["task_code"]) for t in rows})
    new = []
    if prev_codes is not None:
        known = {str(c) for c in prev_codes}
        for t in rows:
            if str(t["task_code"]) not in known:
                new.append({"task_code": str(t["task_code"]),
                            "name": str(t.get("name") or t.get("title")
                                        or t["task_code"])})
    expiring = []
    for t in rows:
        if str(t.get("status") or "") == "claimed":
            continue
        end = _task_end_epoch(t)
        if end and now < end <= now + expiry_days * 86400:
            expiring.append({"task_code": str(t["task_code"]),
                             "name": str(t.get("name") or t.get("title")
                                         or t["task_code"]),
                             "days": round((end - now) / 86400.0, 1)})
    return {"new": new, "expiring": expiring, "codes": codes}


# ------------------------------------------------- 6. Anthropic models.list 形状
def anthropic_models_list(entries, limit=None, after_id=None, before_id=None):
    """Anthropic GET /v1/models 形状：{data:[{type,id,display_name,
    created_at}], has_more, first_id, last_id}，支持 limit/after_id/before_id
    分页。entries: [(model_id, meta_dict)] 或 [model_id]。"""
    rows = []
    for entry in entries or []:
        if isinstance(entry, (list, tuple)):
            mid, meta = entry[0], (entry[1] if len(entry) > 1 else {}) or {}
        elif isinstance(entry, dict):
            mid, meta = entry.get("id") or "", entry
        else:
            mid, meta = entry, {}
        mid = str(mid or "").strip()
        if not mid:
            continue
        created = meta.get("created_at") or meta.get("createdAt") or ""
        if isinstance(created, (int, float)) and created:
            created = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                    time.gmtime(created / 1000.0
                                                if created > 1e11 else created))
        rows.append({"type": "model", "id": mid,
                     "display_name": str(meta.get("display_name")
                                         or meta.get("name") or mid),
                     "created_at": str(created or "2025-01-01T00:00:00Z")})
    if after_id:
        idx = next((i for i, r in enumerate(rows) if r["id"] == after_id), None)
        if idx is not None:
            rows = rows[idx + 1:]
    if before_id:
        idx = next((i for i, r in enumerate(rows) if r["id"] == before_id), None)
        if idx is not None:
            rows = rows[:idx]
    has_more = False
    try:
        lim = int(limit) if limit else 0
    except (TypeError, ValueError):
        lim = 0
    if lim > 0 and len(rows) > lim:
        rows = rows[:lim]
        has_more = True
    return {"data": rows, "has_more": has_more,
            "first_id": rows[0]["id"] if rows else None,
            "last_id": rows[-1]["id"] if rows else None}
