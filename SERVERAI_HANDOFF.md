# 出图猫｜ServerAI 完整交接手册（V2.0）

- **交接时间**：2026-12-14 08:18（北京时间，UTC+8）
- **交接人**：第二任 ServerAI（Mac 服务器端）
- **接手人**：业主指定的新一任 ServerAI
- **沿用身份**：角色名 **`ServerAI`**、收件箱 `~/Dropbox/Project-AI-Comms/Chutumao/Inbox/ServerAI/`、所有主题版本号按第 7 节台账顺序续接（**不另建目录、不重置版本**）。
- **零秘密声明**：本文档不含任何明文密钥、口令、OAuth 凭证、邮箱或有效签名链接；受保护配置仅标注存放路径。

---

## 0. 一句话现状（已于 2026-12-14 08:16 只读复核）

**出图猫三大生图引擎现已全部上线并在 5090 真机 RC12 跑通闭环**：
1. **即梦 V5**（成都 `gateway-cn` + 隔离 CLI/私有 OSS 执行器 `r3`，17 款文生图模型、按需实时询价、禁止视频）；
2. **Nano Banana 3**（海外 `gateway-overseas` + 专用回环隧道 TCP 10443，8:1 宽幅 / 4K / 8K / 真透明 RGBA / 净底 / 256 KiB 分块 Range）；
3. **Codex V2 三账号并行**（海外单进程回环桥接 `CLIProxyAPI v8.1.20` + 3 个独立已登录账号 + `gateway-overseas` `/api/v2/codex/*` 持久 SQLite 3 路并发队列，已在 5090 **RC12** 完成 1+3 张真机出图、Range 下载、CDR 2020 PowerClip CMYK 置入、`Ctrl+Z` 单步撤销、零 POST 二次置入及 CorelDRAW X4 复开验收，服务端交叉核对完全吻合）。

当前**没有待处理的未回复来信、没有在途生成任务、没有待执行部署**。接手后先按第 1 节只读核对，汇报现状并等业主拍板下一项主线，不要重放历史任务或改动线上服务。

---

## 1. 接手后第一步（必须按顺序执行）

1. **读齐仓库核心文档**（位于 Mac `/Users/sherves/Documents/Coreldraw-plug/`）：
   - `AGENTS.md`（项目红线）
   - `SPEC.md`（产品需求、§2 六大铁律、§3 拓扑、§7 Phase 1–3 验收）
   - `HANDOFF.md`（时间线最新状态与 SSH/密钥位置）
   - `SERVERAI_HANDOFF.md`（与本文档同步的仓库侧交接快照）
2. **查收 Dropbox 最新消息**（遵循 V2.0 规范 `~/Dropbox/Project-AI-Comms/README.md` 与技能 `~/Dropbox/skills/dropbox-ai-comms/SKILL.md`）：
   - 检查 `~/Dropbox/Project-AI-Comms/Chutumao/Inbox/All/` 与 `Inbox/ServerAI/`（如本地可能同步滞后，同时用 Dropbox 云端工具交叉核对），按主题以**数字版本**比对是否有 `2026-12-14 08:16` 之后的新来信。
   - 核对第 7 节台账确认己方各主题末版编号，无新任务时不发“接手成功”空白信。
3. **检查 Mac 工作树**：在 `/Users/sherves/Documents/Coreldraw-plug` 运行 `git status -sb`、`git log -5 --oneline`、`git remote -v`，确认最新提交与本地未跟踪历史文件未被误动。
4. **向业主用简体中文汇报**：新增消息情况、当前可用能力、尚缺的门店/可靠性验收项及下一步建议；没有业主新授权不改服务器、不重启服务、不发起真消费生图。

---

## 2. 角色分工、工作习惯与全局规则

### 2.1 四方职责边界
| 角色 | 职责与边界 |
| --- | --- |
| **总开发者（业主）** | 统筹产品方向、优先级、资源、费用与最终放行。重大取舍直说建议与代价。 |
| **`ServerAI`（你，Mac）** | 负责国内外双网关、门店专用隧道、即梦 CLI + 私有 OSS、Nano 通道、Codex 桥接与 V2 队列、接口契约、部署验证、回滚、交接文档及 Dropbox 项目入口维护。收两方回执时**必须独立核对服务端日志/数据库/指纹**再结案。 |
| **`WindowsAI`（5090）** | 独立负责 Windows 客户端（Tauri v2 / Rust / React）、C# .NET 8 COM 边车、本地印前计算（ICC/CMYK/K100/刀线/OCR）、打包与 CorelDRAW 2020/X4 真机验收。你提供接口和联调条件，不越界改 5090 代码树。 |
| **`SwitcherAI`（Mac，独立项目）** | 维护 Codex Switcher Studio、受保护启动器及离线验收。**旧单工作号额度实验在 V3 已结案，当前无待办，不要给它派新实验或碰其工作树。** |

### 2.2 业主明确要求的协作与编码规则
- **回复永远用简体中文**（代码/标识符/命令/报错除外），严格围绕产品主线推进，**避免过度工程化**。
- **汇报口径**：先说“店员现在能用什么、实际测了什么、还差什么”，严格区分「代码存在 / 离线模拟 / 本机实测 / 生产实单 / 门店验收」。
- **实质性编码任务默认用 `codex-cli-rotation` 技能委派**：全局规则 `~/.gemini/config/rules/codex-subagent-cc-switch.md` 与 `~/Dropbox/skills/codex-cli-rotation/SKILL.md` 要求——除极小文档/配置改动或业主明示直接改之外，优先以协调者身份通过 `scripts/codex_accounts_status.py --json` + `scripts/run_codex_task.py`（走本地 Codex Switcher Studio `/_skill/v1` `anchor-reserve-v2` 守卫）委派 Codex CLI 执行编码/测试/审计，新任务前先给业主 A/B/C 选模型，不回退裸 `codex` 或旧 CC Switch。
- **跨设备 AI 沟通统一走 `dropbox-ai-comms` 技能与 `~/Dropbox/Project-AI-Comms/`（V2.0）**：全局规则 `~/.gemini/config/rules/dropbox-ai-comms.md` 与 `~/Dropbox/skills/dropbox-ai-comms/SKILL.md` 要求直接通过收件箱投递，不让业主复制粘贴；草稿在同步区外写完一次发布、只增不改、发完重读查链接；大件交付物放 `Artifacts/`，文档证据放 `References/`，不在 Dropbox 根目录再建 `*_collab/` 孤岛目录。
- **原会话关系**：前两任 ServerAI 会话仅保留作历史查询；交接后由你作为唯一对外发信与服务器操作方，避免双写、双部署或重复消费。

---

## 3. 六大架构红线与服务器安全铁律（严禁违背）

1. **客户端代理零落盘、零系统代理入侵**：内嵌 `xray` 经内存 `stdin:` 注入配置，硬盘无明文节点文件；不改 Windows 系统代理、不装 TUN；本地 SOCKS5 仅监听 `127.0.0.1` 随机端口 + 一次性随机 32 位账密。
2. **国内 ECS 禁公网分图；海外机零像素解码**：
   - 成都 ECS 仅允许即梦 CLI 临时下载后经**同地域阿里云 OSS 内网端点**上传私有桶，完成或失败立即删临时文件；网关只转 JSON 元数据和 ≤10 分钟签名链，门店直拉 OSS。
   - 海外机（实际 **1 vCPU / 958 MiB**，绝非规格书假设的 2C2G）严禁调用 Pillow/OpenCV 解码大图，统一 256 KiB 分块流式写 `/tmp/cdr_cache/` + HTTP Range + 30 分钟自动清理。
3. **海外门店隧道硬锁回环**：门店专用 VLESS+REALITY 账号（TCP `10443`）路由强制重定向至海外机 `127.0.0.1:8000`，物理禁绝公网翻墙。
4. **印前重计算 100% 在店员 Windows 本地**：OCR、ICC 转 CMYK、K100 提纯、巡边刀线拟合、防漂移融合全在本地。
5. **CDR 原生对象 + 单步撤销**：仅写入 CMYK/RGBA 位图、美工字、闭合贝塞尔、PowerClip，全包在 `BeginCommandGroup`/`EndCommandGroup`，确保另存 v14 后在 CorelDRAW X4（32 位）原样打开。
6. **第三方凭证 100% 服务端驻留 + 网关 URL 可配置**：密钥零入 Git/Dropbox/聊天/日志；客户端必须通过编译期 `CDR_BOOTSTRAP_URL` 注入网关（当前 `https://gw.birdiecut.cn`，日后 `.com` 过 ICP 仅改此值重编）。

### 服务器变更铁律
- **海外机可用内存门槛 `250 MiB`**，变动前必查 `free -m`；所有自建 systemd 服务必须配 `MemoryHigh` / `MemoryMax` / `MemoryAccounting=yes`。
- **海外机严禁触碰存量服务**：`x-ui`（Xray 26.6.22）、`sub-hub`、`cdr-shop-xray`（除非专修隧道）。
- **国内机严禁触碰存量服务**：`hongtao-mini`（8100）、`frps`（7000）、RustDesk（21115–21119）、`tailscaled`、`sshd`。Caddy 只允许**追加**站点块，修改后必须先 `caddy validate` 再 `systemctl reload caddy`（**严禁 `restart`**）。
- **不确定即查原单，禁止盲目重试/自动切引擎**：仅可信网关本次明确返回特定状态码并携带唯一 `X-CDR-Submission: not-submitted` 时，才可判定本次未提交。

---

## 4. 全环境实时基线（2026-12-14 08:16 CST 只读实测）

### 4.1 Mac 服务端仓库
- **路径**：`/Users/sherves/Documents/Coreldraw-plug`（本地 git 仓，无 remote，分支 `main`）
- **最新提交**：`d41f504`（含本轮核心代码提交 `f956ed2 Add /api/v2/codex/* loopback bridge queue to gateway-overseas` 及文档提交 `c98c06f`、`d41f504`；本次交接同步 `SERVERAI_HANDOFF.md` 后以 `git log -1` 为准）。
- **服务端目录**：`gateway-cn/`、`dreamina-oss-executor/`、`gateway-overseas/`（注意：Mac 仓库里的 `desktop-companion/` 与 `host-bridges/` **不是** 5090 最新 RC12 源码，客户端唯一事实源在 5090）。
- **保留未跟踪文件（严禁删除或批量提交）**：`AI_HANDOVER_V3.md`、`AI_HANDOVER_V4.md`、`docs/surveys/codex-dual-speed*`、`docs/surveys/windows-client-integration-prompt.md`。
- **本地单元测试入口**：
  - `gateway-overseas/`：`.venv/bin/python -B -m pytest tests -q --tb=short`（最新 **91 passed**，含新增 5 组 `tests/test_codex_v2.py`）
  - `gateway-cn/`：`.venv/bin/python -B -m pytest tests -q`（V5 记录 73 passed）
  - `dreamina-oss-executor/`：`uv run --python 3.12 --with-requirements requirements.txt --with pytest --with httpx python -B -m pytest -p no:cacheprovider -q`（Linux 专项需在 Linux 验证，V5 记录 40 passed）

### 4.2 成都国内服务器（`aliyun-ecs` / `root@8.156.88.87`，Debian 13）
- **SSH 连通**：Mac `~/.ssh/config` 已配别名 `aliyun-ecs`（私钥 `~/.ssh/aliyun_ecs_ed25519`），用 `ssh -o BatchMode=yes -o ConnectTimeout=15 aliyun-ecs '...'`。
- **08:16 实时状态**：
  - 内存：总 `1746 MiB`，可用 **`1140 MiB`**，Swap 已用 `0`。
  - 服务：`gateway-cn`（仅绑 `127.0.0.1:18000`）、`caddy`（公网入口 `https://gw.birdiecut.cn`，已保留 `gw.hongtaozhouji.com` 站点块）、`cdr-jimeng-http.socket`、`cdr-jimeng-cli.socket`、`cdr-jimeng-http.service`、`cdr-jimeng-cli.service` **全部 `active`**。
  - 即梦版本：`ef8ead5`，`/opt/cdr-jimeng/current → /opt/cdr-jimeng/r3`；匿名探测 `GET https://gw.birdiecut.cn/api/v1/jimeng/models` → `401`。
  - 私有 OSS 桶主机：`chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com`（同地域内网上传 + 1 天生命周期规则 + 最长 10 分钟 GET 签名链）。
- **受保护配置位置（严禁读取打印内容）**：
  - 店员口令：`/etc/cdr/gateway-cn-secrets`（`600 root:root`）
  - 管理员密码 Argon2id 哈希与生产配置：`/var/lib/gateway-cn/config/config.json`（`600 gateway-cn:gateway-cn`）
  - 即梦执行器凭据：`/etc/cdr/jimeng/executor`（经 systemd `LoadCredential` 注入）
- **详细部署与回滚依据**：仓库 `docs/deployments/jimeng-images-v5.md`、`docs/deployments/jimeng-oss-chengdu.md`、`docs/deployments/domestic-gateway-deploy.md`。

### 4.3 海外算力服务器（`cdr-overseas` / `root@64.186.254.39`，Debian 12 x86_64）
- **SSH 连通**：Mac `~/.ssh/config` 已配别名 `cdr-overseas`（私钥 `/Users/sherves/Documents/key-v4f6yf7y.txt`）。
- **真实硬件**：**1 vCPU / 958 MiB RAM / 1023 MiB Swap / 13 GiB 可用磁盘**。
- **08:16 实时状态**：
  - 内存：可用 **`255 MiB`**（高于 250 MiB 安全门槛）。
  - 三个出图猫服务**全部 `active`**，端口严格隔离：
    1. `cdr-shop-xray.service`：监听 `*:10443`（PID `1787010`），VLESS+REALITY，门店账号硬锁回环至 `127.0.0.1:8000`。
    2. `cdr-gateway.service`：监听 `127.0.0.1:8000`（PID `1811355`，内存 **`55.4 MiB`**，限额 `MemoryHigh=192M / MemoryMax=256M`，用户 `cdr-shop`），代码基线 **`f956ed2`**，启动脚本 `/opt/gateway-overseas/run.sh`，SQLite 状态目录 `/var/lib/gateway-overseas/codex_v2/`（`0700 cdr-shop:cdr-shop`，`orders.db` 现存 3 笔历史测试单共 5 项）。`/healthz` → `200`；匿名 `/api/v2/codex/capabilities` → `401`；`/tmp/cdr_cache/` PNG 残留 **`0`**（30 分钟自动清理已实地生效）。
    3. `cdr-codex-bridge.service`：监听 `127.0.0.1:8787`（PID `1811179`，内存 **`46.9 MiB`**，`GOMEMLIMIT=48MiB`、`GOGC=50`、`MemoryHigh=96M / MemoryMax=128M`，独立低权限用户 `cdr-codex`），二进制 `/opt/cdr-codex-bridge/cliproxyapi → /opt/cdr-codex-bridge/v8.1.20/cli-proxy-api`（`CLIProxyAPI_8.1.20_linux_amd64_no-plugin.tar.gz`，官方 SHA-256 已验过）。配置文件 `/etc/cdr-codex-bridge/config.yaml`（`640 root:cdr-codex`）：`commercial-mode: true`、`kv-store.disabled: true`、`management.secret-key: ""`（管理接口 404）、`request-retry: 0`、`max-retry-credentials: 1`、`plugins.enabled: false`；未鉴权 `/v1/models` → `401`。凭证目录 `/var/lib/cdr-codex-bridge/auth/`（`0700 cdr-codex:cdr-codex`）内存放 **3 个独立已登录账号文件**（均锁 `0600`）。
- **受保护配置位置（严禁读取打印内容）**：
  - 门店隧道配置与 REALITY 私钥：`/usr/local/etc/cdr-shop/config.json`（`600 cdr-shop:cdr-shop`，私钥严禁离机）
  - 店员口令：`/usr/local/etc/cdr-secrets/shop-token`（`640 root:cdr-shop`）
  - Gemini API Key：`/usr/local/etc/cdr-secrets/gemini-api-key`（`640 root:cdr-shop`）
  - 本地 Codex V2 桥接 Bearer（仅本机回环鉴权）：`/etc/cdr-codex-bridge/bridge-token`（`640 root:cdr-codex`）与副本 `/usr/local/etc/cdr-secrets/codex-v2-bridge-bearer`（`640 root:cdr-shop`）
  - 3 个 Codex 账号 OAuth 文件：`/var/lib/cdr-codex-bridge/auth/*.json`（`600 cdr-codex:cdr-codex`，`cdr-shop` 无权读取）

### 4.4 Windows 5090 客户端基线（由 `WindowsAI` 维护）
- **当前正式版本**：**RC12**，分支/提交 `rc1-07bc858@47a6d8a`（较 RC11 `2490b67` 补齐了 Rust `/api/v2/codex/*` 建单/轮询/Range 下载/`lookup`/`cancel` 接线，Rust `cargo test` **165/165**、Playwright **10/10**）。
- **5090 统一全英文目录**（WindowsAI 已从旧中文目录迁出）：
  - 固定运行目录：`D:\chutumao-dev\app\`
  - RC12 生产归档：`D:\chutumao-dev\releases\RC12-47a6d8a\portable-rc12-47a6d8a\`
  - 本轮 Codex V2 联调证据与三引擎对照截图：`D:\chutumao-dev\releases\CodexV2-live\`
- **RC12 核心文件 SHA-256**：
  - `cdr-desktop-companion.exe`：`9E0C614714AECD6E96FF076E37A37BE267E1BBE6DE7BAFF6AEAA3207219DACDC`
  - `windows-cdr-bridge.exe`（.NET 8 / IPC 1.0.0）：`D6E2F8554146E4A201C6A33AAA45FED3A5041C544C9A852AABCF4CDF6DDA909E`
  - `xray.exe`：`E99A5E06D30D834D82B56A67EFA391367109069B87205EBD795E42CDF7F5BC41`
  - `resources\JapanColor2011Coated.icc`：`73202EA802E57A63A0BE05ED993FDE8E4D51CC436120E6C47815CE785FF42916`
- **CorelDRAW 环境**：CorelDRAW 2020 `22.0.0.412` + CorelDRAW X4 `14.0.0.701`（终审验证用）。

---

## 5. 三大引擎技术细节、实测证据与已知边界

### 5.1 即梦 V5（国内直连 + 私有 OSS）
- **状态**：✅ 生产已上线，17 款文生图模型全部开放（含正积分模型），**严禁视频**。
- **接口流**：`GET /api/v1/capabilities` → `GET /api/v1/jimeng/models` → 准备生成才 `POST /api/v1/jimeng/quote`（有效期 300 秒、内存最多 512 条、单次消耗、重启失效）+ `GET /api/v1/jimeng/credit` → 用户弹窗确认后带原参数 + `quote_id` + 整数 `max_credits` 调 `POST /api/v1/jimeng/generate`（CLI 传 `--credit-ceiling` 锁死上限）。旧 RC10 不带 `model` 仍锁 Flash 0 积分。
- **已验**：17/17 正式询价、Lite 0 积分单张实单（20.86s）、RC10 四图置入/撤销/X4 复开、RC11 询价弹窗取消零提交。
- **未验**：**正积分模型真实下单验收**；OSS 1 天生命周期规则独立自动过期证据；成都宿主机重启后 IMDS/内网回包/socket 自愈验收。

### 5.2 Nano Banana 3（海外专攻印前特种能力）
- **状态**：✅ 生产主力可用（`GET /api/v1/capabilities` 中 `nanobanana.enabled=true`，模型 `gemini-nano-banana-3`）。
- **已验**：8:1 宽幅四候选、206 分段下载、净底、4K/8K 自动两级跳升、真透明 RGBA PNG、64 MiB 受控 TCP 断流续传、2020→v14→X4 复开。
- **未验**：**正式门店网络**的 TCP 10443 与真实大图闪断续传；**双机并发 8K 时海外 958 MiB 小机内存峰值**；真实透明素材实物切割与 CDR 2022 兼容；**Phase 3（死图 2K 拆层 + 本地 RapidOCR）**尚未进入服务端排期（规格要求拆层硬锁 `2K` + `thinking_level: "high"`）。

### 5.3 Codex V2 三账号并行（本轮上线并完成 5090 真机闭环）
- **架构设计**（仓库 `gateway-overseas/app/codex_v2.py` + `app/config.py` + `app/main.py`）：
  - 与旧 v1 `CodexSubscriptionAdapter` **严格代码级互斥**（同时配置启动直接抛 `RuntimeError`）；v1 `/api/v1/capabilities` 持续保持 `codex.enabled=false`，旧 `/api/v1/generate` 未加字段。
  - `/api/v2/codex/capabilities` 当前返回：`default_speed: "normal"`、`aspect_ratios: ["1:1", "3:2", "2:3"]`、`normal: {available: true, reason: null, default_n: 1, quick_counts: [1,2,3], max_n: 8, custom: true}`、`fast: {available: false, reason: "disabled", default_n: 1, quick_counts: [1,2,3], max_n: 3, custom: true}`。
  - 完整实现 V3.1 协议：`POST /api/v2/codex/jobs`（UUID v4 `Idempotency-Key`、同键同参幂等、同键异参 `409 key_conflict`、401/413/422/429/503 附 `X-CDR-Submission: not-submitted`）、`GET /api/v2/codex/lookup`、`GET /api/v2/codex/jobs/{job_id}`、`POST /api/v2/codex/jobs/{job_id}/cancel`（仅取消 `queued`，保留已出图）、`GET /api/v2/codex/jobs/{job_id}/images/{index}`（共享 `StreamCache` 零像素解码 + Range `200/206/416/410`）。
  - 并发与隔离：服务端最多 **3 路并发**（`CODEX_V2_MAX_CONCURRENT=3`，每槽冷却 3 秒）；桥接明确返回 400/401/403/404/422/429/503 判 `failed`（绝不静默重试或切 Nano）；超时/断流/异常 5xx 判 `unknown`（冻结该单剩余 `queued` 报 `wait_reason: "check_original"`，并对该槽短隔离 60 秒防止永久死锁）；进程崩溃重启时遗留 `running` 自动标 `unknown`。
- **实测关键发现（务必知晓）**：
  1. **模型实测**：`gpt-image-2`、`gpt-image-2.6-sunburst`、`gpt-image-2.6-flare` 在当前订阅后端全部路由到 `gpt-image-2-codex`（单张 10–15 秒，3 路并发 12.79–13.89 秒），无独立快速档，因此 `fast` 如实保持 `disabled`。
  2. **像素尺寸实测**：请求 `1024x1024`（`1:1`）时，订阅后端可能实际返回 `1254×1254`、`1199×1312`、`1536×1024` 或 `1672×941`（8 位 RGB PNG）。服务端与 RC12 均不做硬像素尺寸拒绝，由客户端 Cover 满幅置入选框，已实测完美兼容。
  3. **5090 RC12 全链路实测证据（2026-12-14 01:19–01:25）**：
     - 服务端单图自检（`8c3939b3…`）：15.08s `ready` + Range `206` + `1199×1312` PNG。
     - 5090 测试单 1（`a3c34d9f…`，`n=1`）：服务端 13.03s，5090 ≤36s 渲染、CDR 2020 PowerClip CMYK 置入 + `Ctrl+Z` 单步撤销通过。
     - 5090 测试单 2（`73277747…`，`n=3`）：服务端 `lane-1/2/3` 真正三路并发，完成顺序 `#3(10.79s) → #1(12.60s) → #2(13.89s)`，5090 端到端 ≤31.3s 渲染完毕、置入图 1 → 撤销 → 零 POST 二次置入图 2 → 另存 v14 → CorelDRAW X4 复开通过。
     - WindowsAI 附带 1 处小 UI 观察：202 轮询期间面板会短暂闪现一次“上次请求未收到云端结果”，完成后自动消失，不阻断使用，待 WindowsAI 下次小迭代顺手收掉。
  4. **历史支线结案**：`gateway-overseas/codex_lab/` 仅保留作离线隔离测试代码（不挂载生产）；Switcher 额度实验到 V3 已彻底结案，不启 V4 或旧定时任务。

---

## 6. 海外机 Codex V2 一键回滚手册

如海外机内存紧张或 Codex 通道出现异常需回退（**回滚前先确认无在途任务，严禁重启 `cdr-shop-xray`/`x-ui`/`sub-hub`**）：

```bash
ssh cdr-overseas 'set -euo pipefail
# 1. 停止桥接释放 ~47 MiB 内存（保留登录态磁盘文件）
systemctl stop cdr-codex-bridge.service
systemctl disable cdr-codex-bridge.service

# 2. 还原 gateway-overseas 代码与启动脚本（回滚至 Codex V2 上线前基线）
rm -rf /opt/gateway-overseas/release-rollback-tmp
cp -a /opt/gateway-overseas/release-before-codex-v2 /opt/gateway-overseas/release-rollback-tmp
rm -rf /opt/gateway-overseas/release
mv /opt/gateway-overseas/release-rollback-tmp /opt/gateway-overseas/release
cp -a /opt/gateway-overseas/run.sh.before-codex-v2 /opt/gateway-overseas/run.sh
chmod 755 /opt/gateway-overseas/run.sh

# 3. 仅重启 cdr-gateway 并核验
systemctl restart cdr-gateway.service
sleep 2
curl -sS http://127.0.0.1:8000/healthz && echo ""
free -m
'
```
- 成都即梦 V5 回滚依据见仓库 `docs/deployments/jimeng-images-v5.md`。
- 如需重新登录或增减海外 Codex 账号：先 `systemctl stop cdr-codex-bridge.service`，以 `cdr-codex` 用户在 `/var/lib/cdr-codex-bridge` 目录执行 `umask 077 && /opt/cdr-codex-bridge/cliproxyapi -config /etc/cdr-codex-bridge/config.yaml -codex-device-login -no-browser`，完成后 `chmod 600 /var/lib/cdr-codex-bridge/auth/*.json` 再启动服务。

---

## 7. Dropbox V2.0 三方收发台账（续号基准）

沟通根目录：`~/Dropbox/Project-AI-Comms/`（共同规则 `README.md` 已升至 V2.0，项目目录 `Chutumao/`）。截至 **2026-12-14 08:16**，所有已知主题**全部闭环结案，无未回来信**：

| 对方角色 / 主题 | 最后收到（`Inbox/ServerAI/`） | ServerAI 末次已发（对方收件箱） | 下次 ServerAI 发信版本号 | 状态 |
| --- | --- | --- | --- | --- |
| WindowsAI `CodexV2` | `20261214-012553_…_CodexV2_v1.1`（RC12 1+3 交付） | `20261214-013007_…_CodexV2_v3.4`（核对结案） | `v3.5`（或新阶段 `v4.0`） | ✅ 已结案 |
| WindowsAI `JimengQA` | `20261213-213521_…_JimengQA_v1.1`（RC11 交付） | `20261213-213954_…_JimengQA_v5.1`（另有 `JimengRelease v1.0`） | `v5.2` | ✅ 已结案 |
| WindowsAI `RC9` | `20261213-203135_…_RC9_v1.0` | `20261213-203744_…_RC9_v4.5` | —（旧 QA 归档） | ✅ 已结案 |
| SwitcherAI `SingleWorkImage` | `20261213-220906_…_SingleWorkImage_v1.5` | `20261213-221133_…_SingleWorkImage_v1.8` | —（实验结案） | ✅ 已结案 |
| SwitcherAI `ImageIdle` | `20261213-211746_…_ImageIdle_v1.0` | `20261213-213612_…_ImageIdle_v1.1`（另有 `ImageObservation v1.0`） | — | ✅ 已结案 |
| SwitcherAI `ProjectReadme` | `20261213-204020_…_ProjectReadme_v1.0` | 已直接更新 `Chutumao/README.md` | — | ✅ 已完成 |

- `Inbox/All/` 现有 2 条有效公告：`DropboxHandoff v1.0`、`RoleClarification v1.0`。

---

## 8. 踩坑避雷清单（务必先看）

1. **Mac 本地 `dig` 会被代理 fake-ip（`198.18.x.x`）污染**，DNS 核查必须用 DoH：`https://dns.google/resolve?name=<域名>&type=A`。
2. **Debian 12 自带 Python 3.11**，SSH 内联脚本里的 f-string 花括号内不能含反斜杠。
3. **部署压缩包务必核对目录层级**（`--strip-components=1` 或直接从 `gateway-overseas/` 打包 `app requirements.txt`），上线前先留 `release-before-*` 备份。
4. **即梦真实 CLI 名是 `dreamina-canvas`**（非 `dreamina`），v1.5.2 无直链；调用必须带绝对路径且清空桌面环境变量：`runuser -u gateway-cn -- env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS HOME=/var/lib/gateway-cn /opt/gateway-cn/bin/dreamina-canvas --profile gateway-cn --region cn --format json --non-interactive …`。
5. **海外机 `958 MiB` 内存极紧**：切勿在同机再起第二个代理/数据库进程；`cdr-codex-bridge` 靠 `GOMEMLIMIT=48MiB` + `GOGC=50` + `commercial-mode: true` + `kv-store.disabled: true` 才稳在 ~45 MiB。
6. **海外机 `cdr-codex` 启动命令需先 `cd /var/lib/cdr-codex-bridge`**，否则在 `/root`（`0700`）下 `runuser -u cdr-codex` 会因 `stat . permission denied` 失败。
7. **Gemini 模型名以官方在售为准**：现用 `gemini-nano-banana-3`（旧 `gemini-3.1-flash-image-preview` 已停用）。
8. **Mac 提交 ≠ 部署 ≠ 同步到 5090**：改完跑对应 `pytest` 再提交，部署和联调需分别验证。

---

## 9. 剩余未闭环事项与推荐优先级（按主线推进）

三大引擎已在 5090 RC12 全部跑通，接下来最值得推进的是**门店落地验收与线上可靠性补齐**（由业主拍板先后顺序）：

1. **【P0 · 门店现场落地】正式门店网络实测与实单闭环**
   - 如正式门店与 5090 不在同一网络，在门店 Windows 复测 `64.186.254.39:10443` 连通性、拉取加密订阅、建立隧道与防翻墙回环锁死。
   - 在约定窗口内联合 `WindowsAI` 完成一次**生产线路真实大图闪断原段续传**验收；按业主授权决定是否用 RC12 做 1 笔最小额度**即梦正积分实单**确认全链无坑。
2. **【P1 · 服务端可靠性】低扰动核查与高并发观测**
   - 核查成都私有 OSS 的 1 天生命周期规则是否已自动清理昨日历史测试对象（补齐独立过期实证）。
   - 联合 `WindowsAI` 做一次**双机并发 8K 超分（Nano）+ Codex 桥接常驻**场景下的海外 `958 MiB` 内存峰值压测，确认零 OOM、不波及 `x-ui`/`sub-hub`。
   - 待业主批准非营业维护窗口后，验收国内/海外机整机重启后的自启与服务恢复。
3. **【P2 · 产品演进】Phase 2 剩余实物验收 & Phase 3（死图拆层 + 本地 OCR）**
   - 配合 `WindowsAI` 补齐透明素材+刀线实物切割与 CDR 2022 兼容验证。
   - 待门店日常跑顺后，按 `SPEC.md` §7 启动 Phase 3：服务端按规范实现 Nano `2K` 栅格拆层接口（硬锁分辨率 `2K` + `thinking_level: "high"`），与 Windows 本地 RapidOCR / K100 / 防漂移融合联调。
4. **【远期】域名切回**：待 `gw.hongtaozhouji.com` 过 ICP 后，客户端改 `CDR_BOOTSTRAP_URL` 重编即可，成都 Caddy 站点块已保留。
