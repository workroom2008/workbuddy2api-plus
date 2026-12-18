# -*- coding: utf-8 -*-
"""Docker 部署的面板一键更新：容器内原地更新，不拉镜像、不挂 docker.sock。

路径：面板点「安装更新」（或自动安装开关）→ 分离助手下载 GitHub
Release 包（走面板「更新检查出口」同一代理槽）→ SHA256SUMS 校验 +
包结构/VERSION 一致性校验 + 最低镜像版本拦截 → 备份当前代码 →
覆盖应用层文件（含 VERSION）→ SIGUSR1 请网关 execv 自重启（PID
不变，容器不退出）→ 探活新版本；任一步失败自动回滚备份并再次
自重启，面板报错。实现复用 wb_update_portable 的下载/校验/备份/
回滚 machinery（profile="docker"），本模块只做 Docker 检测与委托。

边界（面板与 README 同步说明）：
  * 原地更新只改容器可写层：容器重建（compose up --force-recreate /
    拉新镜像重建）会回到镜像版本，届时面板再次检测到新版可一键
    更新，自动安装开着则自动补上。账号与用量在挂载目录，不受影响。
  * 依赖 / 运行时变化的版本在更新包 manifest 声明
    min_image_version，镜像低于它时拦截安装并提示拉新镜像。
  * 不挂 docker.sock（等同宿主机 root），不引入常驻更新器。
"""

import os

import wb_update_portable
import wb_version

BOUNDARY_NOTE = (
    "Docker 部署为容器内原地更新：下载 Release 包校验后覆盖代码并自重启，"
    "不用手动拉镜像。注意：容器重建会回到镜像版本，届时面板会再次检测到"
    "新版可一键更新（自动安装开着则自动补上）；依赖变化的版本会拦截并"
    "提示拉新镜像。账号与用量数据在挂载目录，不受影响。")


def docker_detected():
    """True when running inside a container (Docker / Podman / k8s)."""
    if str(os.environ.get("WB_DOCKER_DEPLOYMENT") or "").strip() == "1":
        return True
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    try:
        with open("/proc/1/cgroup", "r", encoding="utf-8",
                  errors="replace") as fh:
            cgroup = fh.read()
    except OSError:
        return False
    return any(mark in cgroup for mark in ("docker", "containerd", "kubepods"))


def available():
    """Docker 部署且助手在镜像内（wb_*.py 随镜像发布）即可原地更新。"""
    if not docker_detected():
        return False
    helper = os.path.join(wb_update_portable.app_root(),
                          wb_update_portable.HELPER_NAME)
    return os.path.isfile(helper)


def info():
    """面板更新卡片要展示的 Docker 状态与边界说明。"""
    return {
        "docker": docker_detected(),
        "image_version": wb_version.image_version(),
        "boundary": BOUNDARY_NOTE if docker_detected() else "",
    }


def request_install(tag, current_version, port=8788, lan=False, repo=None,
                    proxy=""):
    return wb_update_portable.request_install(
        tag, current_version, port=port, lan=lan, repo=repo,
        profile="docker", proxy=proxy,
        image_version=wb_version.image_version(),
        available_fn=available)


def request_rollback(version, current_version, port=8788, lan=False):
    return wb_update_portable.request_rollback(
        version, current_version, port=port, lan=lan,
        profile="docker", available_fn=available)
