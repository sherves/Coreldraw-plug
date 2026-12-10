# W11 · Codex 订阅生图桥接层与三账号调度

调研于 2026-12-10。证据来自 OpenAI 和 Google 的文档、开源项目的公开源码与发行记录，以及工作区网关源码。海外机出图、账号权限、额度行为和资源占用均待验收。

## 1. 可行性结论

**有条件可行，生图代理尚未就绪。** 项目已提交 Codex 适配器，桥接服务尚未部署。OpenAI 已在 Codex 提供订阅生图，现有开源代理也实现了本项目需要的 HTTP 端点。首选固定版本 **CLIProxyAPI** 做单账号验证。三账号池设计预留独立授权和轮换能力。个人订阅的额度或 `429` 触发跨账号接力属于本方案的上线限制，默认将这类请求交给 Nano Banana 3。可上线的跨账号范围须由 OpenAI 的适用条款或明确授权支持。 [项目适配器](../../gateway-overseas/app/codex_sub_adapter.py) · [OpenAI 生图发布](https://openai.com/index/introducing-images-2-6/) · [CLIProxyAPI 生图执行器](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/internal/runtime/executor/codex_openai_images.go) · [OpenAI 个人条款](https://openai.com/policies/terms-of-use/)

| 路径 | 已确证 | 需真机或凭证验证 |
| --- | --- | --- |
| Codex CLI 内置生图，使用 ChatGPT 登录 | 官方 CLI 可用 ChatGPT 登录。Codex 源码在 2026 年 7 月把生图扩展设为默认，客户端调用相对路径 `images/generations`。当前公开扩展源码的请求模型常量仍为 `gpt-image-2`，ChatGPT 登录的默认基址是 `https://chatgpt.com/backend-api/codex`。官方技能附带的独立 Python 脚本走 API Key 路径。 [认证文档](https://learn.chatgpt.com/docs/auth) · [默认扩展变更](https://github.com/openai/codex/pull/31596) · [扩展源码](https://github.com/openai/codex/blob/main/codex-rs/ext/image-generation/src/tool.rs) · [客户端端点](https://github.com/openai/codex/blob/main/codex-rs/codex-api/src/endpoint/images.rs) · [基址选择](https://github.com/openai/codex/blob/main/codex-rs/model-provider-info/src/lib.rs) · [官方生图技能](https://github.com/openai/codex/blob/main/codex-rs/skills/src/assets/samples/imagegen/SKILL.md) | 三个账号分别能否在海外机以固定 CLI 版本使用内置工具、是否返回 PNG、可用尺寸、首图耗时及刷新行为。 |
| ChatGPT/Codex 订阅的图像模型 | 官方于 2026-11-04 宣布 Images 2.6 覆盖 ChatGPT、Codex 和 API，列出的公开 API 型号是 `gpt-image-2.6-flare` 和 `gpt-image-2.6-sunburst`。公开仓库的 12 月 3 日用户实测报告称，部分 Pro OAuth 请求接受 2.6 型号名并出图，但仍返回较低质量，Responses 路径还报告 `gpt-image-2-codex`。该报告只证明该次观测。 [官方发布与可用范围](https://openai.com/index/introducing-images-2-6/) · [API 更新记录](https://developers.openai.com/api/docs/changelog) · [用户实测记录](https://github.com/openai/codex/issues/59890) | 对外 `gpt-image-2` 首期是网关接受的接口模型名。验收记录实际返回的尺寸、格式、质量和上游提供的模型元数据，实际型号字段缺失时记为未知。2.6、GIF、SVG、高质量和型号选择均待单独验证。 |
| Codex OAuth 直接调用公开 Images API | 公开的 `https://api.openai.com/v1/images/generations` 使用 API Platform Key，按 API 组织权限和额度计费。Codex OAuth 有独立的 ChatGPT 后端。符合条件的 Pro 和 Business 可领取绑定 API 组织的赠额，Plus 无此项赠额。领取后仍走 API Key 路径。 [Images API 认证与请求](https://developers.openai.com/api/reference/resources/images/methods/generate) · [独立计费](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform) · [API 赠额资格](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions) | 如业主选用公开 API，另验组织的模型权限、用量预算和实际参数。 |
| 把订阅生图转成 HTTP 服务 | CLIProxyAPI 等项目可向本地客户端提供 OpenAI 兼容的 Images 接口，再使用 ChatGPT/Codex 登录态访问其后端。该后端由官方客户端使用，第三方直接接入的稳定性和授权需另行确认。官方「Sign in with ChatGPT」另为参与应用提供订阅共享，使用量计入同一用户的现有额度。 [CLIProxyAPI 路由与转换](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/sdk/api/handlers/openai/openai_images_handlers.go) · [代理对私有接口的说明](https://github.com/10/chatgpt-codex-proxy/blob/main/docs/CODEX_API_DOCS.md) · [官方订阅共享规则](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) | 项目的部署方式和最终使用人群是否符合适用条款，三个账号是否具备独立且可用于该业务的授权，以及实际的模型路由、状态码、重试和额度隔离。 |

**配额。** 官方说明 Plus、Pro 和 Business 正从 12 月起过渡到共享的 ChatGPT/Codex 用量池，以 token 计量，消耗与模型和任务有关。Codex 帮助列有按计划变化的用量和重置选项，并单独说明 ChatGPT 网页/应用的生图额度提示不适用于 Codex。可通过 Settings → Usage、CLI `/status` 或 App Server 的 `account/rateLimits/read` 查看可见用量窗口，通用 `codex` 桶只能做辅助信号。未找到官方面向 CLI 订阅生图公布的固定图片数、图片 RPM 或 Plus/Pro 专用图片窗口，亦无这三个账号的套餐快照。验收应核对每账号套餐、额度是否计入指定窗口、重置时间和有无适用于图片的结构化错误，容量规划以实际观测为准。 [共享用量公告](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits) · [按计划限制与独立生图提示](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) · [App Server 用量接口](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)

**账号使用边界。** OpenAI 个人条款禁止共享账号凭证、把账户交他人使用和规避限流或限制。三份订阅各自有效并不说明可以作为同一业务的共享额度。部署前由业主确认最终调用者、账号归属、适用条款、授权范围和地区支持。服务限制或授权范围不明确时走 Nano Banana 3，或由业主选择具有独立预算的公开 OpenAI API。 [个人服务条款](https://openai.com/policies/terms-of-use/) · [Codex 使用条款说明](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) · [支持的国家与地区](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories)

## 2. 现有方案对比

Stars 为 2026-12-10 查询 GitHub 的快照。维护状态按公开发行或提交判断。生图支持以固定版本的源码或项目文档为证据，验收仍需项目自己的账号和海外机。

| 候选 | Stars、维护状态 | Codex OAuth 与图片端点 | 本项目判断 |
| --- | --- | --- | --- |
| CLIProxyAPI | 约 60.4k，活跃。`v8.1.20` 发布于 12-10。 [仓库](https://github.com/router-for-me/CLIProxyAPI) · [发行](https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.20) | 有 Codex OAuth、设备登录、轮询和冷却。实现 `/v1/images/generations`、`/v1/images/edits`，含 GPT Image 原生路由及某些模型的旧 Responses 路由。 [登录入口](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/cmd/server/main.go) · [调度配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/config.example.yaml) · [图片路由](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/internal/runtime/executor/codex_openai_images.go) | **首选验证。** 固定 Go 二进制，能保留当前网关 HTTP 形状。直用取决于真实出图，以及能否限制账号作用域、重试种类和并发。多轮重试和等待冷却的默认值需调整。 |
| `10/chatgpt-codex-proxy` | 19，未归档，主分支最近提交 11-17，查询时无正式 Release。 [仓库](https://github.com/10/chatgpt-codex-proxy) · [主分支快照](https://github.com/10/chatgpt-codex-proxy/commit/dcfd1631fa941bb0ec0809c1846b994dfe7a9e36) | 有设备登录、多账号轮询/粘滞/低用量优先和 cooldown。支持 Images generations/edits，默认 `gpt-image-2`，原生路由遇特定状态会尝试旧 Responses 工具。 [固定版本 README](https://github.com/10/chatgpt-codex-proxy/blob/dcfd1631fa941bb0ec0809c1846b994dfe7a9e36/README.md) · [图片后端文档](https://github.com/10/chatgpt-codex-proxy/blob/main/docs/CODEX_API_DOCS.md) | 可作备选 PoC。需要评估旧路由回退是否可禁用、管理接口是否可隔离，以及错误分类与超时。交付需在其他机器构建并固定提交。 |
| Sub2API | 约 47.2k，活跃。`v0.2.28` 发布于 12-07。 [仓库](https://github.com/Wei-Shaw/sub2api) · [发行](https://github.com/Wei-Shaw/sub2api/releases/tag/v0.2.28) | 有 OAuth 池和同步 images generations/edits 路由，项目有人报告 OAuth 生图错误透传和质量/尺寸问题。 [固定版本路由](https://github.com/Wei-Shaw/sub2api/blob/v0.2.28/backend/internal/server/routes/gateway.go) · [OAuth 参数问题](https://github.com/Wei-Shaw/sub2api/issues/3302) · [错误透传问题](https://github.com/Wei-Shaw/sub2api/issues/5400) | 官方部署依赖 PostgreSQL 和 Redis，同机可用约 365 MiB 的预算下优先使用单进程候选。 [官方部署依赖](https://github.com/Wei-Shaw/sub2api#deployment) |
| QuantumNous New API | 约 53.3k，活跃。`v1.0.0-rc.52` 发布于 11-27，主分支 12-10 有提交。 [仓库](https://github.com/QuantumNous/new-api) · [发行](https://github.com/QuantumNous/new-api/releases/tag/v1.0.0-rc.52) · [主分支快照](https://github.com/QuantumNous/new-api/commit/bdad0460966bd8f20c3931d6d2b04f7f602b450a) | 可作为通用 API 网关。该版 Codex OAuth 渠道的 `ConvertImageRequest` 明确返回不支持，渠道仅接 Responses、Compact 与 Alpha Search。 [固定版本渠道源码](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.52/relay/channel/codex/adaptor.go#L31-L38) | 本案还需额外生图后端。 |
| `worklin/chatgpt2api-2-` | 1，未归档，末次提交 05-14，查询时无正式 Release。 [仓库](https://github.com/worklin/chatgpt2api-2-) · [主分支快照](https://github.com/worklin/chatgpt2api-2-/commit/f6f5f3c731a8d983297ae5c727901b07e80007fc) | 有两条兼容 Images 路由。默认 `gpt-image-2` 走 ChatGPT 网页会话，另有 `codex-gpt-image-2` 走旧 Codex Responses 生图。 [图片接口说明](https://github.com/worklin/chatgpt2api-2-#post-v1imagesgenerations) | 默认上游与本案不同，独立 Codex 路径也需重新查验。 |
| `nuko-nova-dynamics/codex-image` | 1，未归档，最近提交 11-06。最新正式版 `v0.2.0` 发布于 08-21。 [仓库](https://github.com/nuko-nova-dynamics/codex-image) · [发行](https://github.com/nuko-nova-dynamics/codex-image/releases/tag/v0.2.0) · [主分支快照](https://github.com/nuko-nova-dynamics/codex-image/commit/eef16dc16e82657acaaccf0e244a07e7931d3ebc) | OAuth 生图 CLI/技能，主分支说明已切到原生 Images 请求。无本项目所需的 HTTP 服务和账号调度。 [使用与迁移说明](https://github.com/nuko-nova-dynamics/codex-image#readme) | 可供核对请求形状。 |

OpenAI 采用客户端 Images 扩展，社区同时报告过旧 hosted `image_generation` 在特定模型和参数组合下失效。验收固定 `gpt-image-2` 测原生 Images 路由，检验代理是否在失败时隐式走 Responses。 [扩展切换](https://github.com/openai/codex/pull/31596) · [CLIProxyAPI 兼容性问题记录](https://github.com/router-for-me/CLIProxyAPI/issues/7309)

## 3. 三账号池与回退设计

### 3.1 网关契约与路由位置

- **已确证。** 同机链路是 `gateway-overseas`（`127.0.0.1:8000`）→ bridge（`127.0.0.1:8787`）→ 已授权的 OpenAI 后端。适配器发 `POST /v1/images/generations`，含 `model`、`prompt`、`size`、`quality`、`n` 和 `output_format`。默认模型 `gpt-image-2`、`medium`、`n=1`、`png`，尺寸为 `auto`、`1024x1024`、`1536x1024` 或 `1024x1536`。当前 Bearer 字段可空，部署时必须启用并由桥接端校验。返回标准 JSON `data[0].b64_json`。现有网关也接受特定图片二进制，标准 JSON 为首期兼容目标。 [适配器](../../gateway-overseas/app/codex_sub_adapter.py) · [默认配置](../../gateway-overseas/app/config.py) · [响应解析器](../../gateway-overseas/app/upstream_images.py) · [公开 Images 响应形状](https://developers.openai.com/api/reference/resources/images/methods/generate)
- **已确证。** 网关每进程有一个 Codex 执行槽，默认请求结束后间隔 5 秒，排队超时默认 90 秒，桥接调用的配置上限是 40 秒，含读取响应及缓存写入。网关按入参 `channel` 选一个适配器。桥接 `429/503` 目前映射成网关 `503`，其余上游非成功状态多数映射成通用 `502`，桥接连接超时等由适配器映射为 `504`。因此现有网关既没有自动跨通道回退，也无法凭通用 `502` 区分策略拒绝与网络错误。 [适配器限流](../../gateway-overseas/app/codex_sub_adapter.py) · [网关入口](../../gateway-overseas/app/main.py) · [错误映射](../../gateway-overseas/app/upstream_images.py)
- **拟实现。** 桥接负责账号选择、状态维护和脱敏错误。网关负责跨供应商回退，复用现有 Gemini 适配器、配置、缓存与 `channel` 字段，回退成功返回实际通道 `nanobanana`。给 Codex 增加专用错误映射，仅透传允许列表内的机器码与重试信息。网关用此结果决定回退，避免将现有通用 `502` 当成自动回退信号。桥接输出 `200` 单图 JSON，或以 JSON `error.code` 表达失败。入参校验用 `400/422`，本地繁忙用 `429`，池不可用用 `503`，结果未知按超时或上游协议错误用 `504/502`。对有效的等待提示可附 `Retry-After`，不转发上游原始错误。 [网关入口](../../gateway-overseas/app/main.py) · [Gemini 适配器](../../gateway-overseas/app/nanobanana_adapter.py)
- **调用方与账号绑定。** 当前网关校验店铺 Bearer，发往桥接时只用统一的桥接 Bearer。单账号验证限定一个已授权调用方。若未来接入多家店或多个持有人，需按网关已认证的调用方身份查出批准的账号范围，经受信任的本地连接传给桥接。由服务端配置决定槽位，客户端参数和未经网关校验的标头无法改变范围。 [网关鉴权](../../gateway-overseas/app/main.py) · [桥接调用](../../gateway-overseas/app/codex_sub_adapter.py)

### 3.2 账号存储、导入与更新

1. **存储位置。** 账号槽使用 `A/B/C`，各对应一份由受选客户端创建或导入的登录状态，存放于海外机专用服务用户的状态目录，例如 `/var/lib/cdr-codex-bridge/accounts/`，根目录及每账号目录 `0700`，凭证文件 `0600`、`umask 077`。原生 CLI 方案为每槽单独设置 `CODEX_HOME`，CLIProxyAPI 使用自己的 `auth-dir`，登记槽和客户端条目的映射，并按上游账号身份去重。用量冷却状态单独保存，仅存槽位、分类、时间和计数。网关与桥接共享的本地 Bearer 另行生成，按进程最小权限分发。Gemini key 继续留在既有 Gemini 服务侧。 [Codex 凭证存储及无头登录](https://learn.chatgpt.com/docs/auth) · [CLIProxyAPI 配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/config.example.yaml)
2. **首选在海外机登录。** 协调者通过 SSH 以专用服务身份，为获准的账号逐一启动所选客户端的设备授权，由账号持有人在自己的浏览器完成。Codex CLI 支持 `codex login --device-auth`，CLIProxyAPI 有对应的设备登录入口。CC Switch 已配置三个账号是项目背景。实际可导入格式和授权范围需由协调者与所选客户端确认，首期优先采用服务端独立登录。 [Codex 设备授权](https://learn.chatgpt.com/docs/auth#login-on-headless-devices) · [CLIProxyAPI 设备登录源码](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/cmd/server/main.go) · [CC Switch 项目](https://github.com/farion1231/cc-switch)
3. **备选由协调者直接 SCP 或 SSH 管道传输。** 仅用于受授权、且目标客户端明确支持的文件格式。协调者核验 SSH 主机指纹，在远端预建 `0700` 暂存目录并以 `umask 077` 接收，验属主及 `0600` 后，在目标文件系统内原子替换。单独导入一个槽，验证成功后再导入下一个。凭证内容保留在两台授权机器的受保护文件和 SSH 加密连接内，排除 AI 提示词、聊天、工单、截图、剪贴板记录、命令行参数、日志、备份和 Git。 [OpenAI 官方 SSH/SCP 迁移说明](https://learn.chatgpt.com/docs/auth#fallback-authenticate-locally-and-copy-your-auth-cache) · [OpenSSH SCP 手册](https://man.openbsd.org/scp) · [主机指纹验证](https://man.openbsd.org/ssh_config#StrictHostKeyChecking)
4. **刷新与撤销。** 由所选客户端管理 OAuth 刷新。同槽刷新使用单一写入者，导入和刷新互斥，写入保持文件权限并原子替换。禁用账号时停止分配新任务，排空在途请求，再由持有人撤销或重新授权。同一份可刷新的登录状态避免被工作站和海外机并行刷新。管理接口默认关闭，运维通过 SSH。记录中只出现 `A/B/C` 与脱敏原因，避免记录完整上游响应、提示词、图片及账号标识。 [Codex 认证文档](https://learn.chatgpt.com/docs/auth) · [CLIProxyAPI 认证及管理配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/config.example.yaml)

### 3.3 轮转与限流状态

以下为设计值。`429` 可能来自本地排队、上游限流或额度耗尽。初期以实际图片调用的明确错误为准，通用用量视图只对已验证对应的图片额度桶启用预判。公开 API 的 `Retry-After` 和退避文档可作语义参考，订阅路由的字段和适用范围仍需实测。 [公开 API 限流与退避](https://developers.openai.com/api/docs/guides/rate-limits) · [Codex 用量桶](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)

1. **选槽。** `ready`、`in_flight`、`cooldown`、`quota_exhausted`、`reauth_required`、`disabled`。先按请求归属和批准的账号范围过滤，再从轮询游标挑选就绪槽。持锁选择和占用，完成或取消后释放。多个网关实例使用同一桥接进程，由桥接全局执行槽兜住并发。首期每账号最多 **1** 个在途，桥接全局最多 **1** 个在途，忙时立即返回 `bridge_busy`。单账号最短间隔初始 **5 秒**，按实际限制调整。工作站和官方客户端的并发无法由本地信号量约束。
2. **冷却与恢复。** 账号冷却结束时间按有效 `Retry-After`（秒数或 HTTP 日期）、已验证的结构化 reset 时间计算。临时 `429` 无提示时，建议 60 秒起带抖动退避，连续失败逐步延长至 15 分钟，明确的更长等待按上游值执行。明确额度耗尽但无可用 reset 时，先隔离，由持有人查看用量或自然重置后恢复。已核实的冷却状态原子持久化，重启后恢复。到期只允许一次正常请求检查恢复，成功后清连续失败计数。
3. **轮转条件。** 默认可在首发前跳过已禁用、待重新授权或处于冷却的槽，但请求只能选择其自身授权范围内的账号。普通个人订阅的额度耗尽、限流以及作用域未知的 `429`，结束当前 Codex 尝试并回退。若 OpenAI 明确允许该业务在独立账号间接力，且错误明确属于单一账号、已拒绝任务、并非全局或业务级使用上限，则标记当前槽并在同一请求内尝试下一个就绪槽 `A → B → C`。每槽最多一次新生成尝试、每请求最多三个槽、不得等待冷却，且仅在剩余时间足够时发起下一个尝试。相同账号、共享额度桶、作用域不明的限制以及合规拒绝触发对整个相关范围的阻断。 [个人条款](https://openai.com/policies/terms-of-use/) · [官方订阅共享额度](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)
4. **共享截止时间。** 桥接预算取 `min(36 秒, 网关当前调用超时 − 4 秒)`，从接收请求起计，涵盖连接、认证处理、有限重试和输出校验。剩余时间至少覆盖实测出图 P95 和回包余量时才换槽，初期未测 P95 用 30 秒作为可重试的剩余预算门槛。客户端取消时向上传播。如请求已发出但结果未知，对该槽保留短隔离期，避免立即启动第二张图。闭环记录槽位、首包及完成耗时、脱敏分类、冷却命中和回退结果。

### 3.4 回退条件

| 情况 | 桥接动作 | 网关动作 |
| --- | --- | --- |
| 网关排队超时、桥接未启动、桥接繁忙、无可用槽或已明确限流/额度耗尽 | 本地繁忙和无槽分别返回 `bridge_busy`、`codex_pool_unavailable`。限流未知范围时停止提交。 | 已启用回退且请求适用 Gemini 时，仅向 Nano Banana 3 提交一次。 |
| 明确 `401`，或明确账号无模型权限且上游已拒绝执行 | 同槽允许一次客户端刷新并在预算内重试。刷新失效进入 `reauth_required`。已核实的账号模型不支持标记该账号不可用。未分类 `403` 先阻断，交由运维确认。 | 认证失效且无获准槽可用、或确认模型不可用时回退。网关与桥接之间的 Bearer 不匹配单独告警为部署配置故障。 |
| 确认请求未送达的 DNS、连接故障，或明确的服务不可用 | 记录 `codex_unavailable`，短期开路。 | 回退一次。 |
| 读超时、断流、格式错误、客户端取消，或 `5xx` 无法判断上游是否接单 | 区分 `codex_outcome_unknown` 和客户端取消，停止本次 Codex 生成并清理临时文件。 | 客户端仍在线且产品明确允许双供应商可能各计一次用量时才自动回退，否则显示可重试错误。 |
| 参数非法、明确的内容/权限政策拒绝 | 返回稳定校验或拒绝码。 | 原样表达错误原因，停止跨通道提交。 |

**Gemini 验收项。** 业主已验证海外机上的 Gemini API Key 有效。仓库默认 `GEMINI_IMAGE_MODEL` 对应 `gemini-3.1-flash-image-preview`，Google 当前将 **`gemini-nano-banana-3`** 列为 Nano Banana 3。部署协调者需核对实际生效的模型名，通过现有 Gemini 通道验证一次真实 PNG 和一次回退路径。回退成功返回实际通道，整体超时或费用预算随策略单独核对，现有 Gemini 通道默认超时 240 秒。 [网关模型与超时配置](../../gateway-overseas/app/config.py) · [Google 模型文档](https://aistudio.google.com/docs/models/gemini-nano-banana-3) · [Google 生图产品列表](https://ai.google.dev/gemini-api/docs/image-generation)

## 4. 部署与资源

- **形态。** 同一台 Debian 12，单独的 systemd 服务 `cdr-codex-bridge.service`，专用低权限服务用户，绑定 `127.0.0.1:8787`，单进程。网关和桥接独立重启。显式关闭对外管理、插件和请求体日志，保留供应商所需的 DNS/HTTPS 出站。Google/PyPI 连通属于已知背景，OpenAI ChatGPT 与认证主机的 DNS、TLS、HTTPS 连通及地区支持待验。CLIProxyAPI 示例配置默认可绑定所有接口，端口和监听地址必须显式覆盖。使用固定 Release 和官方可核验的校验信息。 [CLIProxyAPI 示例配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/config.example.yaml) · [发行](https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.20) · [支持地区](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories)
- **并发、限额与收敛。** 可直用的条件是单个实际调用来源、代理路由范围可控，且故障注入通过。CLIProxyAPI `request-retry=0` 按该版文档只关额外轮次，**同轮仍可能试其他账号**。验证期用单账号，并把每轮凭证上限设为 1、冷却等待设为 0。多入口或三账号上线前若无法用配置证明逐错误重试规则和全局并发，采用单进程桥接掌控调度，或按验收结果定向补齐代理。Bearer 在桥接入口校验，上游账号由桥接独占。 [CLIProxyAPI 重试配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/config.example.yaml) · [现有网关的单进程排队](../../gateway-overseas/app/codex_sub_adapter.py)
- **预算估算，尚未测量。** CPU 主要用于 TLS、JSON 与 Base64，推理在远端。估算 Go 单进程空闲约 **25–60 MiB RSS**、单图峰值 **45–110 MiB**。轻量 Python/FastAPI 自研桥接空闲约 **40–70 MiB**、单图峰值 **60–110 MiB**。以输入 64 KiB、单输出 8 MiB 原始 PNG、至多约 12 MiB JSON、全局并发 1 为初始预算，避免多份大字符串同时驻留，必要时临时文件流式校验并清理。2C2G、当前约 365 MiB 可用量下有试运行空间。每请求启动 CLI/App Server 的方案要把代理、CLI 子进程和 Agent 回合一起计入，内存和时延通过单独的真机验收后再考虑。 [现有网关请求限制](../../gateway-overseas/app/main.py) · [Codex 非交互工作模式](https://learn.chatgpt.com/docs/non-interactive-mode)
- **部署门槛与监控。** 启动前复测 `MemAvailable`，低于 **250 MiB** 则保持 Gemini 通道。为桥接先设 `MemoryHigh=96M`、`MemoryMax=128M`、`MemoryAccounting=yes` 作为试运行值，用 cgroup `memory.peak`、`memory.events` 和网关同时出图时的主机 `MemAvailable` 校准。验收无 OOM、无持续内存压力或明显的 Gemini 延迟回归。普通成功路径应在桥接预算内稳定完成。设置 `Restart=on-failure` 和启动限速。健康检查仅返回进程与池可用性摘要，不消耗生图额度。 [Debian 12 systemd 资源控制](https://manpages.debian.org/bookworm/systemd/systemd.resource-control.5.en.html)

## 5. 最小实现计划与工作量

| 步骤 | 验收与交付范围 | 估算 |
| --- | --- | --- |
| 0. 先验证 Gemini 与授权 | 协调者确认账号使用范围、海外机实际 Gemini 模型、OpenAI 出站和可用内存。无订阅接入授权时，先验通 `channel=nanobanana`。 | 约 0.5 人日，另计外部授权等待 |
| 1. 固定 CLIProxyAPI 做单账号 PoC | 单账号一次中性提示词，先单测 bridge HTTP 再走现有网关生成与下载。验证大小/格式、模型路由、冷却配置、时延和内存。通过后，再逐槽单账号验收。用模拟上游注入 429、401、403、503、超时和坏响应检查跳槽范围、重试次数以及取消传播。 | 约 1–1.5 人日，约 30–70 行部署配置，业务代码最少可为零 |
| 2. 接入网关自动回退 | 加 Codex 专属错误分类、单次 Gemini 回退、最终通道标识及对应测试。覆盖无可用账号、桥接断开、读超时结果未知、拒绝和 Gemini 自身失败。回退路径确认无同供应商重复重试。 | 约 1–2 人日，应用和测试合计约 120–220 行 |
| 3. 代理直用受阻时，自研最小桥接 | 独立 FastAPI/httpx 单 worker。入口校验与权限约 60–100 行，三槽池、互斥和冷却状态约 140–210 行，上游客户端与错误映射约 100–170 行。输出限制、截止时间、日志和健康约 60–100 行，systemd/配置约 40–60 行，故障注入测试约 100–160 行。OAuth 交由受选客户端或受支持的授权集成维护。 | 约 **500–800 行**，**3–5 人日**，另计网关步骤 2。主要风险为私有协议漂移、OAuth 生命周期及 40 秒时限 |

**自研的取舍。** 优先验证已有代理是否能通过上述限制。若获准的订阅路径只允许官方客户端，可用 `codex exec --json` 或 Codex App Server 的结构化事件封装，按槽独立工作目录和凭证目录，使用受限权限，校验本轮生成的 PNG 后回包。Agent 可能不调用工具，且回合会增加延迟和内存。以真机 P95 与结果稳定性决定是否采用。若桥接从任何获准上游的正常出图经常超过 40 秒，应保留 Gemini 或另立任务调整同步契约。公开 API 路径可用同一 HTTP 契约，用 API Platform Key 和项目预算提供可控的图像能力。 [Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode) · [App Server 集成](https://learn.chatgpt.com/docs/app-server) · [公开 Images API](https://developers.openai.com/api/reference/resources/images/methods/generate)

**发布顺序。** 模拟上游验证算法 → 获准账号逐槽真机验证 → 有授权的池做合成限流演练 → 网关小流量出图 → 强制桥接不可用并验证 Nano Banana 3 → 复测主机内存与 Gemini。真实限流只记录自然发生的结果。回滚时禁用 Codex 路由并保留 Gemini 通道，停止桥接后仍可独立验证 Gemini。

## 6. 需业主提供的凭证清单

| 所需材料 | 提供方式 |
| --- | --- |
| 三个账号分别的 Codex/ChatGPT OAuth 授权，各由其持有人完成 | 协调者在海外机逐槽发起登录。备选为持有人向协调者提供所选客户端支持的受保护登录状态，协调者直接通过加密 SSH 传入。交付记录只含槽位和成功/失败摘要。 |
| 海外机部署用 SSH 授权 | 协调者持有可安装服务、设置文件权限及查看脱敏运行指标的权限，依既有运维方式使用。 |
| 网关到桥接的独立 Bearer | 协调者在海外机生成，分别注入网关的 `CODEX_PROXY_BEARER` 和桥接的认证配置。 |
| 现有 Gemini API Key | 由海外机既有受保护文件提供，部署时复用。业主确认实际模型和可用预算。 |
| 可选的 OpenAI API Platform 项目 Key | 仅选公开 API 方案时需要，由限定用途的项目保管，并确认 Images 模型权限、预算和可用赠额。 [公开 API 认证](https://developers.openai.com/api/reference/resources/images/methods/generate) · [赠额规则](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions) |

同时请业主提供三槽的不含秘密的套餐级别、账号归属/允许使用人群，以及允许跨账号接力或使用订阅桥接的授权范围说明。

## 7. 风险与未决问题

| 风险或未决问题 | 验收证据与上线决策 |
| --- | --- |
| 私有接口、账号共享与跨账号配额接力 | 保存对本业务适用的授权范围。范围未明时以 Gemini 为线上默认。代理维护活跃和实测 200 只说明技术路径。 [个人条款](https://openai.com/policies/terms-of-use/) · [官方合作接入](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) |
| 型号、质量和配额实际归属 | 对齐官方公告与各账号在固定客户端版本下的观测。记录请求参数、可脱敏返回元数据与可见额度变化，等自然限流后补充错误码、等待值和 reset。 [官方模型发布](https://openai.com/index/introducing-images-2-6/) · [OAuth 复现案例](https://github.com/openai/codex/issues/59890) · [官方用量文档](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) |
| 代理自动重试掩盖拒绝、重复生成或错误归因 | 用模拟上游核对每个逻辑请求真实提交次数、槽位和结果状态。验证进程重启、冷却恢复、超时取消和回退错误分类。 [代理默认重试配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/config.example.yaml) |
| 同机峰值和总请求时长 | 记录桥接、Gemini 与缓存同时工作的峰值、OOM 事件和端到端 P95。确认网关的排队、Codex 调用及 Gemini 回退预算适配调用端截止时间。 [网关设置](../../gateway-overseas/app/config.py) · [Debian 12 资源计量](https://manpages.debian.org/bookworm/systemd/systemd.resource-control.5.en.html) |
| 凭证更新、客户端格式和日志面 | 用不含值的方式验证文件权限、服务独立登录、刷新后的原子更新和撤销恢复。确认协调者工作站的 CC Switch 格式是否被所选客户端正式支持。 [官方凭证存储说明](https://learn.chatgpt.com/docs/auth) · [CC Switch 项目](https://github.com/farion1231/cc-switch) |

