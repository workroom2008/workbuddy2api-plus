"""wb_scheduler.py —— 后台定时调度器 (Scheduler)

负责常驻后台自动执行：
1. Token 保活 (Keepalive)：定期检查 Token 剩余寿命，低于提前量自动调用 Refresh Token
   （提前量默认 48 小时，可用 WB_KEEPALIVE_LEAD_HOURS 调整）。
2. 每日签到 (Daily Checkin)：每日定时为所有国内版账号自动签到领积分。
3. 对话活跃上报 (Activity Report)：每日定时为国内版账号上报轻量会话事件，点亮连登与热力墙。
4. 猫猫旅行与日常结算 (Cat Travel & Welfare)：自动派出猫猫旅行或领取归来奖励。
5. 状态持久化与看板展示：暴露状态、执行记录、支持手动立即触发与开关切换。
"""
import os
import threading
import time
import random
import wb_tasks
import wb_welfare
import wb_plus
import wb_quota_scan
import wb_settings
from wb_tasks import do_cat_travel

#: 网页活跃时段到期后还能补多久（分钟）。两个时段相隔 12 小时，所以 12 小时既覆盖
#: 「巡检被占住 / 进程重启 / 漏了一次 tick」，又不会把昨天没跑的时段补到今天。
DAILY_CHAT_SLOT_GRACE_MINUTES = 720
#: 批次截止的余量（秒）：每个账号有自己的预算，批次再给一份等待/收尾的余量。
DAILY_CHAT_BATCH_SLACK = 60
#: 被放弃的工作线程最多留这么多条。它们通常几十秒内自己结束（每一轮的网络调用
#: 都有 20~30 秒超时），留上限是为了「上游一直滴数据 / DNS 卡住」这种病态情况：
#: 到了上限就不再开新的工作线程，宁可这一轮跳过账号，也不让线程无限堆。
DAILY_CHAT_ABANDONED_MAX = 8


def _proxy_module():
    """返回**正在运行的那一份** wb_proxy。

    网关以 `python[w] wb_proxy.py` 启动时，主模块名为 `__main__`；模块里裸写
    `import wb_proxy` 会再加载一份副本，副本的 LOG_STORE 是 None、区域暂停状态
    也是另一份。调度器写的每条日志都会掉进黑洞，巡检看到的 `hold` 恒为 0。
    """
    import sys
    main = sys.modules.get("__main__")
    if main is not None and hasattr(main, "add_log_entry") and hasattr(main, "LOG_BUFFER"):
        return main
    cached = sys.modules.get("wb_proxy")
    if cached is not None:
        return cached
    import wb_proxy as module
    return module
# Token 保活的提前量：距离到期多久就该续。
#
# 这个值必须大于巡检间隔，否则到期时刻落在两次巡检之间时，只能等到过期之后
# 才发现（保活变成「过期后补救」）。巡检默认每天 22:00 一次（keepalive_hours
# 只有 [22]），间隔 24 小时；旧代码写死 7200 秒（2 小时），于是只有到期时刻
# 恰好落在 20:00~22:00 的账号能提前续上，其余 ~92% 的到期时刻都要先在过期
# 状态下待 0~24 小时，期间所有上游请求都是 401。
KEEPALIVE_LEAD_DEFAULT_HOURS = 48.0
KEEPALIVE_LEAD_MIN_HOURS = 1.0
KEEPALIVE_LEAD_MAX_HOURS = 24.0 * 30


def keepalive_lead_seconds():
    """返回 Token 保活提前量（秒）。非法或越界的 WB_KEEPALIVE_LEAD_HOURS 回落默认值。"""
    raw = os.environ.get("WB_KEEPALIVE_LEAD_HOURS")
    if raw is None or not str(raw).strip():
        return KEEPALIVE_LEAD_DEFAULT_HOURS * 3600
    try:
        hours = float(str(raw).strip())
    except (TypeError, ValueError):
        return KEEPALIVE_LEAD_DEFAULT_HOURS * 3600
    if not (KEEPALIVE_LEAD_MIN_HOURS <= hours <= KEEPALIVE_LEAD_MAX_HOURS):
        return KEEPALIVE_LEAD_DEFAULT_HOURS * 3600
    return hours * 3600


def keepalive_due(expires_at, now=None, lead=None):
    """Token 是否该续期。

    expires_at <= 0 表示拿不到到期时间（opaque token，或上游回执里没有
    expiresAt），此时无法判断剩余寿命，按「该续」处理 —— 这正是保活的意义。
    旧代码写成 `if exp and ...`，这类账号因此永远不会被续期。
    """
    if lead is None:
        lead = keepalive_lead_seconds()
    if now is None:
        now = time.time()
    try:
        exp = float(expires_at or 0)
    except (TypeError, ValueError):
        exp = 0.0
    if exp <= 0:
        return True
    return (exp - now) < lead


def plan_stagger_offsets(count, cfg, rng=None):
    """Per-account start offsets (seconds) for one automation batch.

    Gaps are uniform in [min_gap_s, max_gap_s]; if their sum would exceed
    the window they are scaled down proportionally so the last account
    still starts inside the window (same-day completion). The first
    account also gets a random start offset within the leftover window
    (capped at 5 minutes) so batches do not begin on the exact hour.
    Disabled jitter returns all zeros (legacy behaviour).
    """
    rng = rng or random
    if count <= 0:
        return []
    if not cfg or not cfg.get("enabled"):
        return [0.0] * count
    lo = max(0.0, float(cfg.get("min_gap_s", 20)))
    hi = max(lo, float(cfg.get("max_gap_s", 90)))
    window = max(60.0, float(cfg.get("window_minutes", 30)) * 60.0)
    gaps = [rng.uniform(lo, hi) for _ in range(count - 1)]
    total = sum(gaps)
    if total > window and total > 0:
        gaps = [g * window / total for g in gaps]
        total = window
    first = rng.uniform(0.0, min(300.0, max(0.0, window - total)))
    offsets = [first]
    for gap in gaps:
        offsets.append(offsets[-1] + gap)
    return offsets


def shuffled_accounts(accounts, cfg, rng=None):
    """Random account order when jitter is on; original order when off."""
    rng = rng or random
    out = list(accounts)
    if cfg and cfg.get("enabled") and len(out) > 1:
        rng.shuffle(out)
    return out


class Scheduler:
    def __init__(self, pool):
        self.pool = pool
        # 默认排程对齐 Sliverkiss/workbuddy2api (CST 24小时制)；实际值从
        # settings.json 的 schedule 段读取，缺省 / 非法回落这些默认值。
        self.checkin_hours = [9, 21]     # 每日 09:00、21:00 签到
        self.travel_hours = [9, 21]      # 每日 09:00 派出、21:00 领奖闭环
        self.keepalive_hours = [22]      # 每日 22:00 集中 Token 保活检查
        self.cat_hours = [1]             # 每日 01:00 夜猫子专属任务
        # 网页活跃（国际版每日活跃）的独立时段，HH:MM；空 = 当天随机抽两个。
        self.daily_chat_times = []
        # 生效时段是不是「今天随机抽的两个」（面板没填时段时的默认行为）。
        self.daily_chat_random_slots = True
        # 今日已触发的网页活跃时段，防 30 秒轮询重复触发；重启后清空，
        # 账号级 can_daily_chat() 仍会挡住当天已完成的账号。
        self._daily_chat_done = {}
        # 正在跑的网页活跃：uid8 -> {uid, started, budget}。面板要能看见「现在
        # 卡在哪个账号、还剩多少预算」，否则一次卡死只能是黑盒。
        self._daily_chat_live = {}
        # 被放弃的工作线程（卡在网络上、到点不再等它）。它们通常几十秒内自己结束，
        # 但「上游一直滴数据」这种病态情况会拖很久——留个上限，别让线程无限堆。
        self._daily_chat_abandoned = []
        # 启动后第一次巡检要补跑当天还没活跃的国际版账号：进程在时段内停过
        # （或调度线程被卡住）时，旧实现只能等下一个时段，最多再等 12 小时。
        self._catchup_pending = True
        # 每日活跃总开关关闭的提示每次关闭只打一条日志，避免每个时段刷屏。
        self._daily_activity_notice = False
        self.all_hours = sorted(list(set(self.checkin_hours + self.travel_hours + self.keepalive_hours + self.cat_hours)))
        self.enabled = True
        self._stop_event = threading.Event()
        self._thread = None
        self._probe_thread = None
        self._scan_thread = None
        self.last_run_time = None
        self.next_run_time = None
        self.logs = []
        # Guards against overlapping runs: trigger_now() spawns a thread per
        # click, and a manual trigger can also land on top of the hourly job.
        self._run_lock = threading.Lock()
        # The daily-activity batch can log from several workers at once.
        self._log_lock = threading.Lock()
        self._reload_schedule()
        self._calc_next_fire()
        # Surface task-level failures (dead endpoints, upstream shape changes)
        # in the same log the panel shows.
        wb_tasks.set_logger(self.log)

    def log(self, msg, tag=None):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{ts}] {msg}"
        with self._log_lock:
            self.logs.append(entry)
            if len(self.logs) > 60:
                self.logs = self.logs[-60:]
        try:
            proxy = _proxy_module()
            # 任务/打卡/旅行类条目同时进入 tasks 模块日志，方便分类查看
            effective_tag = tag
            if not effective_tag:
                lower = str(msg).lower()
                if any(k in lower for k in ("签到", "打卡", "活跃", "猫猫", "连登", "夜猫", "抽奖", "兑换")):
                    effective_tag = "tasks"
                else:
                    effective_tag = "scheduler"
            proxy.add_log_entry(f"[调度器] {msg}", tag=effective_tag)
        except Exception:
            pass

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self.log("后台定时调度器已启动")

    def stop(self):
        self._stop_event.set()
        self.log("后台定时调度器已暂停")

    def _run_loop(self):
        # 启动后先休眠 10 秒等待主服务就绪，然后执行初次检查
        time.sleep(10)
        try:
            self._execute_cycle("启动初次初始化巡检")
        except Exception as exc:
            self.log(f"初次巡检异常: {exc}")
        # 进程停过一段时间的话，重置时刻可能已经过去：启动就补一次窗口探针，
        # 把新一轮窗口的起点尽量抢回来。
        self._run_window_probes()

        while not self._stop_event.is_set():
            self._reload_schedule()
            self._calc_next_fire()
            # 每 30 秒检查一次当前整点
            now = time.localtime()
            cur_hour = now.tm_hour
            cur_min = now.tm_min
            if self.enabled:
                # 网页活跃的独立时段是分钟级：先于整点检查，避免整点那次
                # sleep(65) 把同一分钟的时段跨过去。
                due_slot = self._due_daily_chat_slot(now)
                if due_slot:
                    reason = f"网页活跃定时命中 ({due_slot})"
                    try:
                        self._execute_cycle(reason, daily_chat_only=True)
                    except Exception as exc:
                        self.log(f"网页活跃排程执行异常: {exc}")
                    time.sleep(35)
                # 到达设定的整点前 1 分钟内触发
                if cur_min == 0 and cur_hour in self.all_hours:
                    reason = f"整点排程命中 ({cur_hour}:00)"
                    try:
                        self._execute_cycle(reason)
                    except Exception as exc:
                        self.log(f"排程执行异常: {exc}")
                    time.sleep(65) # 避开当前这一分钟重复触发
            # 模型额度窗口探针：不受 enabled 影响。窗口是按首次请求起算的，
            # 到点没人请求就不会开始新一轮，这件事跟签到/保活开关无关。
            self._run_window_probes()
            # 模型额度定时主动查询：同样不受 enabled 影响——它是「哪些配额线
            # 已经打满」的唯一主动信息源，跟签到/保活不是一回事。
            self._run_quota_scans()
            self._stop_event.wait(self._next_wait())

    def _run_window_probes(self):
        """在独立线程里执行到点的窗口探针。

        一次探针最长可能等上游几十秒，跑在巡检循环里会把整点排程的节奏带偏；
        wb_window_probe 自带防重入锁，重叠启动是无害的。
        """
        if self._probe_thread and self._probe_thread.is_alive():
            return
        self._probe_thread = threading.Thread(target=self._probe_worker, daemon=True)
        self._probe_thread.start()

    def _probe_worker(self):
        try:
            import wb_window_probe
            wb_window_probe.run_due(self.pool, self.log)
        except Exception as exc:
            self.log(f"窗口探针异常: {exc}")

    def _run_quota_scans(self):
        """到点的模型额度主动查询，同样跑在独立线程里。

        一次查询要等上游几十秒，塞进巡检循环会把整点排程的节奏带偏；
        wb_quota_scan 自带防重入锁，重叠启动是无害的。
        """
        if self._scan_thread and self._scan_thread.is_alive():
            return
        self._scan_thread = threading.Thread(target=self._scan_worker, daemon=True)
        self._scan_thread.start()

    def _scan_worker(self):
        try:
            import wb_quota_scan
            wb_quota_scan.run_due(self.pool, self.log)
        except Exception as exc:
            self.log(f"额度查询异常: {exc}")

    def _next_wait(self):
        """下一轮巡检的等待时间：常规 30 秒，有窗口即将到点时提前醒来。

        探针的价值在于「到点立刻发」——晚一个巡检周期，新一轮窗口的起点就
        往后推 30 秒，所以这里按最近的窗口到期时间收敛等待。
        """
        wait = 30.0
        try:
            import wb_window_probe
            accounts_dir = getattr(self.pool, "dir", "") or ""
            secs = wb_window_probe.seconds_until_due(accounts_dir)
            if secs is not None:
                wait = min(wait, max(1.0, secs))
        except Exception:
            pass
        return wait

    def _due_daily_chat_slot(self, now=None):
        """The HH:MM web-activity slot due right now, or "" when none is.

        按**到期窗口**判定，不是精确到分。巡检循环 30 秒醒一次，但一轮巡检可能
        占住好几分钟（旧实现里甚至几小时），而 `HH:MM == now` 的精确匹配会让这个
        时段当天直接漏掉 —— 日志里一个字都没有，面板上就是「今天没跑」。现在只要
        「到点了、今天这个时段还没跑过、且没超过补跑窗口」就命中，所以重启、卡顿、
        漏 tick 都能补上。

        每个时段一天只返回一次；账号级 can_daily_chat() 仍然挡住当天已完成的账号。
        """
        if not self.daily_chat_times:
            return ""
        now = time.localtime() if now is None else now
        current = now.tm_hour * 60 + now.tm_min
        day = time.strftime("%Y-%m-%d", now)
        done = self._daily_chat_done.setdefault(day, set())
        for slot in self.daily_chat_times:
            if slot in done:
                continue
            try:
                hour, minute = [int(part) for part in str(slot).split(":")]
            except (TypeError, ValueError):
                continue
            target = hour * 60 + minute
            if current < target:
                continue
            if current - target > DAILY_CHAT_SLOT_GRACE_MINUTES:
                continue
            done.add(slot)
            # The map is a same-day guard, not history.
            for other in list(self._daily_chat_done):
                if other != day:
                    self._daily_chat_done.pop(other, None)
            return slot
        return ""

    def _reload_schedule(self):
        """Re-read the configurable hours; keep the current grid on failure.

        wb_settings.load() is cached by (path, mtime, size), so calling this
        every loop tick is a stat, not a parse. A changed grid recomputes the
        next fire time immediately, which is what makes an edit take effect
        without restarting the gateway.
        """
        directory = getattr(self.pool, "dir", "") or ""
        if not directory:
            return False
        try:
            hours = wb_settings.schedule_hours(directory)
        except Exception:
            return False
        try:
            # 生效时段 = 面板填的时段；留空时是「今天随机抽的两个、相隔 12 小时」。
            # 随机值当日只抽一次并落盘（见 wb_settings.daily_chat_random_times），
            # 所以这里每 30 秒重读不会让时段漂移。
            times = wb_settings.daily_chat_effective_times(directory)
        except Exception:
            times = list(self.daily_chat_times)
        try:
            self.daily_chat_random_slots = not bool(
                wb_settings.daily_chat_times(directory))
        except Exception:
            pass
        changed = (hours["checkin"] != self.checkin_hours
                   or hours["travel"] != self.travel_hours
                   or hours["keepalive"] != self.keepalive_hours
                   or hours["cat"] != self.cat_hours
                   or times != self.daily_chat_times)
        self.checkin_hours = hours["checkin"]
        self.travel_hours = hours["travel"]
        self.keepalive_hours = hours["keepalive"]
        self.cat_hours = hours["cat"]
        self.daily_chat_times = times
        self.all_hours = sorted(set(self.checkin_hours + self.travel_hours
                                    + self.keepalive_hours + self.cat_hours))
        if changed:
            self._calc_next_fire()
        return changed

    def _calc_next_fire(self):
        now = time.localtime()
        cur_h = now.tm_hour
        next_h = None
        for h in self.all_hours:
            if h > cur_h or (h == cur_h and now.tm_min == 0 and now.tm_sec < 10):
                next_h = h
                break
        if next_h is not None:
            # 今天
            t_struct = time.struct_time((now.tm_year, now.tm_mon, now.tm_mday, next_h, 0, 0, 0, 0, -1))
        else:
            # 明天第一个小时
            t_tomorrow = time.time() + 86400
            now_tom = time.localtime(t_tomorrow)
            first_h = self.all_hours[0]
            t_struct = time.struct_time((now_tom.tm_year, now_tom.tm_mon, now_tom.tm_mday, first_h, 0, 0, 0, 0, -1))
        self.next_run_time = time.strftime("%Y-%m-%d %H:%M:%S", t_struct)

    def trigger_now(self):
        """手动立即触发一次调度检查。"""
        if self._run_lock.locked():
            return {"ok": False, "msg": "已有巡检正在执行，请稍候再试"}
        threading.Thread(target=self._execute_cycle,
                         args=("手动立即触发", True), daemon=True).start()
        return {"ok": True, "msg": "已触发后台调度执行"}

    def _execute_cycle(self, trigger_reason="周期巡检", force=False,
                       daily_chat_only=False):
        if not self._run_lock.acquire(blocking=False):
            self.log(f"跳过本次巡检 ({trigger_reason})：上一轮仍在执行")
            return
        try:
            self._run_cycle(trigger_reason, force, daily_chat_only)
        finally:
            self._run_lock.release()

    def _run_cycle(self, trigger_reason="周期巡检", force=False,
                   daily_chat_only=False):
        self.last_run_time = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log(f"开始执行任务 ({trigger_reason})...")

        refreshed_count = 0
        checkin_count = 0
        report_count = 0
        travel_count = 0
        daily_chat_count = 0
        daily_chat_targets = []
        growth_count = 0
        task_new_alerts, task_expiring_alerts = [], []
        cycle_hour = time.localtime().tm_hour
        run_checkin = (not daily_chat_only
                       and (force or cycle_hour in self.checkin_hours))
        run_travel = (not daily_chat_only
                      and (force or cycle_hour in self.travel_hours))
        run_keepalive = (not daily_chat_only
                         and (force or cycle_hour in self.keepalive_hours))
        run_cat = (not daily_chat_only
                   and (force or cycle_hour in self.cat_hours))
        if not self.pool:
            self.log("账号池不可用，跳过本次巡检")
            return
        accounts = list(self.pool.accounts)
        if not accounts:
            self.log("暂无可用的活跃账号，跳过本次巡检")
            return
        # 时段永远存在（面板留空时是「今天随机抽的两个」），所以国际版活跃只按
        # 时段触发；启动后的第一次巡检额外补跑一次当天还没活跃的账号。
        # 总开关（settings.daily_activity，缺省开）：显式关掉时排程不再跑国际版
        # 每日活跃——时段命中、「立即巡检保活」(force) 与启动补跑都跳过；启动补跑
        # 留到开关重新打开后再消费。面板上的单账号 / 批量手动打卡是显式操作，不受影响。
        activity_on = self._daily_activity_on()
        catchup = self._consume_startup_catchup() if activity_on else False
        run_daily_chat = activity_on and (
            force or daily_chat_only or catchup
            or (not self.daily_chat_times and run_checkin))
        if not activity_on:
            if not self._daily_activity_notice:
                self._daily_activity_notice = True
                self.log("国际版每日活跃已在设置中关闭（daily_activity=false），本轮跳过")
        else:
            self._daily_activity_notice = False

        # 随机错峰：顺序打乱 + 每账号随机起始偏移，整批收在窗口内，
        # 避免所有账号整点同刻签到/领奖的批量特征。手动 force 触发
        # 不做起始偏移（操作者等着看结果），但仍打乱顺序并保留间隔。
        jitter_cfg = self._jitter_cfg()
        ordered = shuffled_accounts(accounts, jitter_cfg)
        offsets = plan_stagger_offsets(len(ordered), jitter_cfg)
        if force and offsets:
            base = offsets[0]
            offsets = [o - base for o in offsets]
        if jitter_cfg.get("enabled") and len(ordered) > 1:
            self.log("随机错峰已启用：%d 个账号打乱顺序，间隔 %d~%d 秒，"
                     "整批窗口 %d 分钟" % (
                         len(ordered), jitter_cfg["min_gap_s"],
                         jitter_cfg["max_gap_s"], jitter_cfg["window_minutes"]))
        cycle_started = time.monotonic()
        for idx, acc in enumerate(ordered):
            if idx < len(offsets):
                wait = cycle_started + offsets[idx] - time.monotonic()
                if wait > 0:
                    self._stagger_sleep(wait)
            uid8 = acc.uid[:8] if acc.uid else "?"
            # 上游账号级风控限制（403 / code 11140）中的账号一律跳过：无人值守
            # 的巡检/打卡再去「试探」一次，只会让同一台设备上的其他账号连坐。
            # 限制期限是持久化的（wb_accounts.note_restricted），重启后仍然有效。
            if getattr(acc, "restricted_until", 0.0) > time.time():
                self.log(f"跳过受限账号 [{uid8}]：上游风控限制剩余 "
                         f"{int(acc.restricted_until - time.time())}s")
                continue
            # 区域级连坐暂停期间（同一窗口内多个账号被限制）整轮都不碰上游。
            try:
                hold = _proxy_module().restriction_hold_remaining(acc.realm)
            except Exception:
                hold = 0.0
            if hold > 0:
                self.log(f"跳过 [{uid8}]：{acc.realm} 区域风控暂停剩余 {int(hold)}s")
                continue
            # Task participation is a separate switch from API dispatch: a
            # disabled account can still run check-in / growth / travel /
            # daily activity (issue #521). Keepalive below stays on for every
            # account - it only keeps the credential fresh.
            task_active = acc.task_active()
            # v2.5.1 新号预热后置：预热期内调度奖励类任务整段跳过
            # （保活刷新在上面照常），手动操作不受此闸门。
            _tnb = getattr(acc, "tasks_not_before", 0)
            if task_active and isinstance(_tnb, (int, float)) and _tnb > time.time():
                task_active = False
            rewards_ran = False
            # 1. 检查 Token 剩余寿命（低于提前量就刷新保活）
            if run_keepalive:
                exp = acc.expires_at or 0
                if keepalive_due(exp):
                    if exp:
                        left = int(exp - time.time())
                        detail = f"剩余 {left}s" if left > 0 else f"已过期 {-left}s"
                    else:
                        detail = "到期时间未知"
                    self.log(f"账号 [{uid8}] Token {detail}，执行主动保活刷新...")
                    if acc.refresh():
                        refreshed_count += 1
                        self.log(f"✓ 账号 [{uid8}] Token 自动保活刷新成功")
                    else:
                        self.log(f"! 账号 [{uid8}] Token 保活刷新失败: {acc.last_error}")

            # 2. 如果是国内版账号，检查每日签到与猫猫旅行
            if acc.realm == "cn" and task_active:
                if run_checkin:
                    if acc.can_checkin():
                        self.log(f"检测到国内版账号 [{uid8}] 今日尚未签到，执行自动签到...")
                        res = acc.checkin(trigger="scheduler")
                        if res.get("ok"):
                            checkin_count += 1
                            # 签到包要刷一次积分才进快照；刷新成功即推进
                            # 福利台账（fetch_credits 内钩子），今日新增
                            # 不等面板打开。刷失败不影响签到结论。
                            try:
                                acc.fetch_credits()
                            except Exception:
                                pass
                            self.log(f"✓ 账号 [{uid8}] 自动签到成功: {res.get('msg')}")
                        else:
                            self.log(f"! 账号 [{uid8}] 自动签到未成功: {res.get('error') or res.get('msg')}")
                        time.sleep(1.0)

                    if acc.can_report_activity():
                        self.log(f"检测到国内版账号 [{uid8}] 今日尚未活跃上报，执行对话活跃上报...")
                        res = acc.report_activity()
                        if res.get("ok"):
                            report_count += 1
                            self.log(f"✓ 账号 [{uid8}] {res.get('msg')}")
                        else:
                            self.log(f"! 账号 [{uid8}] 对话活跃上报失败: {res.get('error') or res.get('msg')}")
                        time.sleep(1.0)

                    # v2.4.0 任务自动全跑：成长 + 小程序每日自动（Plus 中心
                    # tasks_auto_daily 开关，默认开；按天闸门，一天一次）。
                    try:
                        _plus_cfg = wb_settings.plus_config(
                            getattr(self.pool, "dir", "") or "")
                    except Exception:
                        _plus_cfg = {}
                    if (_plus_cfg.get("tasks_auto_daily") is not False
                            and getattr(acc, "can_growth_tasks", lambda: False)()):
                        self.log(f"账号 [{uid8}] 执行成长/小程序任务自动全跑...")
                        try:
                            gres = wb_tasks.run_growth_tasks(acc, gap=1.0)
                        except Exception as exc:
                            gres = {"ok": False, "logs": [str(exc)]}
                        for _line in (gres.get("logs") or [])[-6:]:
                            self.log(f"★ 账号 [{uid8}] {_line}")
                        if gres.get("ok"):
                            growth_count += 1
                            acc.last_growth_tasks = time.strftime(
                                "%Y-%m-%d %H:%M:%S")
                            try:
                                if acc.path:
                                    import os as _os
                                    acc.save(_os.path.dirname(acc.path))
                            except Exception:
                                pass
                        _chg = gres.get("task_changes") or {}
                        for _row in _chg.get("new") or []:
                            task_new_alerts.append(dict(_row, uid=acc.uid))
                        for _row in _chg.get("expiring") or []:
                            task_expiring_alerts.append(dict(_row, uid=acc.uid))
                        try:
                            _dir = getattr(self.pool, "dir", "") or ""
                            if _dir:
                                wb_plus.record_receipt(
                                    _dir, "growth_auto", uid=acc.uid,
                                    ok=bool(gres.get("ok")),
                                    detail="成长/小程序自动全跑",
                                    credit=gres.get("earned_credit") or 0)
                        except Exception:
                            pass
                        time.sleep(1.0)

                if run_travel:
                    # 检查猫猫旅行与 Buddy 盲盒
                    tr = do_cat_travel(acc)
                    if tr.get("action") == "claim":
                        travel_count += 1
                        self.log(f"🐱 账号 [{uid8}] 猫猫日常处理: {tr.get('msg')}")
                        time.sleep(1.0)
                        bo = wb_tasks.do_buddy_open(acc)
                        if bo.get("action") == "open":
                            self.log(f"🎁 账号 [{uid8}] {bo.get('msg')}")
                            time.sleep(1.0)
                        tr2 = do_cat_travel(acc)
                        if tr2.get("action") == "depart":
                            self.log(f"🐱 账号 [{uid8}] 猫猫日常处理: {tr2.get('msg')}")
                    elif tr.get("action") == "depart":
                        travel_count += 1
                        self.log(f"🐱 账号 [{uid8}] 猫猫日常处理: {tr.get('msg')}")
                    else:
                        bo = wb_tasks.do_buddy_open(acc)
                        if bo.get("action") == "open":
                            self.log(f"🎁 账号 [{uid8}] {bo.get('msg')}")
                            time.sleep(1.0)
                    time.sleep(1.0)

                    # 连登管家闭环（补签保连登 -> 礼包/补偿 -> 连登兑换 -> 自动抽奖）
                    bonus = wb_tasks.run_streak_bonus(acc)
                    if bonus.get("logs"):
                        for l in bonus["logs"]:
                            self.log(f"★ 账号 [{uid8}] {l}")
                        time.sleep(1.0)

                if run_cat:
                    # 01:00 夜猫子专属任务: black_cat 只在 23:00-08:00 上报计数,
                    # 之前这个整点只是空转通用巡检, 从未真正上报过夜猫事件。
                    night = wb_tasks.run_night_growth(acc)
                    for line in night.get("logs", []):
                        self.log(f"🌙 {line}")
                    time.sleep(1.0)

            # 3. 如果是国际版账号，检查每日活跃对话 (送 30/50 积分福利)
            if acc.realm == "intl" and task_active and run_daily_chat:
                if acc.can_daily_chat():
                    daily_chat_targets.append(acc)

        # v2.5.1 吊销探测：每轮至多探一个到期账号（天然错峰、轻量），
        # 间隔按设置（默认 6 小时/号）；只认明确吊销信号才停用。
        try:
            _safety = wb_settings.safety_config(
                getattr(self.pool, "dir", "") or "")
        except Exception:
            _safety = {}
        if _safety.get("revocation_probe_enabled", True):
            _interval = max(1, int(_safety.get(
                "revocation_probe_interval_hours", 6))) * 3600
            _now = time.time()
            for _acc in ordered:
                if getattr(_acc, "is_api_key", False) or not getattr(_acc, "access_token", ""):
                    continue
                if _now - getattr(_acc, "_last_revocation_probe", 0) < _interval:
                    continue
                _acc._last_revocation_probe = _now
                try:
                    _res = _acc.revocation_probe()
                except Exception:
                    _res = "unknown"
                if _res == "revoked":
                    self.log("吊销探测：账号 [%s] 凭证已失效，已停用"
                             % (_acc.uid[:8] if _acc.uid else "?"))
                break

        if daily_chat_targets:
            daily_chat_count = self._run_daily_chat_batch(daily_chat_targets)

        # 调度周期结束推进福利台账：全池快照齐全时可建基线，缺快照
        # 自动降级为局部登记。签到/成长/旅行领奖的新包当轮落盘。
        try:
            _directory = getattr(self.pool, "dir", "") or ""
            if _directory:
                wb_welfare.advance_from_accounts(
                    _directory, accounts, complete=True)
        except Exception:
            pass
        self.log(f"巡检完成：Token保活 {refreshed_count} 个，国内签到 {checkin_count} 个，活跃上报 {report_count} 个，成长任务 {growth_count} 个，猫猫日常 {travel_count} 个，国际活跃 {daily_chat_count} 个")
        # 第2批 执行回执 + 告警评估（签到失败/到期/劣化，webhook+PushPlus 去重）
        try:
            directory = getattr(self.pool, "dir", "") or ""
            if directory:
                wb_plus.record_receipt(directory, "scheduler_cycle", ok=True,
                    detail="保活%d 签到%d 活跃%d 成长%d 猫猫%d 国际活跃%d" % (refreshed_count, checkin_count, report_count, growth_count, travel_count, daily_chat_count))
                cfg = wb_settings.plus_config(directory)
                if (cfg.get("alert_webhook_url") or cfg.get("alert_pushplus_token")
                        or (cfg.get("alert_telegram_bot_token")
                            and cfg.get("alert_telegram_chat_id"))):
                    expiring, degraded = [], []
                    daily_budget, credentials = [], []
                    pool_used = pool_remain = 0.0
                    expiry_days = cfg.get("alert_expiry_days") or 3
                    budget = cfg.get("alert_daily_budget_credit") or 0
                    for acc in accounts:
                        days = acc.soonest_expiring_days() if hasattr(acc, "soonest_expiring_days") else None
                        if days is not None and days <= expiry_days:
                            expiring.append({"uid": acc.uid, "days": round(days, 1),
                                             "credit": acc.soonest_expiring_remain()})
                        if getattr(acc, "degrade_count", 0):
                            degraded.append(acc.uid)
                        credits = acc.credits if isinstance(
                            getattr(acc, "credits", None), dict) else {}
                        if isinstance(credits.get("used"), (int, float)):
                            pool_used += credits["used"]
                        if isinstance(credits.get("remain"), (int, float)):
                            pool_remain += credits["remain"]
                        if budget:
                            used_today = getattr(acc, "daily_credits_today", None)
                            if isinstance(used_today, (int, float)):
                                daily_budget.append(
                                    {"uid": acc.uid, "used": round(used_today, 2),
                                     "budget": budget})
                        state = acc.credential_state() \
                            if hasattr(acc, "credential_state") else ""
                        if state == "invalid":
                            credentials.append({"uid": acc.uid, "state": state})
                        elif state == "nonrenewable_usable":
                            exp = acc.expires_at or 0
                            if exp and exp - time.time() <= expiry_days * 86400:
                                credentials.append({"uid": acc.uid, "state": state})
                    pool_pct = (100.0 * pool_used / (pool_used + pool_remain)
                                if (pool_used + pool_remain) > 0 else None)
                    alerts = wb_plus.evaluate_alerts({
                        "expiring": expiring, "degraded": degraded,
                        "expiry_days": expiry_days,
                        "pool_usage_pct": pool_pct,
                        "pool_usage_threshold": cfg.get("alert_pool_usage_threshold"),
                        "daily_budget": daily_budget,
                        "credentials": credentials,
                        "task_new": task_new_alerts,
                        "task_expiring": task_expiring_alerts})
                    if alerts:
                        wb_plus.send_alerts(
                            alerts, cfg.get("alert_webhook_url"),
                            cfg.get("alert_pushplus_token"),
                            telegram_bot_token=cfg.get("alert_telegram_bot_token"),
                            telegram_chat_id=cfg.get("alert_telegram_chat_id"),
                            telegram_proxy=cfg.get("alert_telegram_proxy"))
        except Exception:
            pass

    def _jitter_cfg(self):
        directory = getattr(self.pool, "dir", "") or ""
        if not directory:
            return dict(wb_settings.AUTOMATION_JITTER_DEFAULTS)
        try:
            return wb_settings.automation_jitter(directory)
        except Exception:
            return dict(wb_settings.AUTOMATION_JITTER_DEFAULTS)

    def _stagger_sleep(self, seconds):
        if seconds > 0:
            time.sleep(seconds)

    def _daily_activity_on(self):
        """Read the daily-activity master switch; anything unreadable keeps it on."""
        directory = getattr(self.pool, "dir", "") or ""
        if not directory:
            return True
        try:
            return bool(wb_settings.daily_activity_enabled(directory))
        except Exception:
            return True

    def _daily_chat_concurrency(self):
        directory = getattr(self.pool, "dir", "") or ""
        if not directory:
            return wb_settings.DAILY_CHAT_WEB_CONCURRENCY_DEFAULT
        try:
            return wb_settings.daily_chat_web_concurrency(directory)
        except Exception:
            return wb_settings.DAILY_CHAT_WEB_CONCURRENCY_DEFAULT

    def _daily_chat_budget(self):
        """单账号预算（秒）；0 = 不限制。"""
        directory = getattr(self.pool, "dir", "") or ""
        if not directory:
            return wb_settings.DAILY_CHAT_BUDGET_DEFAULT
        try:
            return wb_settings.daily_chat_budget(directory)
        except Exception:
            return wb_settings.DAILY_CHAT_BUDGET_DEFAULT

    def _consume_startup_catchup(self):
        """启动补跑只消费一次，并尊重开关。

        进程重启后旧实现是「今天已经过了时段就算了」——10-23 那次就是这样丢掉
        5 个账号的一整天：17:01 重启，巡检跑完「国际活跃 0 个」，再没有下一次机会。
        """
        if not self._catchup_pending:
            return False
        self._catchup_pending = False
        directory = getattr(self.pool, "dir", "") or ""
        try:
            enabled = (wb_settings.daily_chat_startup_catchup(directory)
                       if directory else True)
        except Exception:
            enabled = True
        if enabled:
            self.log("启动补跑：检查当天还没完成国际版每日活跃的账号")
        return enabled

    def _run_one_daily_chat(self, acc, wait=None):
        """Run one account's daily activity; returns whether it succeeded.

        wait 是硬性挂钟上限（秒，None = 按预算算、0 = 不限制）。真正的等待跑在
        单独一条线程里，到点还没返回就不再等它——因为它可能卡在 socket 上（DNS
        不吃 socket 超时，服务端也能一点一点滴数据），而那种卡法会让「单账号预算」
        这条软限制彻底失效：预算只在代码回到 Python 时才起作用。放弃之前先让**本
        线程**替它把网页会话收尾，否则那条会话会一直占着上游的活跃名额（#623 的
        坑，只是换了个入口）。
        """
        uid8 = acc.uid[:8] if acc.uid else "?"
        self._prune_abandoned_workers()
        if len(self._daily_chat_abandoned) >= DAILY_CHAT_ABANDONED_MAX:
            self.log(f"! 账号 [{uid8}] 本轮跳过：还有 {len(self._daily_chat_abandoned)} 条"
                     f"上几轮的工作线程没退出（都卡在网络上），先不再开新的，"
                     f"免得线程越堆越多；这个账号留到下一个时段")
            return False
        self.log(f"检测到国际版账号 [{uid8}] 今日尚未活跃，执行每日活跃打卡对话...")
        budget = self._daily_chat_budget()
        if wait is None:
            wait = (budget + DAILY_CHAT_BATCH_SLACK) if budget > 0 else 0
        self._daily_chat_live[uid8] = {"uid": acc.uid, "started": time.time(),
                                       "budget": budget}
        outcome = {}
        done = threading.Event()

        def work():
            try:
                outcome["res"] = acc.daily_chat(trigger="scheduler")
            except Exception as exc:      # noqa: BLE001 - 记下来交给下面统一处理
                outcome["exc"] = exc
            finally:
                done.set()

        worker = threading.Thread(target=work, name=f"daily-chat-{uid8}", daemon=True)
        worker.start()
        try:
            finished = done.wait(wait) if wait else done.wait()
            if not finished:
                reclaimed = 0
                try:
                    reclaimed = acc.web_conversation_reclaim(0)
                except Exception:
                    pass
                self.log(f"! 账号 [{uid8}] 超过 {int(wait)}s 仍未返回（线程卡在网络上），"
                         f"已代为收尾 {reclaimed} 条网页会话，本轮放弃、留到下一个时段")
                self._daily_chat_abandoned.append(worker)
                self._record_daily_chat_hang(acc, wait, reclaimed)
                return False
            exc = outcome.get("exc")
            if exc is not None:
                self.log(f"! 账号 [{uid8}] 每日活跃对话异常: {exc}")
                return False
            res = outcome.get("res") or {}
        finally:
            self._daily_chat_live.pop(uid8, None)
        if res.get("ok"):
            # 成功时也把网页通道那一轮的结果带上（completed：N 段输出），
            # 光看「成功」分不清是真跑完了还是只有桌面腿过了（issue #236）。
            self.log(f"✓ 账号 [{uid8}] 每日活跃对话成功: {res.get('msg')}")
            return True
        self.log(f"! 账号 [{uid8}] 每日活跃对话失败: {res.get('error') or res.get('msg')}")
        return False

    def _prune_abandoned_workers(self):
        """把已经结束的「被放弃线程」从列表里去掉（还活着的留着继续计数）。"""
        self._daily_chat_abandoned = [t for t in self._daily_chat_abandoned
                                      if t.is_alive()]

    def _record_daily_chat_hang(self, acc, wait, reclaimed):
        """给被放弃的账号补一条活动记录，免得面板上整天看不到这个账号的结论。"""
        try:
            import wb_activity
            wb_activity.record_attempt(
                acc, wb_activity.TASK_DAILY_CHAT, "scheduler",
                {"ok": False, "phase": "hang",
                 "error": "执行超过 %ds 仍未返回（线程卡在网络上），已代为收尾 %d 条网页会话"
                          % (int(wait), reclaimed)})
        except Exception:
            pass

    def _run_daily_chat_batch(self, accounts):
        """Run today's intl daily activity, honouring the concurrency setting.

        Every account is bounded by its own budget (wb_accounts), and the batch
        has a deadline of its own on top: a worker that somehow ignores the
        budget must not be able to hold the whole cycle — and with it the cn
        check-in — hostage the way the old serial loop did.

        Concurrency 1 keeps the historical one-account-at-a-time order with the
        1.5 s gap. Above that, workers are started with a small stagger so the
        first conversations do not hit the upstream in the same millisecond.
        """
        concurrency = self._daily_chat_concurrency()
        budget = self._daily_chat_budget()
        jitter_cfg = self._jitter_cfg()
        accounts = shuffled_accounts(accounts, jitter_cfg)
        stagger = plan_stagger_offsets(len(accounts), jitter_cfg)
        deadline = None
        if budget > 0:
            waves = -(-len(accounts) // max(1, concurrency))   # ceil
            deadline = time.time() + waves * (budget + DAILY_CHAT_BATCH_SLACK) \
                + (max(stagger) if stagger else 0)
        if concurrency <= 1 or len(accounts) <= 1:
            count = 0
            for acc in accounts:
                if deadline is not None and time.time() > deadline:
                    self.log("网页活跃本轮已到批次截止时间，剩余账号留到下一个时段")
                    break
                if self._run_one_daily_chat(acc):
                    count += 1
                if jitter_cfg.get("enabled"):
                    gap = stagger[min(len(stagger) - 1,
                                      accounts.index(acc) + 1)] - \
                        stagger[accounts.index(acc)] \
                        if len(stagger) > 1 else 0
                    self._stagger_sleep(max(0.0, gap))
                else:
                    time.sleep(1.5)
            return count
        from concurrent.futures import (ThreadPoolExecutor, as_completed,
                                        TimeoutError as FutureTimeout)
        count = 0
        pool = ThreadPoolExecutor(max_workers=concurrency,
                                  thread_name_prefix="daily-chat")
        try:
            futures = {}
            for index, acc in enumerate(accounts):
                delay = stagger[index] if jitter_cfg.get("enabled") \
                    else min(index * 0.3, 2.0)
                futures[pool.submit(self._delayed_daily_chat, acc, delay)] = acc
            timeout = None if deadline is None else max(1.0, deadline - time.time())
            try:
                for future in as_completed(futures, timeout=timeout):
                    try:
                        if future.result():
                            count += 1
                    except Exception as exc:
                        acc = futures[future]
                        uid8 = acc.uid[:8] if acc.uid else "?"
                        self.log(f"! 账号 [{uid8}] 每日活跃并发执行异常: {exc}")
            except FutureTimeout:
                pending = [acc for future, acc in futures.items() if not future.done()]
                self.log("网页活跃本轮已到批次截止时间，%d 个账号留到下一个时段"
                         % len(pending))
                # 到点还挂着的大概率是卡在网络上：替它们把网页会话收尾，别让
                # 一条卡住的线程把活跃名额带走（收尾用本线程的连接，不受影响）。
                for acc in pending:
                    try:
                        acc.web_conversation_reclaim(0)
                    except Exception:
                        pass
        finally:
            # wait=False：卡住的 worker 不能把整轮巡检一起拖住（它自己的预算
            # 会结束它；这里只是不让 shutdown 去等）。
            pool.shutdown(wait=False)
        return count

    def _delayed_daily_chat(self, acc, delay):
        if delay:
            time.sleep(delay)
        return self._run_one_daily_chat(acc)

    def status(self):
        # 待触发的模型额度窗口：面板上要能看见「下一次到点是什么时候」，
        # 否则自动请求是个黑盒。读不到就当作没有，不影响状态接口本身。
        windows = []
        try:
            import wb_window_probe
            accounts_dir = getattr(self.pool, "dir", "") or ""
            windows = wb_window_probe.snapshot(accounts_dir)[:10]
        except Exception:
            windows = []
        # 主动查询队列：同样要让 periodicity 可见（下一次查哪个模型、还有多久）。
        scans = []
        try:
            import wb_quota_scan
            accounts_dir = getattr(self.pool, "dir", "") or ""
            scans = wb_quota_scan.snapshot(accounts_dir, limit=6)
        except Exception:
            scans = []
        self._reload_schedule()

        def _hhmm(hours):
            return "/".join("%02d:00" % h for h in hours)

        checkin = _hhmm(self.checkin_hours)
        travel = _hhmm(self.travel_hours)
        keepalive = _hhmm(self.keepalive_hours)
        cat = _hhmm(self.cat_hours)
        mode_cn = ("整点排程 (签到 %s · 猫猫旅行 %s · 每日活跃上报 · "
                   "Token保活 %s · 夜猫 %s) + 模型额度窗口探针"
                   % (checkin, travel, keepalive, cat))
        mode_intl = ("账号 Token 自动保活与凭证常驻 (每日 %s 集中巡检) "
                     "+ 模型额度窗口探针" % keepalive)
        return {
            "enabled": self.enabled,
            "mode": mode_cn,
            "mode_cn": mode_cn,
            "mode_intl": mode_intl,
            "last_run_time": self.last_run_time or "尚未运行",
            "next_run_time": self.next_run_time or "待调度",
            "windows": windows,
            "quota_scans": scans,
            # 国际版每日活跃的排程与现场：面板「任务与福利」页的状态块读这几项。
            "daily_chat": self._daily_chat_status(),
            "logs": self.logs[-20:],
        }

    def _daily_chat_status(self):
        """网页活跃的生效时段、下一个时段与正在跑的账号。"""
        now = time.time()
        live = []
        for uid8, item in list(self._daily_chat_live.items()):
            budget = item.get("budget") or 0
            elapsed = int(now - (item.get("started") or now))
            live.append({"uid8": uid8, "uid": item.get("uid") or "",
                         "elapsed_s": elapsed, "budget_s": budget,
                         "remaining_s": max(0, budget - elapsed) if budget else None})
        today = time.strftime("%Y-%m-%d")
        done_slots = sorted(self._daily_chat_done.get(today) or [])
        upcoming = [slot for slot in self.daily_chat_times if slot not in done_slots]
        return {
            "times": list(self.daily_chat_times),
            "random": bool(getattr(self, "daily_chat_random_slots", False)),
            "done_slots": done_slots,
            "next_slot": upcoming[0] if upcoming else "",
            "live": live,
            "budget_s": self._daily_chat_budget(),
            "abandoned": len(self._daily_chat_abandoned),
        }
