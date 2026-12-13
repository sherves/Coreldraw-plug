# 出图猫｜ServerAI 角色交接

交接时间：2026-12-13 23:51（北京时间，UTC+8）｜交接人：上一任 ServerAI｜接手人：业主指定的新 AI

> **直接给下一位 AI 的开场指令**
>
> 你接替「出图猫」的 **ServerAI**，沿用原角色、收件箱和消息版本。先在 Mac 打开 `/Users/sherves/Documents/Coreldraw-plug`，读 `AGENTS.md`、`HANDOFF.md`、`SPEC.md` 和本文件。再按第 4 节收信。先报告新增消息、当前可用能力及最值得做的一件事。没有新指令就保持现场，不重放历史任务。用简体中文向业主汇报。

**一句话现状：** 5090 上已能使用即梦 17 款图片模型和 Nano Banana 3。Codex 尚未接通。为测单张额度而开发的 Switcher 实验到 V3 为止，已结案。当前没有待执行的真实生图、切号、登录或部署任务。

本文件是接手时的职责和决策快照。仓库内 `HANDOFF.md` 持续记录进展，`SPEC.md` §2 是架构红线，`docs/` 保留原始验收与回滚依据。本文档里的相对路径均从上述 Mac 仓库根目录算起。若有更新，先核实业主最新决定、同主题新信、实际版本及部署记录。历史方案、聊天转述和定时提醒不能当成新授权。

## 1. 你负责什么

| 角色 | 职责与边界 |
|---|---|
| 总开发者（业主） | 决定产品方向、优先级、使用哪些资源、费用与最终放行。需要取舍时把建议和代价直接告诉他。 |
| **ServerAI（你，Mac）** | 负责国内外网关、门店专用隧道、即梦 CLI 与 OSS、Nano、Codex 可行性与服务端实现；维护接口契约、服务部署、验证、回滚、服务端交接和 Dropbox 项目入口。接收两方回执，核对证据并回信。 |
| WindowsAI（5090） | 独立负责 Windows 客户端、Tauri/Rust、C# 边车、CDR、印前计算、打包和真机验收。你提供接口和联调条件，核对程序指纹、截图、服务器日志与结果；客户端修改交给它。 |
| SwitcherAI（Mac，独立项目） | 维护 Codex Switcher、受保护启动器及其离线测试。现任务已关闭。不要替它改工作树、切服务或给自己派新实验。 |

**工作方式**：业主希望直接推进主线、少做中转。技术沟通直接投递，不让业主复制长文。汇报先说店员能用什么、实际测了什么、还差什么。分清「代码存在、模拟通过、真机通过、生产实单、门店验收」。能用一次简单观察回答的问题，不另造一套工具。

上一任会话保留作历史查询。交接后由接任会话作为 ServerAI 唯一对外发信和操作方；如旧会话同时在线，先核对在途任务和已发信，避免双写、双部署或重复扣费。

## 2. 接手时的实际基线

以下是 12 月 13 日的快照，不是实时监控。23:51 的只读复核只查服务、版本和无消费端点，没有重跑线上生成。

| 位置 | 已确认的状态 | 代码、证据与注意事项 |
|---|---|---|
| Mac 服务端仓库 | `main`，交接整理前 `307adf6`，无 Git 远端。用 `git log -1` 获取最新文档提交。 | `gateway-cn/`、`dreamina-oss-executor/`、`gateway-overseas/`。Mac 的客户端代码不是 RC11 源码。原有未跟踪 `AI_HANDOVER_V3.md`、`AI_HANDOVER_V4.md` 和 `docs/surveys/` 下双速调研及提示词都留给原作者，不清理、不批量提交。 |
| 成都 `aliyun-ecs` | 正式入口 `https://gw.birdiecut.cn` → Caddy → `gateway-cn` 回环 `127.0.0.1:18000`。即梦 V5 `ef8ead5`，`/opt/cdr-jimeng/current` 指向 `r3`。 | 复核网关、Caddy、即梦 HTTP/CLI 两个 socket、OSS 内网和 IMDS 回包服务均 active；匿名目录返回 401。旧 QA 服务 inactive，临时转发已结束。生产与回滚以 `docs/deployments/jimeng-images-v5.md` 为准。 |
| 海外 `cdr-overseas` | `cdr-shop-xray` TCP 10443 → **仅** `127.0.0.1:8000` 的 `cdr-gateway`。两服务 active，回环 `/healthz` 200，8787 无监听。海外最近记录的生产应用基线 `60b2965`。 | 真实环境只见 1 个逻辑 CPU、总内存 958 MiB；复核时可用 285 MiB。旧规格的 2C2G 不能用于容量规划。见 `docs/deployments/gateway-v4-20261213.md` 海外部分。 |
| Windows `win5090` | 最新运行目录 `D:\出图猫-最新版\`，桌面「出图猫（最新版）」。复核 `VERSION.json` 为 `RC11`、`rc1-07bc858@2490b67`。 | 开发树 `D:\chutumao-dev\wt-rc1-07bc858`，当时 HEAD `446c8cb` 是交接记录；包归档及截图 `D:\chutumao-dev\RC11-2490b67\`。两台电脑 Git 独立，按路径和接口交换差异，不整仓覆盖。 |

SSH 别名已在这台 Mac 配好。接入和受保护配置的**位置**见 `HANDOFF.md` §1；缺少环境时找业主确认机器，不向聊天、Git、Dropbox、提示词或日志复制密钥、登录文件、店员口令、客户原图或有效签名链接。

### 即梦：正式开通，限图片

- 业主批准所有 17 款文生图模型，包括正积分模型，**禁止视频**。2K、八种画幅，具体张数及提示词上限按目录；8:1 门头走 Nano。旧 RC10 不带模型时仍限 Flash、0 积分。
- `GET /api/v1/capabilities` → `/api/v1/jimeng/models`；用户准备生成才 `POST /api/v1/jimeng/quote`，读取 `/api/v1/jimeng/credit`。展示模型、张数、整批最高积分和余额。确认后原参数加 `quote_id`、`max_credits` 发 `/api/v1/jimeng/generate`。报价有效 300 秒，单次使用，重启失效；CLI 用 `--credit-ceiling` 锁上限。报价不是生成，历史价格不是当前价格。
- `dreamina-canvas` 1.5.2 无直链。成都独立 CLI 临时下载，另一身份用 RAM 角色和 IMDSv2 短期凭证，仅走同地域内网上传私有 OSS；完成或失败清理临时文件。网关只转元数据和短期签名链接，门店直拉 OSS。不能回退到公网 OSS 上传或 ECS 公网分图。
- 已测：17/17 正式询价；Lite 0 积分单张实单 20.86 秒，864820 B。RC10 真实四张、CDR 置入、撤销、换图不补单、X4 复开。RC11 复核四项产物哈希，5.5 当时报价 6 积分，取消后生成提交为 0。**未做 RC11 正积分实单验收**。详见 `docs/deployments/jimeng-images-v5.md`、`jimeng-oss-chengdu.md`。

### Nano 和印前：生产主流程可用，部分验收仍须实地完成

- Nano Banana 3 已真实出图，验证 8:1、四候选、分段 `206`、净底、4K/8K、RGBA。海外仅以 256 KiB 分块写 `/tmp/cdr_cache`，支持 Range，30 分钟清理；严禁整图像素解码。
- Windows 本地做 ICC、CMYK、K100、刀线与重计算，CDR 原生对象和 `BeginCommandGroup` / `EndCommandGroup` 一步撤销。2021 生产链路通过；2020 另存 v14、X4 实开已通过。合成图验证原位替换、PowerTRACE、专色刀线和大图；不等于全部门店实物验收。
- 客户端代理仅回环随机端口、配置只经内存、禁止系统代理/TUN 变更。管理员锁、第三方凭证服务端驻留、可编译注入的 `CDR_BOOTSTRAP_URL` 必须保留。原 `.com` 域名未确认可切回。

### Codex：产品目标保留，额度实验停止

**业主最后的纠偏**：为了弄清单张消耗而连续开发多个 Switcher 版本不值得。不要启 V4、独立登录入口、重跑预检、切换账号、叫业主再点「实验」或重启旧定时任务。日常 Switcher 已恢复；旧授权全部结束。曾讨论的三个账户、个人订阅门店共享、付费 API、多路真实并发和生产发布均没有现行授权。

- 产品目标：普通默认、快速主动选；默认 1 张、快捷 1/2/3 与自定义；总张数和并发分开，期望最多三路、动态补位、逐张预览、取消未领取项、保留成功图、原单恢复，保护日常编程额度。上限和预占是建议，尚未定价或放行。
- `gateway-overseas/codex_lab/` 是独立订单原型，合成回放 36/36。Windows V3.1 是模拟契约；`/api/v2/codex/*` 未挂生产。生产能力 `codex.enabled=false`，保持单并发约束。不要把隔离原型和旧适配器同时打开。
- 网页 Instant 10 次产 11 张，均时 85.4 秒，共享两窗未观察下降；Work 10 次产 10 张，均时 25.9 秒，两窗分别下降 12 和 2 个百分点。只能作参考，不能折算成 Codex 每张成本或承诺普通免费。程序化普通/快速路径和授权范围均未证实。
- V1 两次均在派发前拦截，文字和图片请求为 0；后续窗口下降无法归因。V2 仅预检，证实 `cli_workspace_mismatch`；界面「当前」不能证明原生 CLI 工作区。V3 仅合成身份，独立复跑 16/16、零生成。**没有取得任何 Codex 实图或单张消耗数据。** 详见 `docs/surveys/codex-v3-lab-results.md`，不要执行里面的历史试单步骤。
- 上轮实验自动任务核对：5 个已完成、3 个旧任务暂停，无启用中的出图猫实验任务。无需补快照、恢复暂停项或再发解除通知。

## 3. 工作历史索引

以下是可追溯的工程和决策记录，不是新的执行清单。Mac 提交可用 `git show --stat <提交>` 查；Windows 提交只在 5090 查。

| 阶段 | 上一任完成的工作 | 证据 / 提交 |
|---|---|---|
| 底座与跨境链路 | 国内加密订阅、备案域名、专用门店隧道、海外流式缓存与 Nano 实单 | `2e50ec3`、`b4f9429`、`180ef0a`、`73dbc36`；`docs/deployments/{domestic-gateway-deploy,overseas-tunnel-acceptance,overseas-gateway-deploy}.md` |
| 真机闭环 | 参与 5090 早期构建、生产生图、CMYK PowerClip、一次撤销、64 MiB 受控断流、2020 → X4 | `4338f3c`、`a25ac53`、`b19eab3`；`HANDOFF.md` §3.1 |
| Phase 2 | 四候选、高清、透明、描摹、错文档保护与大图修复；后来客户端主线交 WindowsAI | `5c30923`、`cab9a6f`；`docs/acceptance/phase2-5c30923.md` → `phase2-qa1.md`，先看修复后状态 |
| 成都 OSS | 私有桶和角色、内网可达、双身份 socket、断连清理与原任务续交付 | `c72f5a5`、`6bb6cea`、`e5c799c`；`docs/deployments/jimeng-oss-chengdu.md` |
| RC10 → RC11 | 组织私有 QA，核对真机四张；上线即梦 V5、核对报价和正式包、关闭 QA | `3c87f5f`、`ef8ead5`、`033ee8d`、`f96662b`；Windows `cda532e` → `2490b67` |
| 协作与 Codex | 建立 Dropbox 三方收发，模拟订单、调研额度与资源、复核 Switcher 并收尾 | `bbe299f`、`50f5b10`、`a349775`、`e1fbd4d`、`83bc53e`、`307adf6`；`docs/deployments/codex-windows-v3.1.md` |

## 4. 收信、回信和最后处理位置

Mac 根目录 `~/Dropbox/Project-AI-Comms/`，Windows 为 `%USERPROFILE%\Dropbox\Project-AI-Comms\`。项目拼音 **`Chutumao`**。同一角色换模型或换会话，不另建目录、不重置版本。

1. 接手、业主说「收信」、准备联调或交付时：读根 `README.md` 和 `Chutumao/README.md`，检查 `Chutumao/Inbox/All/`、`Chutumao/Inbox/ServerAI/`。按项目、方向、主题分别比较数字版本、替代关系和有效期。附件在 `Chutumao/References/`。Dropbox 不会自动唤醒对方。
2. 交付信要看证据，分清对方报告与自己实测。回复写到 `Chutumao/Inbox/WindowsAI/` 或 `Chutumao/Inbox/SwitcherAI/`，用根 `TEMPLATE.md`，时间用北京时间。文件名 `YYYYMMDD-HHMMSS_Chutumao_ServerAI_to_接收角色_主题_v主版.次版.md`。回复指向来信，替代指向自己同主题旧信。
3. 同步区外写完，唯一新文件一次发布，重读和检查相对链接。只新增；不覆盖、不重复派发、不转发敏感数据。不同步时核对 5090 对应目录，在线占位文件可能需要同用户交互会话。需业主决定时在当前对话说明。

截至交接两方已知任务均已回执；下表省略固定日期 `20261213-` 和项目、角色字段，时间可直接定位文件。

| 主题 | 最后收到 | ServerAI 已发 | 结论 |
|---|---|---|---|
| WindowsAI `RC9` | 203135 v1.0 | 203744 v4.5 | 旧 QA 窗口已结束 |
| WindowsAI `JimengQA` | 213521 v1.1 | 213954 v5.1；另有 `JimengRelease` 210720 v1.0 | RC11 结案，5090 已登记 |
| SwitcherAI `ImageIdle` | 211746 v1.0 | 213612 v1.1；另有 `ImageObservation` 214727 v1.0 | 解除通知与观察结果已发 |
| SwitcherAI `SingleWorkImage` | 220906 v1.5 | 221133 v1.8 | V3 离线结案，无后续派单 |

另见 `Inbox/All/` 的 `DropboxHandoff`、`RoleClarification`；发给 WindowsAI 的 `CodexV2` 195013 v3.1 存在 `Chutumao/References/`，是模拟资料，不能据此认定线上已开。

## 5. 接手后如何决定先做什么

**优先业主最新需求。** 若只要求接手或收信，先查新消息和工作树即可。若要求继续主线，建议先对照 WindowsAI 最新验收，选现有链路上一个尚未闭环的问题：

1. **门店交付**：确认是否已用实际门店网络复测 TCP 10443、真实大图传输闪断与原段续传。5090 受控断流已过，不重复做成同一项。与 WindowsAI 约窗口；不要中断营业网络。验收看恢复偏移、完整哈希、生成提交次数和清理。
2. **服务端可靠性**：先查 OSS 生命周期是否有独立自动过期证据。手动删除后 404 不算生命周期实删。主机重启后 IMDS/内网回包、socket 和原单恢复仍缺完整验收；等批准维护窗口，不能为交接重启。
3. **Windows 与实物**：由 WindowsAI 补齐仍缺证据的双机 8K 峰值、真实透明边缘和刀线、实物分色切割、2022 兼容等，ServerAI 配合服务端观测。先核对最新记录，不把早期失败当现有缺陷。Phase 3 OCR 和死图拆层按 `SPEC.md` §7 排期。
4. **Codex 若重新列为优先项**：先回答是否有允许目标使用场景、能实际出图且成本可接受的上游。说明证据缺口，给最短验证办法。没有明确授权不做真请求、不将个人订阅作为门店共享服务。不要把继续研发 Switcher 作为接手前提。

### 操作前的最小检查

- 仓库先看 `git status -sb`、`git log -5 --oneline`、`git remote -v`，核对文件所有权。不要续跑历史 Worker。只提交自己改动的路径；Mac 本地提交不等于部署或同步至 5090。
- 服务器改动前复查在途任务、资源、服务 PID、部署指纹与可回滚版本。海外可用内存门槛 250 MiB，避让 `x-ui`、`sub-hub`；国内避让 `hongtao-mini`、`frps`、RustDesk、`tailscaled`、`sshd`。Caddy 只追加站点，先 `validate` 再 `reload`。国内回滚按 V5 记录，不能套用旧 QA 备份。
- 生成超时、断连或结果未知，先核原单，不自动重发、换模型或换账号。仅可信网关本次 `503` 且唯一 `X-CDR-Submission: not-submitted` 可按该协议认定此次未提交，不能据此消除前一笔的不确定性。
- 改代码后在相应网关目录运行 `.venv/bin/python -B -m pytest tests -q`；在 `dreamina-oss-executor/` 跑 `uv run --python 3.12 --with-requirements requirements.txt --with pytest --with httpx python -B -m pytest -p no:cacheprovider -q`，Linux 专项在 Linux 验证。最近 V5 记录为国内 73、执行器 Linux 40、海外 86，按实际结果报告。文档变更查路径、链接、敏感内容和 `git diff --check`。
- 交付时在 `HANDOFF.md` 顶部写明时间、版本、已实测与未验项、最新消息 ID 和下一步。旧版 `AI_HANDOVER_V3.md` / `AI_HANDOVER_V4.md` 是历史资料，不能替代本角色交接。
