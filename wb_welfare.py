#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""福利总积分累计台账。

旧口径是前端拿现存积分包按发放原因关键词现算求和：新包措辞不带关键词
不计入，旧包用完/过期消失又往下掉，数字不跟每天领取对账。

台账口径：首次运行以旧口径求和为基线、现有福利包全部登记为已统计；
之后每次积分快照里出现的新福利包按稳定包标识只记一次，包消失不扣减，
总额只增不减，并按本地日期统计今日新增。台账落在 accounts 目录，
原子写 + 进程内锁；文件损坏时备份后按首次运行重新基线，不抛异常。
"""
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


def _summarize(data, today):
    total = 0.0
    today_total = 0.0
    by_uid = {}
    for entry in data["seen"].values():
        amount = float(entry.get("amount") or 0)
        uid = str(entry.get("uid") or "")
        bucket = by_uid.setdefault(uid, {"total": 0.0, "today": 0.0})
        total += amount
        bucket["total"] += amount
        if entry.get("date") == today and not entry.get("baseline"):
            today_total += amount
            bucket["today"] += amount
    return {
        "total": round(total, 2),
        "today": round(today_total, 2),
        "by_uid": {uid: {"total": round(v["total"], 2),
                         "today": round(v["today"], 2)}
                   for uid, v in by_uid.items()},
        "baseline_at": data.get("baseline_at"),
        "baseline_total": round(float(data.get("baseline_total") or 0), 2),
    }


def update_ledger(accounts_dir, rows, now=None):
    """用当前积分包快照推进台账，返回汇总。

    rows 为 credit_grants 的行（含 uid/realm/name/grant_reason/size 等）。
    只统计国内版（cn），与自动化页卡片口径一致。快照为空时不建基线，
    避免积分还没刷出来就把基线钉成 0、之后全算新增重复计数。
    """
    now = time.time() if now is None else now
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    cn_rows = [r for r in rows if r.get("realm") == "cn"]
    with _lock:
        data = _load(accounts_dir)
        if data is None:
            if not cn_rows:
                return {"total": 0, "today": 0, "by_uid": {},
                        "baseline_at": None, "baseline_total": 0}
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
                    "date": today,
                    "baseline": True,
                }
            data = {"version": 1, "baseline_at": int(now),
                    "baseline_total": round(baseline_total, 2), "seen": seen}
            _save(accounts_dir, data)
            return _summarize(data, today)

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
                "date": today,
                "baseline": False,
            }
            changed = True
        if changed:
            _save(accounts_dir, data)
        return _summarize(data, today)


def peek(accounts_dir, now=None):
    """只读台账汇总（不推进），供三方对账展示今日新增。"""
    now = time.time() if now is None else now
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    with _lock:
        data = _load(accounts_dir)
    if data is None:
        return {"total": 0, "today": 0, "by_uid": {},
                "baseline_at": None, "baseline_total": 0}
    return _summarize(data, today)
