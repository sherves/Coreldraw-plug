# CDR 印前 AI 伴侣 · 交接文档（当前状态与接手指南）

> **接手日期：** 2026-12-10 深夜。本文档是给接手模型/业主的**完整交接**，读完即可无缝继续，无需依赖任何历史对话。
> **产品需求与六大铁律**见 [SPEC.md](SPEC.md)；**各模块部署实测证据**见 `docs/deployments/`；**调研报告**见 `docs/surveys/`。
> **铁律：明文密钥/口令严禁写入将进 git 的文件**，只存服务器受保护配置或以结构化总结转交业主。本文档同样遵守——只写密钥的**存放位置**，不写密钥值。

---

## 0. 一句话现状

**Phase 1 服务端已全部部署并运行**（国内网关、海外隧道、海外算力网关均实测通过，公网入口已打通）；**客户端代码已全部完成**（desktop-companion + windows-cdr-bridge），**只差 Windows 真机构建验收**。剩余两件事：① Windows 真机构建（关键路径）；② Codex 订阅桥接（可选补充，等业主提供 3 账号凭证）。

---

## 1. 如何接入（接手方最先要看的一节）

### 1.1 代码仓库
- **位置：** `/Users/sherves/Documents/Coreldraw-plug`（这台 Mac；接手方同样在这台 Mac 的同一 OpenCode 里继续，接入信息全部现成，无需拷贝或推送）。
- **仅本地 git 仓库，无远程**（`git remote -v` 为空）。分支 `main`，工作区干净，最新提交 `750a6b6`。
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
| Codex 订阅账号凭证（3 个） | **尚未提供**；就绪后由协调者经 SSH/SCP 秘密传入海外机受保护目录，不进 git、不写进任何 Worker 提示词 | 待业主 |

### 1.4 客户端编译时的网关地址
- desktop-companion **不硬编码网关 URL**：编译期用环境变量 `CDR_BOOTSTRAP_URL` 注入默认值，管理员面板可会话级覆盖。
- **生产构建应注入 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn`**（见 `desktop-companion/README.md`）。日后 `.com` 过审，改这一处重构建即可切回。

---

## 2. 已完成工作（全部已部署 + 实测，非纸面）

| 模块 | 状态 | 关键提交 | 实测证据 |
| --- | --- | --- | --- |
| gateway-cn（国内网关） | ✅ 运行，仅绑 `127.0.0.1:18000`，systemd 自启 | `2e50ec3`、`59c1afd` | `docs/deployments/domestic-gateway-deploy.md` |
| 公网入口域名切换 | ✅ `gw.birdiecut.cn`（已备案子域名）打通，ICP 不拦截 | `b4f9429` | 同上（协调者补验节） |
| 海外门店隧道 | ✅ `cdr-shop-xray.service`，VLESS+REALITY，TCP `10443`，独立凭证/用户 | `180ef0a` | `docs/deployments/overseas-tunnel-acceptance.md` |
| gateway-overseas（海外算力网关） | ✅ 运行，`cdr-shop` 用户，仅绑 `127.0.0.1:8000`，Nano Banana 3 实测出图 + Range 断点续传 | `911bee7`、`73dbc36` | `docs/deployments/overseas-gateway-deploy.md` |
| 即梦 CLI | ⚠️ 已装 `dreamina-canvas` v1.5.2、扫码授权完成；但 CLI 公开契约**无 CDN 直链字段** → 即梦生图入口 **Phase 1 暂关** | `59c1afd` | `docs/deployments/domestic-cli-install.md` |
| windows-cdr-bridge（W9，C# .NET 8 边车） | ✅ 代码完成，**待 Windows 真机编译** | `8795f63` | — |
| desktop-companion（W10，Tauri v2 客户端） | ✅ 代码完成，**待 Windows 真机构建** | `1e0c11e` | — |
| Codex 订阅桥接调研（W11） | 📐 设计完成（推荐 CLIProxyAPI v8.1.20 + 三账号轮换） | `1e0c11e` | `docs/surveys/codex-sub-image-bridge.md` |

> 即梦入口暂关不阻塞使用：客户端生图改走海外 **Nano Banana 3**（已实测出图）。待即梦 CLI 更新提供直链后，仅改配置即可重开。

---

## 3. 待办任务（按优先级）

### 3.1 【关键路径】Windows 真机构建验收
- `desktop-companion`（Rust/Tauri）与 `windows-cdr-bridge`（C# .NET 8）**必须**在 Windows + CorelDRAW 2020–2022 真机上编译运行。本 Mac 无 Rust/.NET/Node 工具链，只做了静态验证。
- 构建前置：按 `desktop-companion/README.md` 放入三件部署资产（Windows x64 的 `xray` exe、`windows-cdr-bridge` exe、`JapanColor2011Coated.icc`），并设 `$env:CDR_BOOTSTRAP_URL="https://gw.birdiecut.cn"`。
- 真机验收项（详见 `desktop-companion/README.md` 与 SPEC.md §7）：窗口吸附、SOCKS5 随机端口/随机一次性账密、4 线程 Range 下载、系统代理未入侵、PowerClip 置入、一次 `Ctrl+Z` 干净撤销、另存 CDR X4 在终审机原样呈现。
- 备注：业主的 ssh config 里有 `win5090`（192.168.5.27）与 `hongtao-win`（100.83.30.23）两个 Windows 别名，**或许**可远程接入构建；但需确认其上有所述工具链且允许编译。

### 3.2 【必须门店做】门店网络侧 TCP 10443 复测
- 服务器回环验收不覆盖门店网络。须从**店内 Windows** 执行 `Test-NetConnection 64.186.254.39 -Port 10443`，确认 `TcpTestSucceeded`。
- 再用门店客户端持店员口令拉取订阅、建立 VLESS+REALITY 隧道、经回环 SOCKS 访问海外网关 `http://127.0.0.1:8000/healthz`；复测其他地址/端口/UDP/错误凭证均被拒。

### 3.3 【可选补充】Codex 订阅桥接部署
- 现状：gateway-overseas 的 Codex 通道指向 `127.0.0.1:8787`，桥接未部署，选中 Codex 会返回**干净 502**（非崩溃）。Nano Banana 3 已是可靠主力，此项不阻塞使用。
- 需要：业主提供 **3 个 Codex 账号凭证**。协调者经 SSH/SCP 秘密传入海外机受保护目录（不经任何 AI 提示词、不进 git），再部署桥接（设计见 `docs/surveys/codex-sub-image-bridge.md`）。
- 部署前复测海外机可用内存（门槛 250 MiB），给桥接设 `MemoryMax`。

### 3.4 【远期】`gw.hongtaozhouji.com` 过 ICP 后切回
- `.com` 域名当前被阿里云 ICP 拦截（403 `Server: Beaver`）；已改用已备案的 `birdiecut.cn` 子域名。
- `.com` 过审后，客户端把 `CDR_BOOTSTRAP_URL` 改为 `https://gw.hongtaozhouji.com` 重构建即可切回，服务器零改动（`gw.hongtaozhouji.com` 的 Caddy 站点块与证书已保留）。

---

## 4. 关键经验与坑（务必先读，避免重复踩坑）

1. **Mac 本地 `dig` 被代理 fake-ip 污染**（`198.18.x.x` 是假 IP）。DNS 验证必须用 DoH：`https://dns.google/resolve?name=<域名>&type=A`。
2. **部署代码的 tar 必须 `--strip-components=1`**（archive 路径 `gateway-x/app/…` → `release/app/…`）。曾用 2 导致文件摊到 release 根目录。
3. **真实即梦 CLI 是 `dreamina-canvas`**（非 SPEC 所写 `dreamina`）；v1.5.2 公开契约**无任何 URL 字段**（`resource get` 明示不签发直链，`resource download` 仅落地文件）。
4. **即梦 CLI 调用须**：`runuser -u gateway-cn -- env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS HOME=/var/lib/gateway-cn /opt/gateway-cn/bin/dreamina-canvas --profile gateway-cn --region cn --format json --non-interactive …`（绝对路径；root 的 PATH 无此 CLI）。
5. **海外机可用内存约 320–365 MiB**（2C2G 实为 ~958 MiB 总内存）。部署前必复测（门槛 250 MiB），并给 systemd 服务设 `MemoryMax` 防 OOM 波及业主个人代理。当前 gateway 占约 37 MiB，余量充足。
6. **海外机存量 x-ui（Xray 26.6.22）与 sub-hub 严禁触碰**；门店实例用独立凭证/用户/配置。
7. **国内机存量业务须避让**：Caddy（80/443，birdiecut.cn）、hongtao-mini（8100）、frps（7000）、RustDesk（21115-21119）、tailscaled、sshd。Caddy 只允许**追加**站点块，先 `caddy validate` 再 `systemctl reload`（**不 restart**）。
8. **Gemini 模型名以 Google 官方在售为准**：用 `gemini-nano-banana-3`（旧默认 `gemini-3.1-flash-image-preview` 是已停用的 Nano Banana 2）。改模型名时用业主的真实 Key 调官方模型列表 API 核实，勿凭猜。
9. **客户端网关 URL 必须保持可配置**（不硬编码），支撑日后从 birdiecut 子域名换回 `.com`。
10. **改任何代码前先看文件所有权**（Worker 间严格互斥，见 §5）；改完跑对应测试（gateway-cn 27、gateway-overseas 14）再提交。

---

## 5. Worker Swarm 机制（用 Codex CLI 委派编码/审计）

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
2. **国内机零图片字节**：只下发 <2KB `AES-256-GCM` 加密订阅 + 字节官方国内 CDN 直链文本，门店百兆宽带直拉。**海外机零像素解码**：256KB 分块写 `/tmp/cdr_cache`、HTTP Range、30 分钟清理，严禁 Pillow/OpenCV。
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
| 即梦生图入口 | ⚠️ Phase 1 暂关 | CLI 1.5.2 无直链字段，待 CLI 更新 |
| windows-cdr-bridge 真机编译 | ⏸ 待做 | 需 Windows + CDR |
| desktop-companion 真机构建 | ⏸ 待做 | 需 Windows + CDR |
| 门店网络 TCP 10443 复测 | ⏸ 待做 | 需店内 Windows |
| Codex 订阅桥接 | ⏸ 待做（可选） | 需业主 3 账号凭证 |
| 真实门店设备端到端验收（选框生图→CMYK→PowerClip→撤销→X4） | ⏸ 待做 | 依赖上述真机项 |

---

## 8. 接手模型第一步该做什么

1. 通读本文档 + [SPEC.md](SPEC.md) §2（铁律）与 §7（验收标准）。
2. 验证 SSH 接入：`ssh -o BatchMode=yes aliyun-ecs 'echo ok'` 与 `ssh -o BatchMode=yes cdr-overseas 'echo ok'`。
3. 跑一遍两个网关的测试确认代码健康：`gateway-cn/.venv/bin/python -m pytest tests/ -q`（27）与 `gateway-overseas/.venv/bin/python -m pytest tests/ -q`（14）。
4. 与业主确认下一步推进哪条：**3.1 Windows 真机构建**（关键路径）还是 **3.3 Codex 桥接**（需先收 3 账号凭证）。
5. 任何服务器改动前：复测内存、避让存量服务、密钥不进 git、改完跑测试再提交。