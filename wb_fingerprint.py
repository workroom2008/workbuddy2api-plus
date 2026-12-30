"""wb_fingerprint.py —— 统一设备指纹稳定派生模块 (derive_id)

无论是国内版 (copilot.tencent.com / codebuddy.cn) 还是国际版 (www.workbuddy.ai)，
均通过本模块基于账号 UID 和加盐哈希单向派生出固定的伪物理设备特征 (machineId, sessionId, reqId)，
确保每个账号永远来自一台固定的物理设备，且多账号之间天然隔离防风控关联。

形态按 5.8.4 抓包对齐（2026-10-16）：官方客户端的 machineId 取自 OS 硬件 UUID、
sessionId 取自「每进程一个 randomUUID」，两者都是带连字符的 UUID；请求 id 是
32 位无连字符 hex。此前这里输出的是 36 位无连字符 hex 和自造的「前缀-微秒」串，
形态都对不上，本身就是一处「网关特征」。

形态可以照抄，取值范围不行：官方客户端「一个进程 = 一台设备」，而网关是一个
长驻进程同时冒充几十台设备。所以 machineId / sessionId 都必须按账号派生——
照官方那样在进程维度取一次，等于让所有账号共用同一个值，反而把它们关联到
同一台机器上，与「每账号一台设备」的隔离口径自相矛盾。

硬件字段（cpuCores / memorySize / arch / osVersion）同理按账号派生：全账号
统一报「20 核 / 24G / 同一个 build」等于几十个账号共用一台机器的规格单。
派生从真实设备常见组合表里整表选取（见 _HARDWARE_PROFILES），同账号恒定、
账号之间有差异、组合相关性合理。ideVersion / commit / releaseDate 是与
官方客户端的版本对齐，不随账号派生。
"""
import hashlib
import time
import uuid


def derive_id(uid: str, salt: str) -> str:
    """由 uid + salt 稳定派生一个带连字符的 UUID 形状设备标识。

    幂等：同一账号每次调用产生相同值，彻底避免随机机器码导致的上游风控。
    版本位与变体位固定成 UUIDv4 的样子——真实客户端的 machineId 就是这个形状。
    """
    seed = f"{salt}:{uid or 'anonymous'}"
    h = hashlib.md5(seed.encode("utf-8")).hexdigest()
    h = h[:12] + "4" + h[13:16] + "a" + h[17:]
    return "%s-%s-%s-%s-%s" % (h[0:8], h[8:12], h[12:16], h[16:20], h[20:32])


def session_id(uid: str) -> str:
    """这一账号的 sessionId。

    官方客户端是「每进程一个 randomUUID」，但网关一个进程要冒充几十台设备，
    照进程维度取值会让所有账号共用同一个 sessionId——那是一条把账号池串起来
    的关联键，也和白名单里的 machineId（按账号派生）自相矛盾。所以这里按账号
    派生：同一账号恒定、账号之间互不相同，等价于「每个账号一个客户端实例」。
    """
    return derive_id(uid, "session")


def generate_request_id(uid: str) -> str:
    """生成 X-Request-ID：32 位无连字符 hex（5.8.4 实测形态）。

    真实客户端的请求 id 与账号无关（每条随机），所以这里不再掺 uid 派生的
    前缀——那反而是一条稳定的「网关特征」。uid 参数保留只为兼容既有调用点。
    """
    return uuid.uuid4().hex


#: 真实 Windows 桌面设备的常见硬件组合：(cpuCores, memorySize GB, arch,
#: 该组合 plausible 的 osVersion 候选)。cpuCores 是逻辑处理器数（官方客户端
#: 取 os.cpus().length 的口径），memorySize 是整机内存 GB。
#:
#: 为什么整表选组合、而不是每个字段独立哈希：独立派生会拼出「4 核 + 64G」
#: 「32 核 + 8G」这类现实中不存在的机器，组合本身就是一条网关特征。表里
#: 每行都是市面常见整机/笔记本的真实搭配（低核配小内存、高核配大内存、
#: arm64 只有 Win11 新 build 的 Snapdragon 机型），重复行是权重——
#: 8 核/16G、12 核/32G 这类主流配置出现得更频繁，和真实装机分布同向。
#: osVersion 只取正式版 build（19045=Win10 22H2、22621/22631=Win11
#: 22H2/23H2、26100=Win11 24H2、26200=Win11 25H2），不取 Insider 号。
_HARDWARE_PROFILES = (
    (4, 8, "x64", ("10.0.19045", "10.0.22631")),
    (4, 16, "x64", ("10.0.19045", "10.0.22631", "10.0.26100")),
    (6, 16, "x64", ("10.0.22631", "10.0.26100")),
    (8, 16, "x64", ("10.0.22631", "10.0.26100", "10.0.26200")),
    (8, 16, "x64", ("10.0.22631", "10.0.26100", "10.0.26200")),
    (8, 32, "x64", ("10.0.22631", "10.0.26100", "10.0.26200")),
    (10, 16, "x64", ("10.0.22631", "10.0.26100")),
    (10, 16, "arm64", ("10.0.26100", "10.0.26200")),
    (12, 16, "x64", ("10.0.22631", "10.0.26100", "10.0.26200")),
    (12, 32, "x64", ("10.0.22631", "10.0.26100", "10.0.26200")),
    (12, 32, "x64", ("10.0.26100", "10.0.26200")),
    (14, 24, "x64", ("10.0.26100", "10.0.26200")),
    (14, 32, "x64", ("10.0.26100", "10.0.26200")),
    (16, 24, "x64", ("10.0.26100", "10.0.26200")),
    (16, 32, "x64", ("10.0.22631", "10.0.26100", "10.0.26200")),
    (16, 32, "x64", ("10.0.26100", "10.0.26200")),
    (20, 24, "x64", ("10.0.26100", "10.0.26200")),
    (20, 32, "x64", ("10.0.26100", "10.0.26200")),
    (20, 64, "x64", ("10.0.26100", "10.0.26200")),
    (24, 64, "x64", ("10.0.26100", "10.0.26200")),
    (32, 64, "x64", ("10.0.26100", "10.0.26200")),
)


def _hardware_profile(uid: str) -> dict:
    """按 uid 哈希稳定派生一台「设备」的硬件组合。

    同账号恒定（同一台机器不会今天 8 核明天 20 核）、不同账号大概率不同，
    与 machineId/sessionId 同口径。哈希用独立 salt（"hardware"），不与
    machine/session 的派生串扰；组合整表选取保证 cpu/memory/arch/osVersion
    之间的相关性合理。ideVersion/commit/releaseDate 是客户端版本对齐，
    不在这里派生、也不随账号变。
    """
    seed = "hardware:%s" % (uid or "anonymous")
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    cores, memory, arch, os_versions = _HARDWARE_PROFILES[
        int.from_bytes(digest[:8], "big") % len(_HARDWARE_PROFILES)]
    # osVersion 用哈希的另一段选，与组合选择去相关：同一组合的账号不会
    # 全部挤在同一个 build 上。
    os_version = os_versions[
        int.from_bytes(digest[8:16], "big") % len(os_versions)]
    return {"cpuCores": cores, "memorySize": memory,
            "arch": arch, "osVersion": os_version}


def get_desktop_fingerprint(uid: str, nickname: str = "", os_name: str = "win32", realm: str = "cn") -> dict:
    """生成上报事件所需的标准完整桌面端指纹。"""
    now = int(time.time() * 1000)
    hardware = _hardware_profile(uid)
    _linux = False
    try:
        import wb_identity as _ident0
        _linux = realm == "cn" and _ident0.cn_linux_identity_enabled()
    except Exception:
        _linux = False
    if _linux:
        os_name = "linux"
        hardware = dict(hardware, arch="x64", osVersion="6.8.0")
    try:
        import wb_identity as _ident
        _ver, _commit, _release = _ident.desktop_triple(realm)
    except Exception:
        _ver, _commit, _release = "5.13.1", "61cd03a9f38abd03b26b467a1606cd7ee9ebdf1b", 1796898248490
    return {
        "timezone": "Asia/Shanghai",
        "reportDelay": 2000,
        "userId": uid,
        "username": nickname,
        "userNickname": nickname,
        "product": "SaaS",
        "releaseDate": _release,
        "commit": _commit,
        "ideName": "WorkBuddy",
        "ideType": "WorkBuddy",
        "ideVersion": _ver,
        "machineId": derive_id(uid, "machine"),
        "sessionId": session_id(uid),
        "extName": "workbuddy-desktop",
        "extVersion": _ver,
        "os": os_name,
        "arch": hardware["arch"],
        "osVersion": hardware["osVersion"],
        "cpuCores": hardware["cpuCores"],
        "memorySize": hardware["memorySize"],
        "timestamp": now,
        "presentAt": now,
    }
