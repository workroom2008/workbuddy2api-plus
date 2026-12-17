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
docker compose pull && docker compose up -d   # 更新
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

## 三、客户端接入配置

- **Base URL**：`http://127.0.0.1:8788/v1`（局域网换宿主机 IP）
- **API Key**：看板「设置」中添加并绑定的 Key
- **模型名称**：`/v1/models` 列出的模型 ID（如 `deepseek-v4.1-flash`）

```bash
# Codex CLI / Responses API
export OPENAI_BASE_URL="http://127.0.0.1:8788/v1"
export OPENAI_API_KEY="你在看板设置中添加并绑定的API_Key"

# Claude Code / Anthropic Messages（实验性，网关端需 WB_ENABLE_ANTHROPIC_MESSAGES=1）
export ANTHROPIC_BASE_URL="http://127.0.0.1:8788"
export ANTHROPIC_API_KEY="你在看板设置中添加并绑定的API_Key"
```

## 四、常用环境变量

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `8788` | 网关监听端口 |
| `API_KEY` | 自动生成 | 初始 API Key，自动生成格式为 `sk-wb-plus-` + 32 位十六进制（共 43 字符）；看板配置多 Key 后优先由看板管理 |
| `TZ` | `Asia/Shanghai` | 时区 |
| `WB_DEPLOY_MODE` | `lan` | 部署模式：`lan` / `local` / `public` |
| `WB_MAX_PAYLOAD_BYTES` | `16777216` | 单请求体上限（字节，1–256 MB） |
| `WB_ENABLE_ANTHROPIC_MESSAGES` | `0` | 开启实验性 Anthropic Messages 转换 |
| `WB_BACKGROUND_MODEL_TARGET` | 留空 | 后台模型别名改写目标 |
| `WB_CA_BUNDLE` | 留空 | 自签根证书路径 |
| `WB_CN_CHAT_UPSTREAM` | 官方默认 | 国内版出站代理地址 |
| `WB_UPDATE_REPO` | `workroom2008/workbuddy2api-plus` | 检查更新的 GitHub 仓库 |
| `WB_AGENTS_HOME` | 留空（关） | 智能体挂载模式：指向挂进容器的目标配置 home（目录下含 `.dsh/` 等），开启后面板可直写该目录（保留属主与权限）；不设则远程只生成一键脚本 |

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

## 六、测试验证

```bash
python tests/run_all.py            # 全部套件
python tests/run_all.py realm      # 只跑名字里含 realm 的
```

- 275 个套件：209 个 Python + 66 个 JS；JS 需要 PATH 上有 `node`。
- CI（`.github/workflows/tests.yml`）跑同一条命令：Ubuntu Python 3.9 / 3.12
  与 Windows Python 3.12；推送 `v*` tag 时额外断言 tag == 源码版本。
- Docker 镜像由 `.github/workflows/docker-build-main.yml` 在 push main /
  打 tag 时自动构建推送 GHCR（`latest`、`sha-*`、tag 三种标签）。

## 七、版本更新记录

### Unreleased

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

## 八、致谢

- **[Sliverkiss/workbuddy2api](https://github.com/Sliverkiss/workbuddy2api)**：
  原始项目，成长任务逆向、设备指纹派生、调度器与 `reasoning_content`
  回填设计均源于此（原仓库已删库）。
- **[magpie-community/plugins · page-usage-board](https://github.com/magpie-community/plugins/tree/main/packages/page-usage-board)**
  （MIT，Copyright (c) 2026 magpie-usage-board contributors）：用量看板
  的模块布局与视觉语言参考/移植自该插件的 Usage Board；本仓库未引入其
  Node 服务与 ECharts，数据接本机既有 `/usage/*` 接口，图表为自有实现。
  面板默认主题为深色 Liquid Glass 液态玻璃（半透明材质、边缘高光、
  蓝青渐变），浅色同为液态玻璃，可在主题菜单切换回既有风格。

## 九、免责声明

本项目仅用于协议学习与个人开发测试，不提供任何商业服务或可用性担保。
因使用非官方客户端产生的账号风控、限制或封禁由使用者自行承担，
请优先使用官方客户端。凭证只保存在使用者自己的 `accounts/` 目录，
请勿把 8788 端口直接暴露到公网。
