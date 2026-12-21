# -*- coding: utf-8 -*-
"""wb_version.py — 版本号单一事实源。

正式版本规则（语义化 vX.Y.Z）：
  * 仓库根目录 ``VERSION`` 文件是唯一事实源，内容就是当前版本号
    （不带 ``v`` 前缀，如 ``2.1.0``）；发版时先改它，再打同名标签
    ``v2.1.0``，CI 的 version-assert 会校验标签与 VERSION 一致。
  * 历史对齐：2.0.1 是正式定版前的内部版本号（写死在 wb_proxy 两处），
    首个正式标签从 v2.1.0 起（用量页管道修复 + 智能体文档 + 本版本
    体系），保证更新检查里 2.1.0 > 2.0.1、旧部署能被提醒升级。
  * 构建注入：镜像构建时 CI 把 ``WB_VERSION`` / ``WB_BUILD_SHA``
    作为 build-arg 写进 OCI label，并以 ``WB_IMAGE_VERSION`` 记下
    镜像自带版本。运行时以同目录 VERSION 文件为当前版本事实源
    （Docker 容器内原地更新只覆盖代码与 VERSION，环境变量不变，
    若环境优先就会永远报镜像旧版）；无 VERSION 文件时才读
    ``WB_VERSION`` 环境，最后回退字面量。字面量与 VERSION 文件
    由 tests/_test_versioning.py 钉住必须一致，改版时两处一起改。
"""

import os
import re

# 与仓库根 VERSION 文件保持一致（测试钉住）；仅作无 VERSION 文件时的回退。
FALLBACK_VERSION = "2.4.3"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def parse_version(text):
    """vX.Y.Z / X.Y.Z -> (major, minor, patch)；其它一律 None。"""
    match = _VERSION_RE.match(str(text or "").strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer(candidate, current):
    """candidate 是否严格新于 current；任一边不可解析就是 False。"""
    left, right = parse_version(candidate), parse_version(current)
    return bool(left and right and left > right)


def _read_version_file():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read().strip()
    except OSError:
        return ""
    return text if parse_version(text) else ""


def current_version():
    """当前运行版本（不带 v 前缀）：VERSION 文件 > 环境注入 > 回退字面量。

    VERSION 文件优先是容器内原地更新的前提：更新覆盖代码与 VERSION
    后自重启，镜像环境变量仍是旧版，环境优先会让面板永远报旧版、
    反复提示更新。容器重建后文件与环境同回镜像版本，一致。
    """
    file_version = _read_version_file()
    if file_version:
        return file_version
    env = str(os.environ.get("WB_VERSION") or "").strip()
    if parse_version(env):
        return env.lstrip("v")
    return FALLBACK_VERSION


def image_version():
    """镜像自带版本（WB_IMAGE_VERSION，构建注入）；非镜像部署为空串。

    与 current_version() 不同时说明容器内已原地更新到比镜像更新的
    版本；更新包声明的最低镜像版本拿它比对。
    """
    env = str(os.environ.get("WB_IMAGE_VERSION") or "").strip()
    return env.lstrip("v") if parse_version(env) else ""


def build_sha():
    """构建提交短 SHA（镜像注入 WB_BUILD_SHA）；本地运行为空串。"""
    sha = str(os.environ.get("WB_BUILD_SHA") or "").strip()
    return sha[:7].lower() if _SHA_RE.match(sha) else ""


def display_version():
    """面板展示用：v2.1.0 或 v2.1.0 · abc1234（有构建 SHA 时）。"""
    text = "v" + current_version()
    # 构建 SHA 是镜像的；原地更新后代码已不是该构建，不再展示。
    sha = build_sha()
    if image_version() and image_version() != current_version():
        sha = ""
    return text + (" · " + sha if sha else "")
