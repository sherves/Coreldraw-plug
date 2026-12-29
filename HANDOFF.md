# CDR 印前 AI 伴侣 · 交接文档（当前状态与接手指南）

> **最近更新：** 2026-12-27。本文档汇总当前状态与接手步骤。
> **产品需求与六大铁律**见 [SPEC.md](SPEC.md)；**各模块部署实测证据**见 `docs/deployments/`；**调研报告**见 `docs/surveys/`。
> **Linux 无头 TokenCenter（Track L1）**见 §2.5；详细手册见 `../兴趣app/docs/headless-accounts.md`、`../兴趣app/docs/bridge-lease-integration.md`、交接见 `../兴趣app/docs/LINUX_AND_CHUTUMAO_HANDOFF_2026-12-27.md`。
> **铁律：明文密钥/口令严禁写入将进 git 的文件**，只存服务器受保护配置或以结构化总结转交业主。本文档同样遵守——只写密钥的**存放位置**，不写密钥值。

---

## 0. 一句话现状

**2026-12-27 · Linux 无头 TokenCenter（Track L1）全链路验收通过**：DMIT 上 `tokencenter-headless`（`127.0.0.1:18090`，3 槽位账号池、唯一刷新写者）+ `cdr-tc-xray` 隧道 `10444`（仅转发回环 18090）+ 网关 chutumao 转发（`CHUTUMAO_ENABLED=true`）+ `cdr-codex-bridge` 租约模式（`127.0.0.1:8787`，已自启）全部 active。Windows 5090 经 10444 直连独立凭证实测：capabilities 200、plan 200、review 200、真实生图 200，服务端日志用量一致。模型别名 `ctm-design-v1` → `gpt-6-astra`。桌面端 Mac 与云端两套账号分开。剩余：slot-3（Free）充值升级、出图猫正式插件持久化接入、两仓库 commit 未 push。详见 §2.5。

**2026-12-14 01:29 CST · Codex V2 三账号全链路（5090 RC12 + 海外 3 路并发 + CDR 2020/X4）验收全部通过**：已收 `20261214-010506_Chutumao_WindowsAI_to_ServerAI_CodexV2_v1.0` 与 `20261214-012553_Chutumao_WindowsAI_to_ServerAI_CodexV2_v1.1`，并回发结案信 `20261214-013007_Chutumao_ServerAI_to_WindowsAI_CodexV2_v3.4`。WindowsAI 在 RC11 完成三引擎只读 UI 核对后，补齐 Rust `/api/v2/codex/*` 接线并交付 **RC12**（`rc1-07bc858@47a6d8a`，5090 统一目录 `D:\chutumao-dev\app\`，Rust 165/165、Playwright 10/10）。海外机 `orders.db` 独立交叉核对完全吻合（严格 2 笔 = 1+3 张，0 重试）：单张 `a3c34d9f…` 服务端 13.03s；三路并发 `73277747…` 经 `lane-1/2/3` 10.79s/12.60s/13.89s 全部出图，5090 端到端 31.3s 渲染完毕、完成 CDR 2020 PowerClip CMYK 置入、`Ctrl+Z` 单步撤销、零 POST 二次置入及另存 v14 → CorelDRAW X4 复开通过。海外机复核可用内存 254 MiB（`cdr-gateway` 64.0 MiB、`cdr-codex-bridge` 43.8 MiB），30 分钟缓存自动清理已生效。至此**即梦 17 模型（V5）、Nano Banana 3、Codex V2（3 账号并行）三大引擎全部在 5090 RC12 真机跑通**。剩余未验项：正式门店网络 TCP 10443 闪断续传、RC11/12 即梦正积分实单、OSS 1 天自动过期实证、双机 8K 内存峰值与主机重启自愈。

**2026-12-14 00:58 CST · 海外 Codex V2 三账号桥接上线部署**：经业主授权，海外机（`cdr-overseas`）部署单进程回环桥接 `cdr-codex-bridge.service`（`CLIProxyAPI v8.1.20 no-plugin`，仅绑 `127.0.0.1:8787`，独立用户 `cdr-codex`，`0600` 存 3 个独立账号，`GOMEMLIMIT=48MiB` / `MemoryMax=128M`，关闭管理接口和自动重试），3 路并行实测 12.79 秒吐出 3 张 `1254×1254` PNG（桥接峰值 42.9 MiB）。`gateway-overseas` 提交 `f956ed2` 新增 `/api/v2/codex/*`（本地 `pytest` 91/91 通过）并已部署上线，保留 `/opt/gateway-overseas/release-before-codex-v2` 与 `run.sh.before-codex-v2` 回滚基线；v1 `/api/v1/capabilities` 仍保持 `codex.enabled=false`、`nanobanana.enabled=true`。已发 `CodexV2 v3.2` 与 `v3.3`。

**2026-12-13 23:51 CST · ServerAI 换人接手**：先读[出图猫 ServerAI 角色交接](SERVERAI_HANDOFF.md)，包含职责、历史索引、三方收件进度、授权边界与主线建议。业主保留原角色，新会话接手，避免两个会话重复执行。**即梦 V5 和 Nano 可用，5090 最新 RC11。Switcher 额度实验在 V3 结案，不做 V4 或独立登录，不恢复旧许可和定时任务。** 不把历史试单、桥接设想当作新指令。

23:51 只读复核：成都 `gateway-cn`、Caddy、两个即梦 socket 正常，`current → r3`，匿名模型目录 401，QA 已停。海外网关和隧道正常、`/healthz` 200、8787 未监听，可用内存当时 285 MiB。5090 `D:\出图猫-最新版\VERSION.json` 为 `2490b67`，独立工作树最新交接提交 `446c8cb`。没有待执行的新来信。

### 以下是历史记录，按时间和后续验收判断，旧操作指令不续跑

**2026-12-13 22:11 CST Switcher V3 离线任务结案**：已收 `20261213-220251_Chutumao_SwitcherAI_to_ServerAI_SingleWorkImage_v1.4` 及完成回执 `20261213-220906_Chutumao_SwitcherAI_to_ServerAI_SingleWorkImage_v1.5`，已回复 `20261213-221133_Chutumao_ServerAI_to_SwitcherAI_SingleWorkImage_v1.8`。ServerAI [独立复跑 16/16 通过](docs/surveys/codex-v3-lab-results.md#10-2026-12-13-2211-cst-v3-离线隔离验收)。只证明合成身份隔离；真实登录、出图和额度归属未验。按约定到此停止，后续现场入口与登录缓存需业主另行决定。

**2026-12-13 22:01 CST 已发 Switcher V3 最小离线预检任务**：已收 `20261213-215703_Chutumao_SwitcherAI_to_ServerAI_SingleWorkImage_v1.3`，业主附条件批准主线相关工作。`20261213-220102_Chutumao_ServerAI_to_SwitcherAI_SingleWorkImage_v1.7` 取代等待决定的 v1.6。SPEC §4.2 要保护编程额度，测单图消耗前须确认目标工作区。V2 固定默认目录，故仅批准在临时沙箱中用合成身份验证独立 `CODEX_HOME`，核对匹配、拒绝、无回退及零派发证据后即停。此项不阻塞即梦、Nano 或 CDR 验收。未批准真实明文登录缓存、登录、切换、试单或生产接入。当前保留日常版。

**2026-12-13 21:53 CST V2 现场预检已停止**：业主选定工作号后，仅执行一次 V2 预检，退出 45 / `cli_workspace_mismatch`，确认原生 CLI 工作区与目标不同。未向模型派发请求，未变更账号，已恢复日常版和保护策略。已发 `20261213-215349_Chutumao_ServerAI_to_SwitcherAI_SingleWorkImage_v1.5`，仅评估独立官方登录环境。待业主决定；勿重复选中、试单或改动登录。[现场证据](docs/surveys/codex-v3-lab-results.md#9-2026-12-13-2152-cst-v2-现场预检)。

**2026-12-13 21:48 CST 单图实验已收尾，日常版已恢复**：两次 V1 均在首轮派发前被 `cli_target_mismatch` 拦截，旧许可全部结束，不可重放。新许可五份快照同一实验及目标；前四次 88%/66%，+15 分钟为 76%/65%，积分余额均为 0。变化来源未知，不能计作生图成本。[复核记录](docs/surveys/codex-v3-lab-results.md#7-2026-12-13-2129-cst-业主改选当前工作号后的独立许可)。21:46 空闲时退出 V1，恢复 `~/Applications/Codex Switcher Skin v0.7.24.app`，`anchor-reserve-v2` 就绪。已发 `20261213-213612_Chutumao_ServerAI_to_SwitcherAI_ImageIdle_v1.1` 解除暂缓，`20261213-214727_Chutumao_ServerAI_to_SwitcherAI_ImageObservation_v1.0` 补充末次读数，不重复发送。

**Switcher V2 离线验收**：`20261213-214713_Chutumao_SwitcherAI_to_ServerAI_SingleWorkImage_v1.2` 已回复诊断任务 `20261213-213028_Chutumao_ServerAI_to_SwitcherAI_SingleWorkImage_v1.3`。核对桌面 `Switcher-Image-Lab-V2` 的签名、49 项 SHA-256 和离线证据，已回复 `20261213-214913_Chutumao_ServerAI_to_SwitcherAI_SingleWorkImage_v1.4`。实际生成须另行授权。

**2026-12-13 21:39 CST RC11 已验收**：收到 `20261213-213521_Chutumao_WindowsAI_to_ServerAI_JimengQA_v1.1`，`rc1-07bc858@2490b67`。已核对 5090 `D:\chutumao-dev\RC11-2490b67\portable-rc11-2490b67` 与 `D:\出图猫-最新版` 的四项产物哈希、运行进程和桌面快捷方式。17 款动态图片目录、V8.2 限制与 5.5 询价弹窗见[验收记录](docs/deployments/jimeng-images-v5.md#rc11-客户端交付)。正式询价后取消，无生成提交；下文旧版待交付状态以此为准。

已回复 `20261213-213954_Chutumao_ServerAI_to_WindowsAI_JimengQA_v5.1`，5090 已同步，收尾时未收到 WindowsAI 后续消息。

**2026-12-13 21:06 CST 正式即梦图片已上线**：业主批准所有图片模型、模型选择器，禁止视频。`ef8ead5` 已部署 `gw.birdiecut.cn:443` 和成都 R3。17/17 正式询价通过，Lite 单图实单 20.86 秒、积分不变，旧 RC10 无模型参数仍锁 Flash 零分。正积分模型已开通，未代店员执行扣分验收。见[生产配置、证据和回退](docs/deployments/jimeng-images-v5.md)。已投递 WindowsAI `20261213-205839_Chutumao_ServerAI_to_WindowsAI_JimengQA_v5.0` 和 `20261213-210720_Chutumao_ServerAI_to_WindowsAI_JimengRelease_v1.0`，5090 核对正文一致；选择界面与新版包待其回执。下方旧版状态仅作历史记录。

**Dropbox 三方交接（2026-12-13 起）**：本项目 Mac 服务器角色为 `ServerAI`。开工、续接、联调和交付前先读 `~/Dropbox/Project-AI-Comms/README.md`、`Chutumao/README.md`，再检查该项目 `Inbox/All/` 和 `Inbox/ServerAI/` 各主题新消息。回信直接投 `Inbox/WindowsAI/` 或 `Inbox/SwitcherAI/`，使用根目录 `TEMPLATE.md` 和北京时间版本化文件名。首批已迁入 `RC9 v4.4`、`SingleWorkImage v1.0`、`DropboxHandoff v1.0`；桌面同文档不重复执行。Dropbox 异步同步，已发送不等于已读。

**2026-12-13 20:37 CST RC10**：已处理 `20261213-203135_Chutumao_WindowsAI_to_ServerAI_RC9_v1.0`，回复 `20261213-203744_Chutumao_ServerAI_to_WindowsAI_RC9_v4.5`。`rc1-07bc858@cda532e` 私有 QA 客户端即梦联调通过。成都 CLI 在 20:21:17.983 记录一次四张提交，OSS 同批四张 PNG 合计 6,314,656 B，Windows 报 57 秒全部渲染。独立核对 QA/生产包、边车、样稿哈希，`D:\chutumao-dev\QA-jimeng-v44` 下 2020 置入、前台撤销、重新置入记录 1→0→1，v14 内部 RIFF/CDRE、X4 复开 CMYK 2560×1440、框 320×180 mm。QA 窗口至 21:00，不重复试单。公网 443 即梦仍关闭，海外 v2 未开放。窗口获准并就绪后分别以 `JimengQA`、`CodexV2` 通知 WindowsAI。

**2026-12-13 Codex V3**：`50f5b10` 仅隔离订单原型；海外实际 1 vCPU / 958 MiB，1/2/3 路与 8 张单合成回放 36/36。已处理 `20261213-203124_Chutumao_SwitcherAI_to_ServerAI_SingleWorkImage_v1.0`，回复 `20261213-203744_Chutumao_ServerAI_to_SwitcherAI_SingleWorkImage_v1.1`。早期候选版和 CLI 哈希、签名、31 例离线证据已核对，当时单号预检 45 / `guard_unsupported`，**真实生成 0**。后续两次单图许可均已结束，实验结案。[证据与决策](docs/surveys/codex-v3-lab-results.md) · [Windows V3.1 模拟说明](docs/deployments/codex-windows-v3.1.md)。

**2026-12-13 即梦续接**：生产国内网关 `e12eeff` 即梦仍关闭。`6bb6cea` 常驻执行器已部署成都 ECS，Flash 上限 0，HTTPS QA 仅回环开放。蓝银、墨绿两批共 8 张 2560×1440 PNG 经内网 OSS、5090 Rust 下载模块与 Mac 双端取回，断连回滚及原单续交付通过。下一步由 Windows AI 按 [V4.3](docs/deployments/jimeng-windows-v4.3.md) 接正式 UI 和 CDR，Mac 侧在联调时提供临时转发。详见[即梦实测与回滚](docs/deployments/jimeng-oss-chengdu.md)。

**2026-12-13 V4 云端**：国内、海外网关已部署 `60b2965`，见[发布及回滚记录](docs/deployments/gateway-v4-20261213.md)、[Windows 接口契约](docs/deployments/gateway-contract-v4.md)。Nano 已配置；即梦和 Codex 均关闭。Codex 完成无账号隔离探测，未部署生产账号。Windows 另有独立主线，按 5090 桌面 V4 交接及实际 Git 状态接续，下面免安装版为历史对照。

**Phase 2 验收修复版优先使用**：5090 `D:\cdr-prepress-phase2\portable-chutumao\cdr-desktop-companion.exe`（出图猫），客户端和边车配套使用。海外 `phase2-qa1` 已上线，回滚目录 `/opt/gateway-overseas/release-before-phase2-qa1`。登录店员账号后待完成生产四候选、高清、透明与矢量写回验收。见[修复复测记录](docs/acceptance/phase2-qa1.md)。

**Phase 1 主流程已在 5090 真机跑通。** 先前的 CorelDRAW 2021 已通过生产生图、四段下载和置入；现用 CorelDRAW 2020 已通过边车选框、CMYK 置入、单步撤销和另存 v14。同一台 5090 上的 CorelDRAW X4 已打开该样稿，结构、尺寸和 CMYK 位图保持一致。受控 TCP 断流续传已通过，生产线路实地闪断待测。Codex 订阅桥接尚未部署。

Phase 2 按根目录 [PHASE2_UPGRADE_PLAN.md](PHASE2_UPGRADE_PLAN.md) 推进。业主确认即梦复用成都 ECS，采用私有 OSS 方案，取消海外直连试验。成都私有桶、生命周期和专用 RAM 角色已配置，[配置与实测记录](docs/deployments/jimeng-oss-chengdu.md)。国内网关进程只转发生成参数和短期签名链接。

- **第二波免安装版：** 5090 `D:\cdr-prepress-phase2\portable-wave2\cdr-desktop-companion.exe`，配套新版边车、Xray 和 ICC。两端 Release 构建通过。待登录新版，验证四张挑图及高清、透明、洗图从生产生图到 UI 确认置入的完整流程。旧版 `portable-resize` 已验证自由拖动、重开恢复位置、折叠/展开、拉宽到约 930 逻辑像素及吸附调色板避让。
- **第二波 5090 实测（合成图）：** 2020 使用同一边车读取 400×300 位图，17° 旋转下选区近 1:1，源图正确为 4:3、90 dpi。普通位图及 PowerClip 内位图原位换成 800×600 CMYK，错文档请求被拒。单色/彩色 PowerTRACE 得 1/2 条闭合原生曲线，透明图 +2 mm 刀线 57 节点。五项均一次撤销。五份 `fixtures\phase2-*-v14.cdr` 的 `content/riffData.cdr` 均为 CDRE；X4 14.0.0.701 实开核验 17°/19°、CMYK、PowerClip、闭合曲线、Alpha、0.0762 mm `CutContour` 专色。证据在 `D:\cdr-prepress-phase2\logs\CDR-Phase2-BridgeSmoke-c9794b39ecb64425820558905dbf5fe7.log` 和 `CDR-Phase2-X4-02c9ec31169041ad8432846f9d7cb000.log`。2020 位图参考用 `Bitmap.SaveAs`，`SetImageData` 的空 Alpha 要传 `DispatchWrapper(null)`。非位图参考导出尚未通过 2020 COM 验证。
- **第一波网关：** `gateway-cn` 51 项、`gateway-overseas` 25 项测试通过。海外新版已部署，同机 Nano Banana 3 一次 `8:1` 四候选请求约 38 秒，四张各取 Range 均为 206。原 release 留于 `/opt/gateway-overseas/release-before-phase2-wave1`；代理、`x-ui`、`sub-hub` 未重启。国内 OSS 纯元数据代码通过测试，未配置生产执行环境。
- **第二波上游实测：** 用 `240 × 160` 合成图通过生产海外网关验证 Nano Banana 3 净底、4K、低于 2K 源图自动跳升至 8K，三种输出的短边分别为 1664、3328、6656 像素（`3:2`）。透明素材输出 PNG 色型 6（RGBA）。国内执行器代码位于 [dreamina-oss-executor](dreamina-oss-executor/)，已离线验证 OSS SDK 签名、四张图及失败清理，真实执行器待部署。

---

## 1. 如何接入（接手方最先要看的一节）

### 1.1 代码仓库
- **位置：** `/Users/sherves/Documents/Coreldraw-plug`（这台 Mac；接手方同样在这台 Mac 的同一 OpenCode 里继续，接入信息全部现成，无需拷贝或推送）。
- **仅本地 git 仓库，无远程**（`git remote -v` 为空）。分支 `main`，最新提交以 `git log -1` 为准。
- 仓库含全部代码与文档，但**不含任何明文密钥**（密钥在服务器与 Mac 受保护文件里，见 1.3）。

### 1.2 两台服务器的 SSH 接入
| 机器 | ssh 别名 | 地址 | 私钥文件 | 系统 |
| --- | --- | --- | --- | --- |
| 国内轻量服务器 | `aliyun-ecs`（亦别名 `birdiecut-ecs`） | `root@8.156.88.87` | `~/.ssh/aliyun_ecs_ed25519` | Debian 13 |
| 海外服务器 | `cdr-overseas` | `root@64.186.254.39` | `/Users/sherves/Documents/key-v4f6yf7y.txt` | Debian 12 |

- 连通性用 `ssh -o BatchMode=yes -o ConnectTimeout=15 <别名> '<命令>'` 验证。两个别名与私钥都已在这台 Mac 的 `~/.ssh/config` 配好，接手方可直接使用。
- 海外机另有门店隧道凭证（见 1.3），**私钥留海外机本地**，不要回传到工作站。

### 1.3 密钥/凭证的存放位置（值都不在 git 里）
| 凭证 | 存放位置 | 交接状态 |
| --- | --- | --- |
| 店员口令（43 字符，兼作 Bootstrap v1 订阅加密主密钥输入） | 业主已持有明文；国内机 `/etc/cdr/gateway-cn-secrets`（600 root:root）；海外机 `/usr/local/etc/cdr-secrets/shop-token`（640 root:cdr-shop） | 已交业主 |
| 管理员密码 | 业主已持有明文；Argon2id 哈希存国内机生产配置 `/var/lib/gateway-cn/config/config.json`（600 gateway-cn:gateway-cn） | 已交业主 |
| Gemini API Key | 海外机 `/usr/local/etc/cdr-secrets/gemini-api-key`（640 root:cdr-shop） | 已就位并实测有效 |
| 海外门店隧道凭证（UUID/REALITY 私钥/Short ID） | 海外机 `/usr/local/etc/cdr-shop/config.json`（600 cdr-shop:cdr-shop），私钥留海外机 | 已就位 |
| Codex 生产授权 | 未接入；三账号桥接仅为历史设想，不收集或搬运个人登录态 | 未批准 |

### 1.4 客户端编译时的网关地址
- desktop-companion **不硬编码网关 URL**：编译期用环境变量 `CDR_BOOTSTRAP_URL` 注入默认值，管理员面板可会话级覆盖。
- **生产构建应注入 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn`**（见 `desktop-companion/README.md`）。日后 `.com` 过审，改这一处重构建即可切回。

---

## 2. 早期里程碑与后续状态（当前版本见 §0）

| 模块 | 状态 | 关键提交 | 实测证据 |
| --- | --- | --- | --- |
| gateway-cn（国内网关） | ✅ 运行，仅绑 `127.0.0.1:18000`，systemd 自启 | `2e50ec3`、`59c1afd` | `docs/deployments/domestic-gateway-deploy.md` |
| 公网入口域名切换 | ✅ `gw.birdiecut.cn`（已备案子域名）打通，ICP 不拦截 | `b4f9429` | 同上（协调者补验节） |
| 海外门店隧道 | ✅ `cdr-shop-xray.service`，VLESS+REALITY，TCP `10443`，独立凭证/用户 | `180ef0a` | `docs/deployments/overseas-tunnel-acceptance.md` |
| gateway-overseas（海外算力网关） | ✅ 运行，`cdr-shop` 用户，仅绑 `127.0.0.1:8000`，Nano Banana 3 实测出图 + Range 断点续传 | `911bee7`、`73dbc36` | `docs/deployments/overseas-gateway-deploy.md` |
| 即梦 CLI | `dreamina-canvas` v1.5.2 无直链，已通过成都隔离执行器和私有 OSS 正式开通图片模型 | `ef8ead5` | `docs/deployments/jimeng-images-v5.md` |
| windows-cdr-bridge（C# .NET 8 边车） | Windows x64 单文件发布通过；2021 COM 附加、真实选框、CMYK 置入及撤销通过 | `8795f63`、`43638d9` | 5090：`D:\cdr-prepress-w12\logs` |
| desktop-companion（Tauri v2 客户端） | Windows x64 免安装版与 NSIS 构建通过；生产隧道、生图、下载、转 CMYK 与置入通过 | `1e0c11e`、`10c7de0` | 同上及海外机 `cdr-gateway.service` 日志 |
| Codex 订阅桥接调研（W11） | 历史调研及后续隔离模拟，生产关闭。Switcher 支线已结束 | `1e0c11e`、`50f5b10` | `docs/surveys/codex-v3-lab-results.md` |

## 2.5 Linux 无头 TokenCenter（Track L1，2026-12-27 完成）

> 任务书与决策背景见 `../兴趣app/docs/LINUX_AND_CHUTUMAO_HANDOFF_2026-12-27.md`；账号池与租约手册见 `../兴趣app/docs/headless-accounts.md`、`../兴趣app/docs/bridge-lease-integration.md`；bridge 补丁与部署脚本见 `../兴趣app/bridge-lease/`（`v8.1.20.patch`、`overlay/`、`build.sh`、`switch.py`、`smoke.py`、`deploy.sh`）。

**架构（方案 A）**：`codex app-server` 保持在店员 Windows 本地（编排、工具、CDR 文件/COM/撤销全本地）；仅 `/v1/responses` 经本地薄代理 → 隧道 → DMIT 云端 TokenCenter 无头服务。TokenCenter 是唯一账号管理器（唯一刷新写者），`cdr-codex-bridge` 只通过租约取 AT、不自存账号不自刷新。3 个 ChatGPT 订阅席位（Plus / ProLite / Free）组成账号池，单门店全员共享，并发 1/账号、会话亲和、429 冷却轮换；桌面端 Mac 保留独立账号与本地代理 `:18080`，云端独立登录、互不拉取；`tc-client` 已取消。

**DMIT 服务（`root@64.186.254.39`，Debian 12 x86_64，1 vCPU / 958 MiB）**：

| 服务 | 监听 | 关键配置 |
| --- | --- | --- |
| `tokencenter-headless`（用户 `tokencenter`） | `127.0.0.1:18090` | 配置 `/etc/tokencenter/headless.json`（0600）、账号 `/etc/tokencenter/accounts/`（0700/0600）；`MemoryHigh=64M` / `MemoryMax=96M`，RSS ~1–3 MiB；默认 `enabled=false`，零 GUI、零像素解码 |
| `cdr-tc-xray`（用户 `cdr-tc`） | `*:10444` | VLESS+REALITY，配置 `/usr/local/etc/cdr-tc/config.json`；路由仅放行 `user=cdr-tc-plugin` 的 TCP `127.0.0.1:18090`，默认拒绝（注意客户端 `email` 与路由 `user` 必须一致） |
| `cdr-codex-bridge`（用户 `cdr-codex`） | `127.0.0.1:8787` | CLIProxyAPI `v8.1.20` + 租约补丁；`BRIDGE_LEASE_ENABLED=true`、槽位 `slot-1,slot-2`；`GOMEMLIMIT=48MiB`；已 `systemctl enable` 自启 |
| `cdr-gateway`（用户 `cdr-shop`） | `127.0.0.1:8000` | 网关 chutumao 转发（`CHUTUMAO_ENABLED=true`、65s 超时、capabilities 4s）；`CODEX_V2_MAX_CONCURRENT=2`；环境由 `/opt/gateway-overseas/run.sh` 从 `/usr/local/etc/cdr-secrets/` 注入 |

**接口**：`GET /v1/chutumao/capabilities`、`POST /v1/responses`（SSE 透传、别名 `ctm-design-v1` → `gpt-6-astra`，`ctm_plan`/`ctm_review` 严格 schema、scene 几何+可选 `id`、PNG 结构/IHDR/CRC-32/zlib 校验、1 MiB 请求上限、32 KiB/512 KiB SSE 上限、2s/55s/60s 超时、零重试）；网关入口加 `/api/v1/chutumao/*`（门店 Bearer 鉴权）。Bridge 租约：`POST /internal/v1/accounts/:slot/lease`（ttl 180s）→ `POST .../lease/release`，`429 account_cooling_down` 切槽。凭证只存 SHA-256（网关 scope：capabilities/plan/review；bridge scope：bridge）。

**测试基线**：headless `cargo test --locked --offline` 103/103；网关 `pytest gateway-overseas/tests -q` 128/128；Go `go vet ./...` + `go test ./...` 115 包全过。提交：`token-shift` `363dcb8`、`Coreldraw-plug` `0d0f192`（均未 push）。

**已知边界**：slot-3（Free）plan 返回 `503 upstream_http_error`，headless 对 503 自动兜底至健康槽（实测 200）；`cdr5b` 原版与 stock `v8.1.20` 行为差异未逐项黑盒对比（旧二进制备份 `.bak-20261227`）；授权对外表述为「服务端托管订阅席位池」（唯一刷新写者、独占租约、凭证不下发）。

---

## 3. 待办任务（按优先级）

### 3.1 【关键路径】Windows 真机验收

> 下列 `D:\cdr-prepress-w12` 为早期验收证据。当前运行目录是 `D:\出图猫-最新版`；开发树与验收请先联系 WindowsAI。

- **构建机：** `win5090`（`SHERVES90`，`192.168.5.27`），Windows 11 x64；初验使用 CorelDRAW 2021 x64，现已由业主换为 CorelDRAW 2020 `22.0.0.412`，同时保留 X4 `14.0.0.701`。通过 `windows-remote-connect` 的 `run_win_ps.py` 登录。.NET 8.0.428 SDK 解压到项目目录 `D:\cdr-prepress-w12\tools`，未改全局工具链。用 Git 基线 `6e0f8af` 加 W12 两处修复构建；锁定的 IPC 1.0.0 未改动。
- **本机试运行：** `D:\cdr-prepress-w12\publish\portable-host-attach\cdr-desktop-companion.exe`。保留旁置 `windows-cdr-bridge.exe`、`xray.exe` 和 `resources\JapanColor2011Coated.icc`。构建注入 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn`。新版 NSIS 包在 `D:\cdr-prepress-w12\publish\installer-host-attach`，SHA-256 为 `dd8d489b476a6f03f7a735b3a111a1911598d06a09f8df8c728ab818a07f2cb1`，离线解包已核对修复后的边车及旁置资源，未运行安装程序。初版 `portable-local-test` 留作构建证据。当前产物未签名，仅供本机验收；随商业产品出售 ICC 文件的许可尚未确认。
- **已有实测：** `.NET publish`、`npm run check`、Tauri Release/NSIS、6 项无界面 JSON-RPC、Xray stdin 配置解析，以及 C# 与 Rust 用合成图输出嵌入 ICC 的 CMYK TIFF。免安装版验证了吸附、折叠/展开、本地拒绝格式错误的店员口令、网关拒绝格式正确的假口令，以及管理员密码拒绝、解锁和重新锁定。临时测试哈希已移除。Windows 构建日志与哈希见 `D:\cdr-prepress-w12\logs`。
- **COM 附加与撤销已复验：** CorelDRAW 2021 缺 ROT（`MK_E_UNAVAILABLE`）时，新边车经同会话单实例、版本及窗口 PID 核验后附加。伴侣 UI 读出 `4,000 × 500 mm · 8:1`。将合成 CMYK TIFF 置入后，PowerClip 内容计数从 `0` 到 `1`；一次 `Ctrl+Z` 回到 `0`，原框和形状 ID 保留。证据见 5090 `D:\cdr-prepress-w12\logs\com-inspect-selection.log`、`com-import.log`、`com-verify-undo.log`。现用 2020 也已通过边车 IPC 选框、置入及一次撤销，见下文；2022 尚未实测。
- **生产全链路已实测：** 业主在 5090 客户端登录后显示「隧道已连接」。Xray 仅监听 `127.0.0.1`，无认证 SOCKS5 握手返回 `05 FF`。用独立 `4000 × 500 mm` 门头框生成红金餐饮底纹，海外网关生图 `200`，同一图像四段下载均 `206`。四段合计 `560157` B，Windows 转出 `5944546` B 的 CMYK TIFF。点击「确认置入选框」后实际 PowerClip 含一张 CMYK 位图，一次 `Ctrl+Z` 后内容清空、原框 ID 保留。置入后本轮临时图像目录已清理。Windows 证据见 `com-prepare-live.log`、`com-inspect-live.log`、`com-verify-live-undo.log`。有效账密重启轮换和 8K 长传输未覆盖。
- **受控断流续传通过：** 5090 用仓库原版 `range_downloader.rs` 编译驱动，经独立 Xray 26.6.22 回环 SOCKS5 下载 `67,108,901` B 测试数据。第 2 段已写入 `3,145,851` B 后关闭该 TCP 连接，客户端约 2 秒后从字节 `19,923,076` 继续，其余三段均只请求一次；合并文件与源的 SHA-256 一致。复用已有分段、拒绝错误 `Content-Range` 均通过。证据见 `D:\cdr-prepress-w12\smoke\range-resume\summary.json`、`http-events.ndjson`；测试监听和临时数据已清理。此次覆盖断流恢复逻辑，生产线路与真实 8K 未受影响，也未作为本次结果。
- **X4 原生样稿通过：** 5090 已安装 `CorelDRAW X4 14.0.0.701`。以本地合成 CMYK TIFF 在 X4 中新建独立 `4000 × 500 mm` PowerClip，保存、关闭并重新打开 `D:\cdr-prepress-w12\smoke\x4-compat-gui\W12-native-x4.cdr`。文件 RIFF 标记为 `CDRE`（v14），重开后仍有一个原生矩形 PowerClip，内含一张 CMYK 位图（`Bitmap.Mode=5`）。证据见 `D:\cdr-prepress-w12\logs\CDR-W12-X4-1d7c5737a08843aa9b82b0311e65645a.log`。
- **2020 → X4 样稿终审通过：** 在 2020 通过实际边车 IPC 读取 `4000 × 500 mm · 8:1`，置入本地合成 CMYK TIFF，并以一次撤销确认原框保留；再次置入后，通过 CorelDRAW 保存选项 `Version=14` 写入 `D:\cdr-prepress-w12\smoke\W12-from-2020-v14.cdr`（`CDRE`，SHA-256 `712cb5494c5773a6c5558ea7d9c0224c9c0e3a56b968c5ac1aee909fbeb8964c`）。同机 X4 打开后确认只有一个原生矩形 PowerClip、原框尺寸不变、内部 CMYK 位图尺寸 `1000.2836 × 500 mm` 且居中。证据见 `D:\cdr-prepress-w12\logs\CDR-W12-V22-92831eb32f9046fc86575b570b73a20a.log` 和 `CDR-W12-X4-51479e8dad194953bd83e73cafc58deb.log`。此次复验使用合成图，生产生图仍以前次 2021 记录为准。日常同机操作顺序：2020 中用伴侣置入并另存 X4 版，再启动 X4 核查；返回伴侣前退出 X4，因为边车会拒绝同时存在多个 CorelDRAW 进程的会话。
- **历史 2021 样稿：** 该版最低保存 v15，旧 `CDR-Phase1-W12-v15.cdr` 在 X4 实开报格式不支持；通过旧版 CMX 导入也丢失原生 PowerClip。新稿已验证可直接用 2020 另存 v14。
- **复验入口：** SSH 命令在会话 0，用户桌面在会话 1。使用同一用户和权限的交互桌面，以独立测试文档操作。5090 验收前已有 `ProxyEnable=1` 和 `Meta Tunnel`，本机测试前后均相同。

### 3.2 【必须门店做】门店网络侧 TCP 10443 复测
- 已从 5090 所在网络实测连接 `64.186.254.39:10443` 成功，`https://gw.birdiecut.cn/` 返回 HTTP 200。若正式门店使用不同网络，仍须从店内 Windows 执行 `Test-NetConnection 64.186.254.39 -Port 10443` 复测。
- 再用门店客户端持店员口令拉取订阅、建立 VLESS+REALITY 隧道、经回环 SOCKS 访问海外网关 `http://127.0.0.1:8000/healthz`；复测其他地址/端口/UDP/错误凭证均被拒。

### 3.3 Codex 产品方向（按业主后续优先级，非待执行实验）
- 现状：gateway-overseas 的 Codex 通道指向 `127.0.0.1:8787`，桥接未部署，v1 能力关闭，禁用时生成返回 503 和 `X-CDR-Submission: not-submitted`。Nano Banana 3 已是可靠主力。
- 先确认真实用量与授权范围，再决定门店使用的上游、预算和并发。`codex_lab` 不在生产路由；旧[订阅桥接调研](docs/surveys/codex-sub-image-bridge.md)只作技术背景。
- 部署前复测海外机可用内存（门槛 250 MiB），给桥接设 `MemoryMax`。

### 3.5 Linux 无头（Track L1）剩余

- **slot-3 充值启用**：`shervesholmes@gmail.com` 当前 Free，plan 返回 `503 upstream_http_error`（兜底已生效）；充值升级后自动可用，无需改配置（若换账号需重新设备码登录并确认 `0600`、身份唯一）。
- **出图猫正式插件持久化接入**：独立 Windows 测试客户端已验收（10444 直连 + 环境变量凭证）；正式插件需把凭证写入受保护配置并接入 `X-CTM-Session` 会话亲和。
- **两仓库 push**：`token-shift` `363dcb8`、`Coreldraw-plug` `0d0f192` 均为本地提交，未 push（`token-shift` 远程 `github.com/sherves/token-shift`；`Coreldraw-plug` 无远程）。
- **可选**：`cdr5b` 与 stock `v8.1.20` 隔离黑盒契约对比（生成/编辑/鉴权/错误码/取消）。

### 3.4 【远期】`gw.hongtaozhouji.com` 过 ICP 后切回
- `.com` 域名当前被阿里云 ICP 拦截（403 `Server: Beaver`）；已改用已备案的 `birdiecut.cn` 子域名。
- `.com` 过审后，客户端把 `CDR_BOOTSTRAP_URL` 改为 `https://gw.hongtaozhouji.com` 重构建即可切回，服务器零改动（`gw.hongtaozhouji.com` 的 Caddy 站点块与证书已保留）。

---

## 4. 关键经验与坑（务必先读，避免重复踩坑）

1. **Mac 本地 `dig` 被代理 fake-ip 污染**（`198.18.x.x` 是假 IP）。DNS 验证必须用 DoH：`https://dns.google/resolve?name=<域名>&type=A`。
2. **部署代码的 tar 必须 `--strip-components=1`**（archive 路径 `gateway-x/app/…` → `release/app/…`）。曾用 2 导致文件摊到 release 根目录。
3. **真实即梦 CLI 是 `dreamina-canvas`**（非 SPEC 所写 `dreamina`）；v1.5.2 公开契约**无任何 URL 字段**（`resource get` 明示不签发直链，`resource download` 仅落地文件）。
4. **即梦 CLI 调用须**：`runuser -u gateway-cn -- env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS HOME=/var/lib/gateway-cn /opt/gateway-cn/bin/dreamina-canvas --profile gateway-cn --region cn --format json --non-interactive …`（绝对路径；root 的 PATH 无此 CLI）。
5. **海外机实际约 958 MiB 总内存**，可用量随负载变化。部署前必复测（门槛 250 MiB），并给 systemd 服务设 `MemoryMax` 防 OOM 波及存量服务。
6. **海外机存量 x-ui（Xray 26.6.22）与 sub-hub 严禁触碰**；门店实例用独立凭证/用户/配置。
7. **国内机存量业务须避让**：Caddy（80/443，birdiecut.cn）、hongtao-mini（8100）、frps（7000）、RustDesk（21115-21119）、tailscaled、sshd。Caddy 只允许**追加**站点块，先 `caddy validate` 再 `systemctl reload`（**不 restart**）。
8. **Gemini 模型名以 Google 官方在售为准**：用 `gemini-nano-banana-3`（旧默认 `gemini-3.1-flash-image-preview` 是已停用的 Nano Banana 2）。改模型名时用业主的真实 Key 调官方模型列表 API 核实，勿凭猜。
9. **客户端网关 URL 必须保持可配置**（不硬编码），支撑日后从 birdiecut 子域名换回 `.com`。
10. **改任何代码前先看文件所有权**，改完跑对应测试再提交；测试入口见 [ServerAI 交接](SERVERAI_HANDOFF.md)。
11. **Xray 路由 `user` 必须与客户端 `email` 精确一致**（`cdr-tc-xray` 曾因 `cdr-shop-plugin` / `cdr-tc-plugin` 不一致，认证成功仍落默认拒绝，日志 `accepted ... >> blocked`）。改完先 `xray run -test -config` 再重启。
12. **headless/bridge 构建在 DMIT 原生编译**（`CARGO_BUILD_JOBS=1` / `GOMAXPROCS=1`，1 核机防 OOM）；Mac 交叉编译曾因 `ring` 的 cc-rs 与 zig 的 `--target` 解析冲突失败，勿用 zig 交叉编译 headless。
13. **Codex CLI 经 TokenCenter 本地代理长任务可能 SSE 断流**（`stream disconnected before completion` / `quota_exhausted` 退出码 42）：断流前落盘的工作保留，守卫复查仍 `ready`；续跑时先核对落盘进度再派新一轮，勿重复已完成工作。长任务优先 `-s danger-full-access`（可 SSH/写双仓库）。
14. **Free 席位不支持 `gpt-6-astra`**：slot-3 plan 返回 `503 upstream_http_error` 属预期，靠 headless 兜底；勿把 Free 参与轮询误判为账号失效。

---

## 5. 历史 Worker Swarm 机制（归档，不自动续跑）

- **启动器：** `/Users/sherves/Dropbox/skills/codex-cli-rotation/scripts/run_codex_task.py`（用法见该技能 `codex-cli-rotation`）。
- **账号：** 3 个账号一起接入，额度空了自动切换（退出码 42 按技能轮换流程处理）。模型统一 `gpt-6.2-sol`、reasoning `high`。
- **沙箱：** 纯编码 Worker 用 `--sandbox workspace-write`；需 SSH 出站/网络安装的用 `--sandbox danger-full-access --bypass-approvals`。
- **文件所有权严格互斥**（每个 Worker 只能动自己目录，严禁越界、严禁 git commit）。各 Worker 范围见其提示词与 git 历史。
- **既有 Worker 会话 ID**（`--resume` 复用，避免丢进度）：
  - W1=`01a26021-60bb-7192-8276-4f24b5203a11` · W2=`01a26021-60bb-75e3-94a3-2cf583619ab0` · W2fix=`01a26039-142e-7a50-8c5c-1b87be89b0b7` · W3=`01a26021-60bb-7971-9aa1-1be3f594913c` · W4v2=`01a26024-e576-7100-ac63-c17e2b750891` · W5=`01a26030-3b22-7232-a14b-857359c4bf2b` · W6=`01a26039-142e-7810-b1a0-f6de9ffa2194` · W7=`01a2603b-9e6e-7ab2-8334-390a923b72f1` · W8=`01a26044-eea4-7263-ab3f-e8a5bbb50914` · W9=`01a2604c-611b-7983-8f3c-b96fb3ddb1eb` · W10=`01a2604c-611b-79c1-a691-6bab4a022ccb` · W11=`01a2605a-8b02-7dd3-a79e-3de12acbac35`
- **Gemini API Key 秘密存放**，不透露给其他 AI（不写进任何 Worker 提示词）。
- 全部 Worker 提示词/日志/总结在 `/private/var/folders/0q/gb77spn5029c_lmpzv_pfb9m0000gn/T/opencode/codex-swarm-phase1/`。

---

## 6. 六大铁律（红线，详见 SPEC.md §2）

1. **客户端代理零落盘、零系统代理入侵**：xray 配置经内存 stdin 管道注入（`xray run -config stdin:`），硬盘严禁出现明文节点配置；不改 Windows 系统代理注册表、不装 TUN；本地代理仅监听 `127.0.0.1` 随机端口 + 每次启动随机一次性 32 位 SOCKS5 账密（仅内存）。
2. **国内 ECS 禁止公网分发图片**：网关进程下发 <2KB `AES-256-GCM` 加密订阅，转发即梦参数和短期私有 OSS 链接。同机隔离任务允许临时下载、仅经同地域内网上传 OSS，完成或失败立即清理。门店直连 OSS 取图。**海外机零像素解码**：256KB 分块写 `/tmp/cdr_cache`、HTTP Range、30 分钟清理，严禁 Pillow/OpenCV。
3. **海外路由硬锁**：门店专用账号流量强制回环重定向至海外机 `127.0.0.1:8000`，逆向提取节点也只能访问该回环。
4. **印前重计算 100% 在店员 Windows 本地**：OCR、ICC 转 CMYK、K100 提纯、刀线拟合、拆层融合。
5. **CDR 原生对象 + 单步撤销**：只写标准 CMYK/RGBA 位图、美工字、闭合贝塞尔、PowerClip；每次写入包在 `BeginCommandGroup`/`EndCommandGroup`，一次 `Ctrl+Z` 干净撤回。
6. **第三方凭证 100% 服务端驻留**：Gemini Key / Codex OAuth / 即梦登录态全在服务器，客户端只有一枚可随时作废的店员口令。

---

## 7. Phase 1 验收状态总览

| 验收项 | 状态 | 备注 |
| --- | --- | --- |
| 海外隧道部署 + 回环验收 | ✅ 通过 | `overseas-tunnel-acceptance.md` |
| 国内 gateway-cn 部署 + 认证 | ✅ 通过 | `domestic-gateway-deploy.md` |
| 公网入口（HTTPS + 认证 Bootstrap） | ✅ 通过 | `gw.birdiecut.cn`，ICP 不拦截 |
| 海外 gateway-overseas + Nano Banana 3 出图 + Range | ✅ 通过 | `overseas-gateway-deploy.md` |
| 即梦生图入口 | V5 已上线 | 17 款图片，RC11 已交付；正积分实单未验 |
| windows-cdr-bridge 真机编译 | 通过 | 5090 已发布；2021 下 COM、置入和单步撤销通过 |
| desktop-companion 真机构建 | 通过 | 5090 免安装版和 NSIS；已验证窗口、设置和选框读取 |
| 5090 到 TCP 10443 | 通过 | 正式门店若为不同网络，仍需现场复测 |
| Codex 订阅桥接 | 生产关闭 | 无实图和扣量证据，Switcher 实验结案 |
| 5090 端到端验收（选框生图→CMYK→PowerClip→撤销） | 通过 | Nano Banana 3 生产请求及四段 `206` 下载 |
| Windows 受控断流续传 | 通过 | 64 MiB 合成数据，经回环 SOCKS5；生产线路闪断未测 |
| X4 终审 | 通过 | 2020 边车置入合成 CMYK 图，另存 v14 并在同机 X4 核验尺寸、位图和原生 PowerClip |

---

## 8. 接手模型第一步该做什么

1. 通读本文档、[SPEC.md](SPEC.md) §2、§3、§7 和 [ServerAI 角色交接](SERVERAI_HANDOFF.md)。
2. 核对 Mac 工作树与 Dropbox 公告、ServerAI 来信和已发回执。优先处理业主最新指令，避免重复试单或切服务。
3. 若继续主线，先核对门店线路和印前验收缺口；涉及生产闪断、重启或真实消费的操作先确认窗口和授权。
4. 任何服务器改动前：复测内存、避让存量服务、密钥不进 git、改完跑对应测试再提交。
5. 接手 Linux 无头部分：先读 §2.5 与 `../兴趣app/docs/headless-accounts.md`、`../兴趣app/docs/bridge-lease-integration.md`；代码在 `../兴趣app/token-shift/headless/`、`../兴趣app/bridge-lease/`，网关转发在 `gateway-overseas/app/chutumao.py`。
