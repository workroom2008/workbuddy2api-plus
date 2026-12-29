#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""福利总积分累计台账。

旧口径是前端拿现存积分包按发放原因关键词现算求和：新包措辞不带关键词
不计入，旧包用完/过期消失又往下掉，数字不跟每天领取对账。

台账口径：首次运行以旧口径求和为基线、现有福利包全部登记为已统计；
之后每次积分快照里出现的新福利包按稳定包标识只记一次，包消失不扣减，
总额只增不减，并按包的创建日期（不是发现日期）统计今日/昨日/近 7 天
新增——调度签到后隔天才打开面板，昨天的包仍记在昨天。存量条目不迁移，
按其已存日期汇总。汇总另带现存包的今日到期 / 7 天内到期剩余量，用来
解释「每天签到 +1000、总余额却不涨」：约 31 天前的签到包每天到期
约 1000，净变化 = 新增 - 到期 - 消耗。台账落在 accounts 目录，原子写
+ 进程内锁；文件损坏时备份后按首次运行重新基线，不抛异常。

推进时机：每次积分刷新成功（单账号快照）、调度周期结束、任务领奖
批次结束都推进，不再只等面板打开 /accounts/credits/grants。单账号
等局部快照只登记新包、绝不建基线（基线必须来自全池快照，否则其余
账号的存量包之后会被误算成新增）。
"""
import datetime
import hashlib
import json
import os
import threading
import time

LEDGER_FILENAME = "welfare_ledger.json"

# 旧口径关键词（基线求和用，与旧前端完全一致，保证升级前后数字衔接）
_LEGACY_KEYWORDS = ("签到", "成长", "活动", "裂变")

# 新口径白名单：发放原因或包名命中任一即算福利
_WELFARE_KEYWORDS = (
    "签到", "成长", "活动", "裂变", "猫猫", "抽奖", "连登", "连续登录",
    "奖励", "福利", "加油站", "任务", "旅行", "礼包", "赠送", "补签",
    "能量兑换", "新手", "首充赠", "拉新", "邀请",
)

# 排除项优先于白名单：体验/购买/企业发放不算福利
_EXCLUDE_KEYWORDS = (
    "体验", "购买", "充值", "企业", "订阅", "付费", "订单", "退款",
)

_lock = threading.Lock()


def _text(row):
    return " ".join(str(row.get(k) or "") for k in
                    ("grant_reason", "name", "product"))


def is_welfare_package(row):
    text = _text(row)
    if any(k in text for k in _EXCLUDE_KEYWORDS):
        return False
    return any(k in text for k in _WELFARE_KEYWORDS)


def _legacy_welfare(row):
    reason = str(row.get("grant_reason") or "")
    name = str(row.get("name") or "")
    return (any(k in reason for k in _LEGACY_KEYWORDS)
            or "裂变" in name)


def package_key(row):
    uid = str(row.get("uid") or "")
    resource_id = str(row.get("resource_id") or "").strip()
    if resource_id:
        return "%s|%s" % (uid, resource_id)
    seed = "|".join([
        uid,
        str(row.get("create_iso") or row.get("create_at") or ""),
        str(row.get("name") or ""),
        "%.2f" % float(row.get("size") or 0),
    ])
    return "%s|h:%s" % (uid, hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24])


def _ledger_path(accounts_dir):
    return os.path.join(accounts_dir, LEDGER_FILENAME)


def _load(accounts_dir):
    path = _ledger_path(accounts_dir)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("seen"), dict):
            return data
        raise ValueError("bad ledger shape")
    except FileNotFoundError:
        return None
    except Exception:
        # 损坏回退：备份坏文件，按首次运行重新基线，绝不让面板接口崩
        try:
            os.replace(path, path + ".corrupt-%d" % int(time.time()))
        except OSError:
            pass
        return None


def _save(accounts_dir, data):
    os.makedirs(accounts_dir, exist_ok=True)
    path = _ledger_path(accounts_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _parse_date(text):
    """'2026-12-27 08:00:00' / '2026-12-27' -> date；认不出来 None。"""
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _entry_date(row, today):
    """新包的记账日期：包创建日期优先，缺失/非法回退发现日（今天）。

    创建日期晚于今天（上游时区差）钳到今天，避免记到未来、今日新增
    永远对不上。create_at 为 epoch 秒（credit_grants 行）也认。
    """
    created = _parse_date(row.get("create_iso") or row.get("create_time"))
    if created is None:
        stamp = row.get("create_at")
        try:
            if stamp:
                created = datetime.date.fromtimestamp(float(stamp))
        except (TypeError, ValueError, OSError, OverflowError):
            created = None
    if created is None or created > today:
        return today.isoformat()
    return created.isoformat()


def _expire_date(row):
    if row.get("no_expiry"):
        return None
    parsed = _parse_date(row.get("expire_iso") or row.get("expire_time")
                         or row.get("cycle_end_time"))
    if parsed is not None:
        return parsed
    stamp = row.get("expire_at")
    try:
        if stamp:
            return datetime.date.fromtimestamp(float(stamp))
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    return None


def expiring_amounts(rows, today):
    """现存包到期量：按到期自然日聚合（借鉴同类按日到期桶做法）。

    返回 {uid: (今日到期 remain, 7 天内到期 remain)}；7 天内含今日
    （到期日距今 0..7 天）。跳过零剩余、无到期日、已过期（到期日
    在今天之前）的包；今日到期的包不论具体钟点都算今日到期量，
    它正是解释总余额净变化的那一笔。只算国内版。
    """
    per_uid = {}
    for row in rows or []:
        if row.get("realm") not in (None, "cn"):
            continue
        try:
            remain = float(row.get("remain") or 0)
        except (TypeError, ValueError):
            continue
        if remain <= 0:
            continue
        expire = _expire_date(row)
        if expire is None:
            continue
        delta = (expire - today).days
        if delta < 0 or delta > 7:
            continue
        uid = str(row.get("uid") or "")
        today_amt, week_amt = per_uid.get(uid, (0.0, 0.0))
        week_amt += remain
        if delta == 0:
            today_amt += remain
        per_uid[uid] = (today_amt, week_amt)
    return per_uid


def _empty_summary():
    return {"total": 0, "today": 0, "yesterday": 0, "last7": 0,
            "expiring_today": None, "expiring_7d": None, "by_uid": {},
            "baseline_at": None, "baseline_total": 0}


def _summarize(data, today, rows=None):
    """today 为 date。rows 给定时附现存包到期量，否则到期字段为 None
    （peek 只读台账、没有包快照，不拿 0 冒充「今日无到期」）。"""
    yesterday = (today - datetime.timedelta(days=1)).isoformat()
    week_start = (today - datetime.timedelta(days=6)).isoformat()
    today_s = today.isoformat()
    expiring = expiring_amounts(rows, today) if rows is not None else None
    total = today_total = yesterday_total = last7_total = 0.0
    by_uid = {}

    def bucket(uid):
        return by_uid.setdefault(uid, {
            "total": 0.0, "today": 0.0, "yesterday": 0.0, "last7": 0.0,
            "expiring_today": 0.0 if expiring is not None else None,
            "expiring_7d": 0.0 if expiring is not None else None})

    for entry in data["seen"].values():
        amount = float(entry.get("amount") or 0)
        uid = str(entry.get("uid") or "")
        item = bucket(uid)
        total += amount
        item["total"] += amount
        if entry.get("baseline"):
            continue
        date = str(entry.get("date") or "")
        if date == today_s:
            today_total += amount
            item["today"] += amount
        if date == yesterday:
            yesterday_total += amount
            item["yesterday"] += amount
        if week_start <= date <= today_s:
            last7_total += amount
            item["last7"] += amount
    expiring_today = expiring_7d = None
    if expiring is not None:
        expiring_today = expiring_7d = 0.0
        for uid, (today_amt, week_amt) in expiring.items():
            item = bucket(uid)
            item["expiring_today"] = round(today_amt, 2)
            item["expiring_7d"] = round(week_amt, 2)
            expiring_today += today_amt
            expiring_7d += week_amt
    return {
        "total": round(total, 2),
        "today": round(today_total, 2),
        "yesterday": round(yesterday_total, 2),
        "last7": round(last7_total, 2),
        "expiring_today": (round(expiring_today, 2)
                           if expiring_today is not None else None),
        "expiring_7d": (round(expiring_7d, 2)
                        if expiring_7d is not None else None),
        "by_uid": {uid: {k: (round(v, 2) if isinstance(v, float) else v)
                         for k, v in item.items()}
                   for uid, item in by_uid.items()},
        "baseline_at": data.get("baseline_at"),
        "baseline_total": round(float(data.get("baseline_total") or 0), 2),
    }


def update_ledger(accounts_dir, rows, now=None, complete=True):
    """用当前积分包快照推进台账，返回汇总。

    rows 为 credit_grants 的行（含 uid/realm/name/grant_reason/size 等），
    或 snapshot_rows() 从账号快照摊平的行。只统计国内版（cn），与
    自动化页卡片口径一致。快照为空时不建基线，避免积分还没刷出来就
    把基线钉成 0、之后全算新增重复计数。complete=False 表示局部
    快照（单账号刷新等）：已有台账时照常登记新包；还没有台账时不
    建基线（局部基线会让其余账号存量包日后误算新增），返回空汇总。
    """
    now = time.time() if now is None else now
    today = datetime.date.fromtimestamp(now)
    cn_rows = [r for r in rows if r.get("realm") == "cn"]
    with _lock:
        data = _load(accounts_dir)
        if data is None:
            if not cn_rows or not complete:
                return _empty_summary()
            seen = {}
            baseline_total = 0.0
            for row in cn_rows:
                if not is_welfare_package(row):
                    continue
                # 基线金额按旧口径计，现有福利包全部登记防重复
                amount = float(row.get("size") or 0) if _legacy_welfare(row) else 0.0
                baseline_total += amount
                seen[package_key(row)] = {
                    "uid": str(row.get("uid") or ""),
                    "amount": round(amount, 2),
                    "date": _entry_date(row, today),
                    "baseline": True,
                }
            data = {"version": 1, "baseline_at": int(now),
                    "baseline_total": round(baseline_total, 2), "seen": seen}
            _save(accounts_dir, data)
            return _summarize(data, today, rows=cn_rows)

        changed = False
        for row in cn_rows:
            if not is_welfare_package(row):
                continue
            key = package_key(row)
            if key in data["seen"]:
                continue
            data["seen"][key] = {
                "uid": str(row.get("uid") or ""),
                "amount": round(float(row.get("size") or 0), 2),
                "date": _entry_date(row, today),
                "baseline": False,
            }
            changed = True
        if changed:
            _save(accounts_dir, data)
        return _summarize(data, today, rows=cn_rows)


def peek(accounts_dir, now=None):
    """只读台账汇总（不推进），供三方对账展示今日新增。无包快照，
    到期字段为 None。"""
    now = time.time() if now is None else now
    today = datetime.date.fromtimestamp(now)
    with _lock:
        data = _load(accounts_dir)
    if data is None:
        return _empty_summary()
    return _summarize(data, today)


def snapshot_rows(accounts):
    """账号积分快照 -> 台账行（只读内存，不发上游请求）。

    与 credit_grants() 同源（account.credits["packages"]），只取台账
    与到期汇总需要的字段，供积分刷新/调度/任务批次结束时推进台账，
    避免为推进台账再跑一遍发放记录的动作关联。
    """
    rows = []
    for account in accounts or []:
        credits = getattr(account, "credits", None) or {}
        for pkg in credits.get("packages") or []:
            if not isinstance(pkg, dict):
                continue

            def _num(key, pkg=pkg):
                try:
                    return float(pkg.get(key) or 0)
                except (TypeError, ValueError):
                    return 0.0

            rows.append({
                "uid": str(getattr(account, "uid", "") or ""),
                "realm": getattr(account, "realm", None),
                "name": str(pkg.get("name") or pkg.get("package_code") or ""),
                "product": str(pkg.get("sub_product_name")
                               or pkg.get("product_name") or ""),
                "grant_reason": str(pkg.get("grant_reason") or ""),
                "resource_id": str(pkg.get("resource_id") or ""),
                "size": _num("size"),
                "remain": _num("remain"),
                "create_iso": str(pkg.get("create_time") or ""),
                "expire_iso": str(pkg.get("expire_time")
                                  or pkg.get("cycle_end_time") or ""),
                "no_expiry": bool(pkg.get("no_expiry")),
            })
    return rows


def advance_from_accounts(accounts_dir, accounts, now=None, complete=False):
    """用账号快照推进台账（积分刷新/调度周期/任务批次结束共用）。

    complete=True 只在 accounts 为全池且每个国内账号都有积分快照时
    才真正建基线；有账号还没刷出快照就降级为局部推进，防基线少算、
    日后重复计数。异常由调用方兜底，这里不吞。
    """
    accounts = list(accounts or [])
    if complete:
        for account in accounts:
            if getattr(account, "realm", None) != "cn":
                continue
            credits = getattr(account, "credits", None)
            if not isinstance(credits, dict) or not credits.get("updated_at"):
                complete = False
                break
    return update_ledger(accounts_dir, snapshot_rows(accounts),
                         now=now, complete=complete)
