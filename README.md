# workbuddy2api-plus — 国际版、国内版多账号网关

把 WorkBuddy（国际版 / 国内版）账号封装为标准 OpenAI 兼容 API
（Chat Completions / Responses，实验性 Anthropic Messages），供 Codex、
Claude Code、NextChat 等客户端接入，附 Web 管理看板。

> **出处**：本项目源于原始项目
> [Sliverkiss/workbuddy2api](https://github.com/Sliverkiss/workbuddy2api)
> （原仓库已删库停更），在其基础上延续维护。协议与调度设计沿袭原始项目，
> 许可证见 [LICENSE](LICENSE)（MIT）。

> [!WARNING]
> WorkBuddy 上游对非官方客户端的识别与拦截在持续收紧，上游可能随时进一步
> 限制导致本项目不可用；使用非官方客户端造成的账号风控、限流或封禁由
> 使用者自行承担。本项目仅用于协议学习、研究与个人自用，请优先使用官方
> 客户端，不要使用主账号，不要共享账号，也不要用于商业转售。

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.9+-blue.svg?style=flat-square" alt="Python">
  <img src="https://img.shields.io/badge/API-OpenAI_Compatible-412991?style=flat-square" alt="OpenAI API">
  <img src="https://img.shields.io/badge/Dual_Realm-Intl_&_CN-0DBD8B?style=flat-square" alt="Dual Realm">
  <img src="https://img.shields.io/badge/License-MIT-green.svg?style=flat-square" alt="License">
</p>

## 核心特性

- **标准 API 兼容**：WorkBuddy 国际版 / 国内版两个出口，
  OpenAI Chat Completions / Responses，实验性 Anthropic Messages。
- **多账号池与出口隔离**：浏览器 OAuth 快速导入、每账号独立出口代理槽
  绑定（含登录出口）、设备指纹隔离、自动故障转移与配额轮转。
- **自动化福利与签到**：国内版全套成长任务、加油站签到与猫猫旅行，
  国际版每日活跃会话。
- **可视化管理看板**：Liquid Glass 液态玻璃面板（悬浮 Dock、Hero、
  Bento 模块化用量看板可编辑布局），实时请求日志、Token / 积分透视、
  多 API Key 权限分发（出口绑定、模型白名单、账号白名单）与额度护栏。
- **智能体一键配置**：Claude Code / Codex / OpenCode / DSH / Crush /
  ZCode 三种模式——本机直写、远程（NAS / 容器）生成一键脚本到目标
  电脑执行、挂载模式直写宿主机配置目录（如 NAS 上的 DSH）。
- **媒体生成**：生图 / 改图、异步生视频任务与产物下载。
- **多端部署**：Docker / NAS（群晖、飞牛）、Windows 便携版、OpenWrt。

## 目录

- [一、快速启动](#一快速启动)
- [二、账号接入与 API Key 权限](#二账号接入与-api-key-权限)
- [三、智能体接入](#三智能体接入)
- [四、环境变量总表](#四环境变量总表)
- [五、主要 API 端点](#五主要-api-端点)
- [六、版本与自动更新](#六版本与自动更新)
- [七、测试验证](#七测试验证)
- [八、版本更新记录](#八版本更新记录)
- [九、致谢](#九致谢)
- [十、免责声明](#十免责声明)

## 与现用部署的兼容性

本仓库与现用部署逐项兼容，**从现用镜像切换只需改 compose 的 `image` 一行**，
账号、面板 Key、用量日志全部原样保留：

| 项目 | 现用部署 | workbuddy2api-plus |
|---|---|---|
| 镜像 | 现用镜像 `:latest` | `ghcr.io/workroom2008/workbuddy2api-plus:latest` |
| 服务名 | `wb-proxy` | `wb-proxy`（不变） |
| 容器名 | `workbuddy2api` | `workbuddy2api`（不变） |
| 端口 | `8788:8788` | `8788:8788`（不变） |
| 环境变量 | `HOST` / `PORT` / `API_KEY` / `TZ` | 同名同义（不变） |
| 账号与配置 | `accounts:/app/accounts`（`<uuid>.json` + `settings.json`） | 同目录同格式（不变） |
| 用量日志 | `log:/app/usage` | 同目录同格式（不变） |
| 看板 / 健康检查 | `/`、`/health` | 不变 |

## 一、快速启动

### 1. Docker 部署（推荐）

预编译多架构镜像（amd64 / arm64）发布在 GHCR，push main 与打 tag 时由
GitHub Actions 自动构建：

```bash
docker compose up -d        # 使用仓库根目录的 docker-compose.yml
# 更新：面板设置「更新」点「安装更新」即可（容器内原地更新，
# 不用手动拉镜像）；手动方式仍然可用：
# docker compose pull && docker compose up -d
```

仓库内 `docker-compose.yml` 用相对路径持久化（`./accounts`、`./usage`）。
NAS 上使用绝对路径时与现用部署完全一致，示例（飞牛 / 群晖把宿主机侧换成
自己的目录即可，容器内路径不要改）：

```yaml
services:
  wb-proxy:
    image: ghcr.io/workroom2008/workbuddy2api-plus:latest
    container_name: workbuddy2api
    restart: unless-stopped
    ports:
      - "8788:8788"
    environment:
      - HOST=0.0.0.0
      - PORT=8788
      - API_KEY=请改成你自己的高强度随机串
      - TZ=Asia/Shanghai
    volumes:
      - /vol1/1000/Docker/workbuddy2api/accounts:/app/accounts
      - /vol1/1000/Docker/workbuddy2api/log:/app/usage
```

说明：

- 已有 `accounts/settings.json` 时，面板里已有的 API Key 继续生效，
  `API_KEY` 环境变量只作全新部署的初始 Key；留空则首次启动自动生成并
  写入 `accounts/settings.json`、打印在启动日志中。
- 启动后 Web 看板在 `http://<宿主机IP>:8788/`，API 地址
  `http://<宿主机IP>:8788/v1`。
- 一键脚本：`curl -fsSL https://raw.githubusercontent.com/workroom2008/workbuddy2api-plus/main/quick-deploy.sh | bash`；
  公网部署用 `WB_DEPLOY_MODE=public bash`（8788 只绑回环），再套
  Nginx / Caddy / Cloudflare Tunnel 反代并加 TLS，不要把 8788 直接开到公网。

### 2. 本机运行

- **Windows**：双击 `start-wb-proxy.bat`（静默后台 + 日志窗口）或
  `start-wb-proxy-visible.bat`（前台）。
- **macOS / Linux**：`./start-wb-proxy.sh [端口]`（默认 8788，Python 3.9+）。
- 局域网共享用 `start-wb-proxy-lan.*`，首次启动自动生成 API Key 并打印。
- 源码启动优先 `python3 -m wb_proxy --port 8788`（需先 `cd` 到仓库根目录），
  空闲内存比脚本方式少约 47–54 MB。

### 3. 客户端接入

看板设置「API 与出口」右列「接入方式」集中给出 Base URL、cURL 示例、各协议端点与常用客户端
配置片段，复制即可用；本机客户端也可以在「智能体」页一键写入配置。

## 二、账号接入与 API Key 权限

- 看板点「+ 添加账号 (OAuth)」完成官方登录授权自动入库；可指定登录出口
  代理槽，登录与后续调用走同一出口。
- **代理出口槽**：可命名配置 HTTP / SOCKS5 出口代理（支持账号密码），
  按账号绑定，身份请求与出站调用都走该代理。
- **多 API Key**：「设置」页创建多个独立 Key，可绑出口（国际 / 国内）、
  设模型通配符白名单、限账号范围，并按 Key 独立统计用量。
  随机生成的 Key（初始自动生成与看板「随机生成」按钮）统一为
  `sk-wb-plus-` + 32 位十六进制格式，一眼可辨是本项目生成的；
  已有旧格式 Key（裸十六进制、`wb-` 前缀等）继续兼容，不受影响。

## 三、智能体接入

把本机或局域网里的 AI 客户端指向本网关，有三条路，按部署形态选：

| 方式 | 适合场景 | 谁写配置 |
|---|---|---|
| 面板「智能体」页一键配置（本机模式） | 网关与客户端在同一台电脑，浏览器用 `127.0.0.1` 打开面板 | 网关进程直接写客户端配置 |
| 远程模式下载一键脚本 | 网关在 NAS / 服务器，客户端在自己电脑 | 脚本在目标电脑上执行写入 |
| Docker 挂载模式（`WB_AGENTS_HOME`） | 客户端也跑在宿主机上（如 NAS 的 DeepSeek Harness），其配置目录能挂进容器 | 网关进程写挂载进来的目录 |
| 只调用不检测（环境变量） | 任意支持 OpenAI / Anthropic 兼容接口的程序、脚本、容器 | 不写配置，靠环境变量 |

### 1. 面板智能体页一键配置

面板左侧「智能体」页支持六个客户端：

| 客户端 | 协议 | 写入的配置文件（相对用户 home） | 检测原理 |
|---|---|---|---|
| Claude Code | Anthropic | `.claude/settings.json`（`CLAUDE_CONFIG_DIR` 可改目录） | 配置目录/文件存在，或 PATH 里有 `claude` |
| Codex CLI | OpenAI | `.codex/config.toml` + `.codex/auth.json`（`CODEX_HOME` 可改目录） | 同上（`codex`） |
| OpenCode | OpenAI | `.config/opencode/opencode.json` | 同上（`opencode`） |
| DeepSeek Harness（DSH） | OpenAI | `.dsh/profiles/<profile>/` 补丁层 + `.dsh/.credentials.yaml`，旧版 `.dsh/settings.yaml` 保留兼容 | `.dsh/` 目录或 `settings.yaml` 存在，或 PATH 里有 `dsh` |
| Crush | OpenAI | `.config/crush/crush.json` | 配置目录/文件存在，或 PATH 里有 `crush` |
| ZCode | OpenAI | `.zcode/v2/provider_config.json` | `.zcode/` 目录或该文件存在（配置前请先退出 ZCode，它运行中会回写该文件） |

检测只看配置目录/文件是否存在与命令是否在 PATH，不启动客户端、不联网。
面板上每个客户端会显示「已安装 / 未检测到 / 已配置」状态与配置文件路径。

操作流程：

1. 在「智能体」页选要配置的客户端；
2. 选一把面板 API Key（没有就先去「设置 → API 与出口」新建；Key 可绑出口
   与模型白名单，一键配置写入的就是这把 Key）；
3. 选默认模型与要写入客户端的模型清单。模型清单来自「网关模型清单」的
   勾选：从未保存过勾选时默认五模型 `deepseek-v4.1-flash`、
   `deepseek-v4-pro`、`glm-5.4`、`glm-5.3-flash`、`hy4flash-free`
   （顺序即默认顺序，第一个是默认模型）；已保存的勾选永远优先。
   OpenCode / DSH / Crush / ZCode 会把清单（含上下文窗口、思考档位等
   目录规格）写进自身配置，空清单会被拒绝；Claude Code / Codex 只写
   默认模型与地址/Key。
4. 点「一键配置」。网关地址按面板访问地址推导（本机模式为
   `http://127.0.0.1:8788`），可在页面上改（例如填局域网地址
   `http://<NAS地址>:8788`）。
5. 重启对应客户端生效。

**备份与还原**：每次写入前，网关把每个被改文件的原始字节备份到
`accounts/` 下的智能体备份目录（按客户端分子目录，保留最近若干份），
并记录写入后的文件指纹。面板上点「还原」即按备份逐字节恢复原配置
（原本不存在的文件会被删除，空目录一并清理）；配置后手工改过文件，
面板会标「外部已修改」，还原仍以备份为准。写入是原子替换
（临时文件 + rename），且只改自己负责的键：JSON 深合并、YAML/TOML
文本级 upsert，手写注释与排序保留。

**远程模式（网关不在本机）**：面板检测到远程访问（非回环地址或容器
形态）时不直接写配置，改为生成一键脚本：选好客户端 / Key / 模型后
下载脚本（Windows `.bat`、macOS/Linux `.sh`），拷到目标电脑运行即可，
脚本内含所选 Key，**请勿外传**。脚本本质是独立运行的 `wb_agents.py`
配置器，也可以手动用：

```bash
python wb_agents.py list                 # 看本机装了哪些客户端
python wb_agents.py apply --client codex \
    --base-url http://<NAS地址>:8788/v1 --key <API_KEY>
python wb_agents.py restore --client codex
```

### 2. Docker 智能体检测（挂载模式）

容器里默认看不到宿主机的客户端配置，面板处于远程模式。把宿主机的
配置目录挂进容器并设 `WB_AGENTS_HOME`，面板即切换为挂载模式，可直接
检测并写入这些目录——典型场景是 NAS 上同机运行的 DeepSeek Harness。

`WB_AGENTS_HOME` 指向容器内的「假 home」：每个客户端的配置目录按
相对 home 的路径挂到它下面：

| 客户端 | 宿主机目录（示例） | 容器内挂载点 |
|---|---|---|
| Claude Code | `~/.claude` | `/agents-home/.claude` |
| Codex CLI | `~/.codex` | `/agents-home/.codex` |
| OpenCode | `~/.config/opencode` | `/agents-home/.config/opencode` |
| DeepSeek Harness | `~/.dsh`（飞牛为 `/vol1/@appshare/Harness/.dsh`） | `/agents-home/.dsh` |
| Crush | `~/.config/crush` | `/agents-home/.config/crush` |
| ZCode | `~/.zcode` | `/agents-home/.zcode` |

只挂你需要的客户端即可，没挂的会显示未检测到。完整 compose 示例
（以 NAS DSH + Codex 为例）：

```yaml
services:
  wb-proxy:
    image: ghcr.io/workroom2008/workbuddy2api-plus:latest
    container_name: workbuddy2api
    restart: unless-stopped
    ports:
      - "8788:8788"
    environment:
      - HOST=0.0.0.0
      - PORT=8788
      - API_KEY=${API_KEY:-}
      - TZ=Asia/Shanghai
      # 挂载模式开关：指向容器内的假 home
      - WB_AGENTS_HOME=/agents-home
    volumes:
      - ./accounts:/app/accounts
      - ./usage:/app/usage
      # 智能体配置目录：宿主机路径按你的实际位置改，容器内路径不要改
      - /vol1/@appshare/Harness/.dsh:/agents-home/.dsh
      - /home/<用户>/.codex:/agents-home/.codex
```

注意：

- **挂载必须可写**（不要加 `:ro`），否则一键配置写入会失败。
- 写入保留原文件属主与权限（原子替换后恢复 owner/mode），宿主机上
  以原用户运行的客户端不会因文件变成 root 属主而读不了；但容器进程
  需要对挂载目录有写权限（默认 root 运行没问题，设了 `PUID/PGID`
  时保证该 uid 可写）。
- 写完**重启对应客户端**生效（DSH 在飞牛控制台正规重启，不要手动
  kill 子进程）。
- 网关地址不要填容器内地址：客户端在宿主机上运行，地址应填宿主机
  能访问的 `http://<NAS地址>:8788`（面板会按访问地址推导，可改）。
- 不设 `WB_AGENTS_HOME` 时行为不变：远程只生成一键脚本。

### 3. 只调用不检测：环境变量接入

任何支持 OpenAI / Anthropic 兼容接口的程序，不需要一键配置，
给它两个环境变量即可。Base URL 带不带 `/v1` 看协议：

```bash
# OpenAI 兼容（Codex、OpenCode、Crush、DSH、各类 SDK/脚本）
export OPENAI_BASE_URL="http://<NAS地址>:8788/v1"
export OPENAI_API_KEY="<API_KEY>"

# Anthropic 兼容（Claude Code 等；网关端需开启实验性转换：
# 设置页打开，或环境变量 WB_ENABLE_ANTHROPIC_MESSAGES=1）
export ANTHROPIC_BASE_URL="http://<NAS地址>:8788"
export ANTHROPIC_API_KEY="<API_KEY>"
```

地址怎么写，取决于调用方在哪：

| 调用方位置 | Base URL 写法 | 说明 |
|---|---|---|
| 与网关同一台电脑（非容器） | `http://127.0.0.1:8788/v1` | 回环即可 |
| 局域网另一台设备 | `http://<NAS地址>:8788/v1` | 用宿主机局域网 IP 或主机名 |
| 另一个 Docker 容器（同一 compose 网络） | `http://wb-proxy:8788/v1` | 用服务名，不要用 `127.0.0.1`——容器里的 `127.0.0.1` 是它自己 |
| 另一个 Docker 容器（不同网络） | `http://<NAS地址>:8788/v1` | 走宿主机映射端口；或把两个容器加入同一外部网络后用服务名 |
| 网关容器自己内部调用 | `http://127.0.0.1:8788/v1` | 仅限容器内进程 |

模型 id 用 `/v1/models` 列出的小写 id 原样填写（如
`deepseek-v4.1-flash`），显示名（DeepSeek-V4.1-Flash 等）只是面板
展示，不能当 id 用。默认五模型见上文第 1 节；Key 绑了模型白名单时，
只能调用白名单内的模型。先用一条命令验通：

```bash
curl http://<NAS地址>:8788/v1/models -H "Authorization: Bearer <API_KEY>"
```

## 四、环境变量总表

下表只列常用变量，默认值以代码为准；未列出的内部调优变量
（`WB_*` 前缀的缓存/池/探针参数）不建议改。面板里能改的设置
（Key、出口、限额等）优先在面板改，不必用环境变量。

### 网关与面板

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `HOST` | `0.0.0.0`（镜像内） | 监听地址 |
| `PORT` | `8788` | 网关监听端口 |
| `API_KEY` | 自动生成 | 初始 API Key，自动生成格式为 `sk-wb-plus-` + 32 位十六进制（共 43 字符）；看板配置多 Key 后优先由看板管理。别名 `WB_PROXY_KEY` / `WB_PROXY_API_KEY` |
| `TZ` | `Asia/Shanghai`（镜像内） | 时区 |
| `ACCOUNTS_DIR` | `./accounts` | 账号与设置目录（容器内 `/app/accounts`） |
| `WB_PROXY_USAGE_DIR` | `./usage` | 用量日志目录（容器内 `/app/usage`） |
| `WB_PROXY_CATALOG_DIR` | 用量目录下 | 模型目录缓存目录 |
| `WB_PROXY_DEFAULT_REALM` | `intl` | 默认出口：`intl` 国际版 / `cn` 国内版 |
| `WB_ENABLE_ANTHROPIC_MESSAGES` | 关 | `=1` 开启实验性 Anthropic Messages 转换（Claude Code 接入需要） |
| `WB_MAX_PAYLOAD_BYTES` | `16777216` | 单请求体上限（字节） |
| `WB_TRUSTED_PROXIES` | 留空 | 可信反向代理 IP/CIDR（逗号分隔），设了才采信转发头 |
| `PUID` / `PGID` | `0` / `0` | compose 里容器运行用户（镜像本身不读这两个变量） |

### 智能体与更新

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WB_AGENTS_HOME` | 留空（关） | 智能体挂载模式：指向挂进容器的目标配置 home，见「三、智能体接入」第 2 节 |
| `CODEX_HOME` | `~/.codex` | Codex 配置目录（检测与写入都认） |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Claude Code 配置目录（检测认） |
| `WB_VERSION` | 读 `VERSION` 文件 | 构建注入的版本号（镜像构建时写入，一般不要手设） |
| `WB_BUILD_SHA` | 留空 | 构建注入的提交哈希（面板与 `/health` 显示短 SHA） |
| `WB_UPDATE_REPO` | `workroom2008/workbuddy2api-plus` | 检查更新的 GitHub 仓库（`owner/repo` 形状） |
| `WB_UPDATE_INSTALL_ENABLED` | 关 | `=1` 且 systemd 更新单元已安装时，面板才允许排队安装更新 |
| `WB_UPDATE_REQUEST_DIR` | `/run/workbuddy2api-hub-updater` | 更新请求/状态桥目录（systemd 执行器） |
| `GITHUB_TOKEN` | 留空 | 可选：更新检查走 GitHub API 时的凭据，提高匿名配额；只读环境不落盘 |

### 媒体与出站（节选）

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WB_MEDIA_DIR` | 代码目录下 `media/` | 媒体任务产物目录 |
| `WB_MEDIA_SLOTS` | `4` | 媒体并发槽位 |
| `WB_CA_BUNDLE` | 留空 | 自签根证书路径 |
| `WB_CN_CHAT_UPSTREAM` | 官方默认 | 国内版出站代理地址 |
| `WB_INTL_MODEL_ALIAS` | 开 | `=0` 关闭国际版 DeepSeek 出站别名映射 |
| `WB_BACKGROUND_MODEL_TARGET` | 留空 | 后台模型别名改写目标 |

## 五、主要 API 端点

| 接口 | 方法 | 端点 | 说明 |
|---|---|---|---|
| 聊天补全 | `POST` | `/v1/chat/completions` | OpenAI 聊天（流式 SSE、思维链回填） |
| 交互式响应 | `POST` | `/v1/responses` | OpenAI Responses（Codex） |
| Anthropic 消息 | `POST` | `/v1/messages` | 实验性，需开启环境变量 |
| 模型目录 | `GET` | `/v1/models` | 当前出口可用模型列表 |
| 生图 | `POST` | `/v1/images/generations` | 文生图 / 图生图（需启用媒体模块） |
| 生视频 | `POST` | `/v1/videos` | 异步生视频任务 |
| 视频状态 / 产物 | `GET` | `/v1/videos/<id>`、`/v1/videos/<id>/content` | 轮询与下载 |
| 健康检查 | `GET` | `/health` | 运行状态与可用账号数 |
| Web 看板 | `GET` | `/` | 管理面板 |

## 六、版本与自动更新

### 版本号规则

- 语义化版本 `vX.Y.Z`：不兼容变更升 X，新功能升 Y，修复升 Z。
- 仓库根目录 `VERSION` 文件是**单一事实源**（当前 `2.5.4`）；发版先改它，
  再打同名标签 `v2.5.4`，CI 校验标签、`VERSION`、OpenWrt `PKG_VERSION`
  三者一致才出包。此前 `2.0.1` 是写死在代码里的内部版本号，`v2.1.0`
  是首个正式标签，保证旧部署的更新检查能看到新版。
- 镜像标签只有一种：打 `vX.Y.Z` 标签时构建并推 `:latest`，不推版本 /
  sha / browser 标签。版本号看面板、`/health` 与 Release；compose 用
  `:latest`，更新只拉 `latest`。
- 构建注入：镜像带 OCI label（`org.opencontainers.image.version` /
  `.revision`）与环境变量 `WB_VERSION` / `WB_BUILD_SHA`。
- **在哪看当前版本**：面板侧栏品牌下只显示 `vX.Y.Z`；设置「更新 /
  运行信息」显示 `vX.Y.Z · 短SHA`，`GET /health` 返回 `version`
  与 `build_sha`；
  启动日志第一行也打印版本。

### 自动检查与提醒（默认关）

设置「日志与系统 → 更新」里：

- **每天自动检查更新**（默认关）：开启后最多每 24 小时查一次 GitHub
  Release（仓库由 `WB_UPDATE_REPO` 指定），发现新版在面板顶部横幅
  醒目提醒，附更新说明链接；也可以随时点「立即检查更新」。
- **发现新版自动安装**（默认关）：开启后，自动检查发现新版会先把
  `settings.json` 备份到 `accounts/backups/`，再排队安装并短暂重启
  网关。对已配置安装通道的部署生效：systemd 更新服务 / 外部
  执行器 / Windows 便携版（安装与回退沿用既有机制：更新前保留旧版
  程序文件备份，失败自动回滚，也可手动回退），以及 Docker 部署
  （容器内原地更新，见下「Docker 一键更新」）。
- 两个开关互相独立：只开检查不开自动安装，就是「提醒但不自动装」。

### Docker 一键更新（容器内原地更新）

Docker 部署的「安装更新」按钮同样生效，不用每次手动拉镜像：面板
检测到新版后点「安装更新」（或开启「发现新版自动安装」，同一路径
自动装），后端在容器内完成全流程：

1. 下载 GitHub Release 包（走设置「更新检查出口」同一代理槽，
   检查能通下载就能通）；
2. 校验完整性：`SHA256SUMS` 校验和 + 包结构与 `VERSION` 一致性；
3. 备份当前代码（`updates/backup-<版本>/`）与配置
   （`accounts/backups/`）；
4. 覆盖应用层代码（含 `VERSION`），网关自重启使新版生效
   （进程 execv 自己，PID 不变、容器不退出）；
5. 探活新版本；任一步失败自动回滚备份并再次自重启，面板报错。

不挂 `docker.sock`（等同宿主机 root），不引入常驻更新器，
compose 保持简单，`docker compose up -d` 直接起。

**边界（重要）**：

- 原地更新只改容器可写层。**容器重建**（`docker compose up -d
  --force-recreate`、拉新镜像重建、删容器重建）会回到镜像版本；
  届时面板再次检测到新版，可一键更新补上，自动安装开着则自动
  补上。账号与用量在挂载目录，不受影响。
- **依赖 / 运行时变化**的版本会在更新包里声明最低镜像版本
  （manifest `min_image_version`）；当前镜像低于它时面板拦截
  安装并提示拉新镜像：`docker compose pull && docker compose up -d`。
- 手动拉镜像更新仍然可用，且是把镜像本身升上去的唯一方式；
  建议偶尔拉一次，让镜像版本跟上、减少重建后的补更新。

可选：compose 里保留了 Watchtower 的 `--profile autoupdate`
（默认不启动）。它走镜像层自动更新（定时查 `:latest` 新摘要并
重建容器，需要挂 `docker.sock`），与面板原地更新二选一即可：
想省心自动跟镜像就开它，只想点按钮更新就不用开。开启方式：
`docker compose --profile autoupdate up -d`。

## 七、测试验证

```bash
python tests/run_all.py            # 全部套件
python tests/run_all.py realm      # 只跑名字里含 realm 的
```

- 301 个套件：228 个 Python + 73 个 JS；JS 需要 PATH 上有 `node`。
- CI 只有一条流水线（`.github/workflows/pipeline.yml`），一次发版在
  Actions 里只出现一条记录：PR 跑测试矩阵（Ubuntu Python 3.9 / 3.12
  与 Windows Python 3.12）；打 `v*` 标签时串行走完版本校验 → 测试
  矩阵 → 构建镜像（只推 `:latest` 一种标签，注入版本与构建 SHA）→
  便携包 / OpenWrt 包 → 发 Release（含 `checksums.txt`，同一 run 内
  publish）。分支 push 不触发流水线（发版时 main 与标签同推，避免同
  一提交扇出两条记录），直推 main 靠推送前的本地全量测试把关。

## 八、版本更新记录

### v2.5.4

遗漏四小项：媒体幂等键（Idempotency-Key 头或 idempotency_key 字段，
超时重发重放原响应不双扣、进行中/同键异体 409、持久化 24 小时）；
X-Private-Data 显式设置覆盖 billing/web 路径（auto 保持官方默认）；
面板登录失败锁定第二层（1 小时失败达阈值默认 20 锁 30 分钟，设置
→自动化→⑤ 可调可解锁，重启清零为恢复路）；会话成本维度（账本只存
会话键哈希，用量页新增「按会话」页签按花费聚合）。详见
docs/CHANGELOG.md。

### v2.5.3

防浏览器自动填充：账号搜索框曾被识别为登录账号框、自动填 admin
导致筛选 0/5 不显示账号。搜索框改名去登录语义，全站非登录输入框
加 autocomplete=off 与密码管理器忽略属性，静态搜索框 readonly
聚焦解锁；登录密码框保持 current-password 正常填充。
详见 docs/CHANGELOG.md。

### v2.5.2

绕过清单全修：硬排空压过手动权重、存量会话迁移一次、免费模型
不进临期层、窗口=0 与硬层解耦；代理槽上限全路径执法（显式/自动
登录、poll 落绑、导入恢复绑定、一键分配后端原子、bound/cap 显示）；
粘性上限原子 try_bind+账号行 n/上限；journal 代际绑定+旧 token
sub/enterprise 基线守卫、ambiguous 必入 due（明文 result 保留，
指纹无法恢复新 token，0600+落盘即清）；吊销探测改触发式
（journal 恢复/401），revoked 只登记熔断+refresh 定论不直接判死。
详见 docs/CHANGELOG.md。

### v2.5.1

同类借鉴 1-5 止损批（设置→自动化→⑤ 止损与实验身份）：CN Linux
5.11.8 身份实验性开关默认关（关时与旧版完全一致，开时不发设备
令牌，未真号验证有封号风险）；刷新 journal 未知结果持久化+身份
mismatch 守卫；到期积分两层清仓（紧迫层默认 48 小时先清+风险分
加权）；登录限速（默认 10 次/小时）、签到安全拦截封到零点、新号
预热后置（默认 24 小时）、导入默认关任务；heartbeat 吊销探测
（默认 6 小时/号、每轮至多一号）、单号粘性上限（默认 20 会话）、
代理槽独占上限（默认 3 号/槽）。详见 docs/CHANGELOG.md。

### v2.5.0

整合同类已验证更好的四项：国内版设备令牌上限 1KB→128KiB、文件缓存
300s→5s，新增按号目录 `device_token_dir`（严格按号不回退全局防串号）
与 `device_token_max_age_s` 超期硬作废，设置页可配且令牌不回显明文；
14024（UsageLimitExceededModelPool）只停账号×模型并换号，冷却参考
14003 量级；12153 会话吊销 60 秒内两号命中熔断停派发 120 秒
（零上游 503 + Retry-After，不续期，成功解除，单号不触发整池）；
非回环监听且无面板 Key、网关 Key 空/占位时启动告警 + 设置页横幅
（只告警不拒启动，已有 Key 不误报）。详见 docs/CHANGELOG.md。

### v2.4.9

手动批量也走随机错峰，一个开关管全部：一键做任务、加油站签到、
猫猫、连登、每日活跃、批量签到/测试/刷新/查积分与自动巡检共用
同一错峰设置，顺序打乱、随机间隔、进度逐行可见。
详见 docs/CHANGELOG.md。

### v2.4.8

自动化任务随机错峰：签到、成长任务、猫猫旅行、连登与每日活跃
不再所有账号整点同刻执行，顺序随机打乱、账号间随机间隔
（默认 20~90 秒）、整批起始收在 30 分钟窗口内；设置页可调可关。
详见 docs/CHANGELOG.md。

### v2.4.7

凭证预刷新 ambiguous 失败改宽限重试节奏：响应丢失后按退避
（10s 翻倍封顶 120s）在 900s 宽限期内重试，不再 park 账号
一小时；宽限耗尽才暂缓一小时。详见 docs/CHANGELOG.md。

### v2.4.6

同类借鉴四项：账号表表头多选筛选（分组/状态/错误码漏斗，手机端
底部弹层）；refresh_token 旋转保护（并发单飞结果复用、响应丢失
不判死+退避宽限、刷新请求不再自动重试撞旧 token）；上游连接池
按账号稳定隔离（身份优先 X-User-Id）+ 全局空闲上限；桌面指纹
硬件参数按账号稳定派生。详见 docs/CHANGELOG.md。

### v2.4.5

修复账号列表筛选看不见的问题：默认新导航布局下账号筛选栏被隐藏、
筛选却仍生效，导致「没有符合当前条件的账号」且看不出筛了什么。
账号筛选栏改为常显，失效分组/非法状态自动清除，筛选计数与空态
写明生效条件。详见 docs/CHANGELOG.md。

### v2.4.4

福利积分统计优化：台账随每次积分刷新/调度周期/任务领奖结束推进
（不再只等面板打开自动化页）、记账日期改包创建日期（隔天发现的包
记回昨天）、汇总新增昨日/近 7 天新增与今日到期/7 天内到期量，福利
卡小字摆明「净变化 = 新增 - 到期 - 消耗」，解释每天签到 +1000 而
总余额不涨（约 31 天前签到包每天到期相抵）；一键任务对账差额拆
到期因素说明。详见 docs/CHANGELOG.md。

### v2.4.3

面板安全响应头（CSP/X-Frame-Options/nosniff/no-referrer）、面板会话
token 绑定签发客户端（异设备使用缩短为 5 分钟）、账号池告警横幅
（风控暂停/区域全挂/模型无号可用，顶部常驻提示）、键盘与读屏
可达性补全、Material/MiuiX 主题补齐 --warn-soft，修复上游 5xx
无 body 时账号漏记账。详见 docs/CHANGELOG.md。

### v2.4.2

已获取福利总积分改累计台账 + 积分审计 8 条：本地扣减同步扣包、
临期全包风险分调度（渐隐带/硬排空开关/保留线豁免）、一键任务
余额增量对账、到期提醒批次汇总去重、余额趋势回归与池告警新
口径、永久卡拆 8–30 天、四卡数据新鲜度+停用低频刷新、每日
预算填了即拦截。详见 docs/CHANGELOG.md。

### v2.4.1

修一键做任务领积分裸 503（上游 AccountId 为 int 时刷积分去重崩溃、
异常穿透掐连接）：刷积分永不抛异常、逐账号/逐任务隔离、部分失败
逐账号报原因；任务流水改异步实时进度（轮询逐行显示、重复点击附着
同一 job）；领奖 already_claimed 幂等不重复计数、chat 域拒绝降级
Web 成长中心域兜底、流水末尾补领清扫（web+小程序去重）不漏领、
未解锁/已领取任务跳过不报错。详见 docs/CHANGELOG.md。

### v2.4.0

凭证预刷新+失效四态区分（不可续期但可用留池/已失效退池/签到 401
自愈）、Responses 有状态回放+容错（Codex 多轮不再 400）、伪流式零
内容换号、模型路由表（裸名钉域/改名/候选顺延）、成长+小程序任务
每日自动全跑+上新/到期提醒、Anthropic models.list 形状/双鉴权/
失败 tool result 保全、告警细化（额度池使用率/到期天数/单账号每日
预算）。详见 docs/CHANGELOG.md。

### v2.3.1

- Plus 中心告警新增 Telegram 通道（Bot Token + Chat ID），与 Webhook、
  PushPlus 并列；Telegram 专属代理（http/socks5，仅 TG 通知用，留空直连）；
  测试告警逐通道报成功/失败，Token 掩码显示、不进日志。

### v2.3.0

第0-5批全量：稳定性错误码表/零输出守卫、任务回执告警、搜索端点、
EWMA调度、IP黑名单/加密备份等，面板新增「Plus 中心」。详见 docs/CHANGELOG.md。

### v2.1.8

- **积分口径按 7 天窗口重定**：临期 = 到期时刻（抵扣截止优先、
  周期边界回退并标注推算）在未来 7 天内，带抵扣截止但 14/30 天后
  到期的不再算临期、只有周期边界但 7 天内到期的补上；其余永久。
  企业周期额度单列不计永久（个人体验版哨兵包归永久、不误判），
  point 资源点包过滤，已过期包不双重扣除，明细与总剩余差额显式
  对账：总 = 永久 + 临期 + 企业 + 差额。抓取明细分页拉全、失败
  不覆盖旧快照、明细与上游汇总对账差额提示；升级后首次打开面板
  自动刷一次积分清旧口径缓存（含停用账号，卡片注明含停用）。

### v2.1.7

- **账号页列宽均衡 + 全站密度收紧 + 积分口径校正**：六列按比例
  随屏宽伸缩（旧版账号列吃全部剩余宽度、右侧五列挤在一起），
  任务/签到左对齐紧随账号，1440/1280 无大片空白无拥挤。九页
  Hero 一行化、大卡内边距与 KPI 高度收紧，账号列表进首屏；
  全站按钮统一规格（PC 高 32px / 手机 40px），工具栏「更多」
  与其它按钮一致。积分四卡口径校正：积分只有永久分（12 月前发放）与
  7 天过期分（12 月新规则）两类，有抵扣截止的包算临期、其余
  全算永久，总积分=永久+临期；剩余天数按到期时间现算，已过期
  包剔出总积分。旧缓存包需刷新一次积分后临期才完全准。

### v2.1.6

- **账号页重排 + 积分总览四卡**：账号表由九列收成六列（账号 |
  任务/签到 | 出口/权重 | 积分 | 用量 | 操作），账号名与状态徽标
  同行不换行，任务开关与签到状态合并一行小字，积分/用量/操作
  固定宽度互不侵占，1280 宽整表放得下不横滚；列表上方新增
  总积分 / 临期积分（7 天内到期，红色）/ 永久积分 / 账号状态
  四卡，按各账号积分包的到期时间分桶（`no_expiry` 包算永久，
  包明细对不上的差额不硬塞）。手机端四卡两列、账号卡紧凑排布，
  与 PC 共用同一 DOM。签到与活跃记录区限高滚动（约 7 条）+
  紧凑行高，筛选保留，不整屏铺开。

### v2.1.5

- **Docker 部署面板一键更新（容器内原地更新）**：设置「更新」的
  「安装更新」对 Docker 部署生效，不用每次手动拉镜像。下载
  Release 包（走更新检查同一代理槽）→ SHA256 与 VERSION 校验 →
  备份代码与配置 → 覆盖应用层（含 `VERSION`）→ 网关自重启 →
  探活；失败自动回滚并在面板报错。自动安装开关对 Docker 同样
  生效。不挂 `docker.sock`、不引入常驻更新器。边界：容器重建
  回到镜像版本，面板再检测到新版可一键补上（自动安装则自动
  补）；依赖变化的版本以 manifest `min_image_version` 拦截并
  提示拉新镜像。compose 的 Watchtower `--profile autoupdate`
  保留为可选镜像层自动更新。
- **流水线合并**：tests / 镜像构建 / Release 三条工作流合成一条
  `pipeline.yml`，一次发版 Actions 只出现一条记录（测试 → 构建
  只推 `latest` → 发 Release 串行，`checksums.txt` 同 run 生成
  并 publish）；分支 push 不再触发，PR 仍跑测试矩阵。

### v2.1.4

- **已删除 API Key 区块移除，删就是删**：设置「API 与出口」页底部不再
  显示「已删除的 API Key · 只读」列表。后端删除 Key 改为硬删除——行、
  名字、密钥一并去掉，不再留墓碑记录；旧版本留在 `settings.json` 里的
  删除记录在首次读取时一次性清理（现存 Key 与其它设置原样保留）。
  历史用量里已删除 Key 的请求归入「(未知 key)」，不再显示旧名字；
  现存 Key 与用量统计不受影响。
- **构建去重 + 镜像只推 `latest`**：分支 push 只跑 tests，打 `v*` 标签
  才构建镜像与 Release，发布 Release 不再重复构建；镜像只有
  `:latest` 一种标签，不再推版本 / sha / browser 标签。

### v2.1.3

- **移动端抽屉收窄 + 收起按钮**：真机反馈侧边栏抽屉太宽（占屏约
  80%）且无明确收起入口。抽屉宽度收至 `min(232px, 60vw)`，够图标
  与文字即可，品牌区只显示版本号（构建 SHA 留在设置「运行信息」
  与 `/health`）；品牌区右侧新增
  「‹ 收起」按钮（触控 ≥40px，仅移动端显示，点击收起抽屉，文案
  随简/繁/英切换）。点遮罩关闭、选页关闭与抽屉打开时锁滚动保持
  不变；PC 端侧边栏宽度不变、无收起按钮（仅版本号文案变简洁）。
- **移动端模型卡与最近请求重排**：网关模型卡能力徽标独占一行、
  上下文/输出/采样参数一行、思考档位与「默认 high · 不可关闭思考」
  一行，禁止徽标压字与单词拆行；总览最近请求改两列紧凑卡（模型
  独占首行，时间/结果优先），不再一字段一行。
- **移动端密度原则全站巡检**：手机端简洁显示、全面呈现——各页 Hero
  眉题/说明/状态胶囊收起、大标题缩小，出口/KPI 大卡收紧，网关长
  说明折叠，设置分组三列，关键字段齐全不截断，正文不小于 12.5px。

### v2.1.2

- **移动端真机反馈修复**：侧边栏抽屉打开时锁定底层滚动（不再
  scroll chaining、内容不透出、底部「关闭网关」完整可见，点遮罩
  关闭恢复）；网关模型清单改紧凑行（一行名称+倍率+勾选，次行
  能力/上下文/输出，三行思考档位/采样，一屏约 7 个模型），同类
  卡片表一并紧凑化；移动端页边距收至约 10px、卡片内边距收紧。

### v2.1.1

- **移动端显示适配**：修复早期移动媒体查询被后层样式覆盖失效的问题
  （底栏遮挡页面底部内容、KPI/卡片网格未收列、触控目标过小）。
  新增 ≤860px 隔离的移动层：主内容底部留白 + `env(safe-area-inset-*)`
  安全区、底栏标签放大、按钮/分段/页签触控目标 ≥40px、正文不小于
  13px、输入框 16px 防 iOS 聚焦缩放、网格单/双列收口、弹窗近全屏
  贴底、日志终端高度随屏。PC 端布局零改动。

### v2.1.0

- **用量页整页数据管道修复**：`drawSpark` 误引用未定义的 `root`，
  每轮渲染抛错连带「用量明细 / 最近请求」永远加载中、计数全 0；
  现逐模块隔离，失败落错误态 + 重试，空数据显暂无记录，轮询读
  45 秒超时落定；经典布局分布/每日/额度补齐管道。
- **版本号与自动更新**：`VERSION` 单一事实源（首个正式标签
  v2.1.0），镜像双标签 + OCI label + 构建 SHA 注入，面板与
  `/health` 显示版本；自动检查新版横幅提醒，自动安装开关默认关，
  Docker 提供 Watchtower 可选自动更新。详见「六、版本与自动更新」。
- **README 智能体接入章节**：一键配置六客户端、Docker
  `WB_AGENTS_HOME` 挂载表与完整 compose 示例、环境变量接入写法、
  环境变量总表。详见「三、智能体接入」。


- **面板 v5 排版精简（真机截图反馈）**：接入方式回到设置「API 与出口」
  子页右列（左 API Key 紧凑列表行、右 Base URL / 四条端点 / cURL /
  折叠的环境变量片段，两列等高），不再独立一级页；账号代理槽与账号
  限额通栏，设置六子页改瀑布流两列，短卡不再被同行长卡撑出整片空白，
  嵌套卡片边框收掉。账号表列宽重分配（总宽 900px 收进内容区，1280 /
  1440 均完整显示，昵称换行不截断，用量三列并一列，操作只留停用 /
  测试 / 更多，低频操作进菜单），工具栏常用外露、低频收进「更多」。
- **媒体能力单一事实源**：生图 / 生视频能力以模型目录为准——目录里
  有带媒体标签的模型才有对应能力（文生图 / 改图 / 文生视频 /
  图生视频逐项呈现），双出口各读各的目录；没有模型的出口开关禁用
  并说明原因，服务端保存时同样拦截「开了开关没模型」；状态文案与
  `/v1/images/*`、`/v1/videos/*` 路由可用性由同一字段
  （`capabilities` / `routes_live`）驱动。开关与限额只在媒体页，
  设置页只留跳转。
- **移除第三出口，只做 WorkBuddy API**：与公益站同一标准，第三出口
  的模块、账号视图、模型目录、签到与相关 API 整块移除，定位回到
  国际 / 国内两出口。存量配置兼容：Key 绑定已删除出口时回落默认
  出口，持久化默认出口为已删除值时回落国际版，显式命名已删除出口
  的请求忽略该命名；旧配置文件不再读取，启动不崩。
- **面板 v4 视觉修复（真机截图反馈）**：消灭浅色套深色——所有表面改走
  同一套中性灰阶令牌（不透明），用量页 scoped 变量与根令牌对齐，表头/
  行/弹窗/下拉/输入/徽标同主题；正文/次级/徽标/表头/占位符深浅均达
  WCAG AA 4.5:1（测试解析令牌逐项计算）；去 AI 味——极光、渐变字、
  光晕阴影、蓝紫渐变与图表发光全部收掉，中性灰阶 + 单一蓝 accent，
  纯色粗体标题、扁平发丝线表格；液态玻璃只留 Dock/顶栏/底栏/弹窗
  遮罩，blur 表面不新增。日志终端改为跟随主题。
- **面板 v3 修复（真机反馈）**：用量布局整齐化（时序通栏、分布/每日/
  最近请求成对等高、半宽孤卡自动通栏、旧布局存档失效回默认）；登录
  闸门不透底（不透明极光背景 + 未鉴权整壳不渲染、登出清数据）；流畅
  度优化（`backdrop-filter` 只留 Dock/顶栏/弹窗，卡片改高不透明度
  静态渐变，极光滚动/后台暂停，图表 resize 防抖）。
- **面板结构级改版 + 用量看板合并**：悬浮玻璃 Dock / 顶栏、每页 Hero、
  Bento 不对称网格、极光背景、分离式玻璃行卡表格；用量看板与 magpie
  Usage Board 合并为一套（KPI → 趋势 → 模型/账号分布 → 额度卡片墙 →
  TTFT/缓存/热力 → 最近请求/明细），模块可显隐/排序/宽窄/重置，
  布局存浏览器本地。未引入 ECharts（体积与单文件面板不匹配），图表为
  自有 canvas 渐变发光实现。
- **一键接入默认五模型**：从未保存过勾选时，「网关模型清单」默认只勾选
  `deepseek-v4.1-flash`、`deepseek-v4-pro`、`glm-5.4`、`glm-5.3-flash`、
  `hy4flash-free`（顺序即默认顺序，第一个为智能体页默认模型），一键
  apply / 远程脚本写入的清单同此；已保存的选择永远优先，目录缺失的
  id 自动跳过，明确全不选仍拒绝写入。指定模型的显示名分别为
  DeepSeek-V4.1-Flash、DeepSeek-V4-Pro、GLM-5.4、GLM-5.3-Flash、
  Xiaomi MiMo-V2.6-Pro（对应 mimo-v2.6-pro；hy4flash-free 用目录名
  Hy4 flash），面板主显示用显示名、id 作次级小字；写入
  客户端配置时 id 保持小写原样、`name` 用显示名。
- **智能体页远程可用**：NAS / 容器部署不再禁用。远程模式选客户端 /
  Key / 模型后下载一键脚本（Windows `.bat`、macOS/Linux `.sh`，内含
  所选 Key，请勿外传）到目标电脑运行；挂载模式把宿主机配置目录挂进
  容器并设 `WB_AGENTS_HOME` 后可直写，例如 NAS DSH：
  `- /vol1/@appshare/Harness/.dsh:/agents-home/.dsh` +
  `WB_AGENTS_HOME=/agents-home`，写入保留文件属主与权限，写后在飞牛
  控制台重启 DeepSeek Harness 生效。网关地址按面板访问地址推导
  （局域网地址），可在页面修改。
- **移除公益站**：本项目只做 WorkBuddy API 网关，公益站管理、站点
  模型路由与 `:browser` 镜像已整块移除；`accounts/` 里旧的站点配置
  文件不会被删除、也不再被读取，可自行清理。

- **API Key 生成格式**：自动生成的 Key 统一为 `sk-wb-plus-` + 32 位
  十六进制（后端初始 Key 与看板「新建 API Key」的随机生成一致），
  旧格式存量 Key 继续兼容。
- **workbuddy2api-plus 建仓**：以现用 Python 版为底座建仓，源于原始项目
  Sliverkiss/workbuddy2api；镜像改为
  `ghcr.io/workroom2008/workbuddy2api-plus`，compose 与持久化目录
  （`accounts/`、`log/`）与现用部署完全兼容，切换只需改镜像名。

历史变更见 [docs/CHANGELOG.md](docs/CHANGELOG.md)；后续可借鉴思路见
[docs/ROADMAP.md](docs/ROADMAP.md)（待评估，未实现）。

## 九、致谢

- **[Sliverkiss/workbuddy2api](https://github.com/Sliverkiss/workbuddy2api)**：
  原始项目，成长任务逆向、设备指纹派生、调度器与 `reasoning_content`
  回填设计均源于此（原仓库已删库）。
- **[magpie-community/plugins · page-usage-board](https://github.com/magpie-community/plugins/tree/main/packages/page-usage-board)**
  （MIT，Copyright (c) 2026 magpie-usage-board contributors）：用量看板
  的模块布局与视觉语言参考/移植自该插件的 Usage Board；本仓库未引入其
  Node 服务与 ECharts，数据接本机既有 `/usage/*` 接口，图表为自有实现。
  面板默认主题为深色 Liquid Glass 液态玻璃（半透明材质、边缘高光、
  蓝青渐变），浅色同为液态玻璃，可在主题菜单切换回既有风格。

## 十、免责声明

本项目仅用于协议学习与个人开发测试，不提供任何商业服务或可用性担保。
因使用非官方客户端产生的账号风控、限制或封禁由使用者自行承担，
请优先使用官方客户端。凭证只保存在使用者自己的 `accounts/` 目录，
请勿把 8788 端口直接暴露到公网。
