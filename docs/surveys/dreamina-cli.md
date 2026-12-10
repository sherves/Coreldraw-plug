# W5 · 国内机即梦画布 CLI 只读核查

核查日期为 2026-12-10（CST）。目标为 `aliyun-ecs`，SSH 解析为 `root@8.156.88.87:22`，实际会话为 UID 0，系统为 Debian 13、Linux x86_64。

**国内机 CLI 未定位，版本未知，登录态证据不足。国内机能否直接交付图片 CDN 链接同样证据不足。** 工作站上的国内发行版 `dreamina-canvas 1.5.2` 可执行，其已检查的公开文生图流程没有提供仅返回图片直链的接口。按当前证据，国内网关的即梦生图入口应保持关闭，直至确认合规交付路径。

## 1. 定位结果

| 候选路径或搜索范围 | 文件类型 | 属主 / 权限 | mtime（CST） | 大小（字节） | 结论 |
| --- | --- | --- | --- | ---: | --- |
| 国内机 `/usr/local/bin`、`/opt`、`/root`、`/home`、`/usr/bin` | — | — | — | — | 搜索 `dreamina*` 文件、链接和目录，零候选 |
| 国内机 `/snap/bin`、`/usr/lib/node_modules`、`/usr/local/lib/node_modules`、`/root/.npm-global`、`/root/.local/bin`、`/root/go/bin`、`/root/.cargo/bin` | — | — | — | — | 所列目录不存在。根文件系统搜索亦覆盖其他用户的常见工具目录和自定义前缀 |
| 国内机根文件系统 `/` | — | — | — | — | 按指定名称搜索普通文件，再按不区分大小写的 `*dreamina*` 搜索所有类型，两次均退出 0、无匹配 |
| 国内机 `/tmp`、`/run`、`/run/user/0`、`/dev/shm`、`/boot/efi` | — | — | — | — | 独立挂载补查均退出 0、无匹配。进程名未发现 CLI 或常见容器运行时。在可读进程的代表性挂载命名空间补查亦无匹配 |
| 调查工作站 `/Users/sherves/.local/bin/dreamina-canvas` | Mach-O 64-bit，arm64 | `sherves:staff` / `0755` | 2026-12-08 00:42:33 +0800 | 36,800,706 | 工作站的可执行 CLI，供离线核对命令契约 |

- 国内机的 root SSH PATH 为 `/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`。`command -v dreamina-canvas` 和 `command -v dreamina` 均退出 1。
- 远端执行 `timeout 60 find / -xdev -type f \( -name 'dreamina-canvas*' -o -name 'dreamina*' \) 2>/dev/null`，随后执行 `timeout 60 find / -xdev -iname '*dreamina*' -print 2>/dev/null`。在用户目录和常见部署目录还补查了 `*jimeng*`、`*canvas-cli*` 和 `*canvas_cli*`，均无匹配。用户确认已安装，现有结果仍需要用原安装路径或实际运行环境核对。
- 只读取了即梦官方安装脚本。它支持 Linux x86_64，默认安装到调用者的 `$HOME/.local/bin`，也支持通过安装参数对应的环境变量覆盖目录。国内机本轮未执行安装脚本。 [即梦全能画布 CLI 安装页](https://jimeng.jianying.com/ai-tool/install?from_page=banner) · [官方安装脚本](https://jimeng.jianying.com/canvas-cli/install.sh)

## 2. 版本与命令证据

以下命令均在工作站对同一个二进制执行，进程沙箱禁用网络和文件写入。表中账号与生成字段来自 `schema`，运行时账号数据及实际生成回执待验证。

| 命令（省略 `dreamina-canvas` 和 `schema` 查询的 `--format json`） | 输出摘要 |
| --- | --- |
| `version` | 退出 0。版本 `1.5.2`、提交 `df220ba1`、构建时间 `2026-12-07T06:56:18Z`、`public/cn`，API 与认证源均为 `jimeng.jianying.com` |
| `--help` | 退出 0。含 `auth`、`canvas`、`node`、`operation`、`resource`、`schema`、`version`。全局参数包括 `--format json`、`--non-interactive`、`--profile`（默认 `default`）、`--region`（默认 `cn`） |
| `schema node create image` | `--project-id <UUID> --mode t2i --model <ID> --ratio <比例> --resolution 2K --count 1 --prompt <词> --run`。提交可返 `data.submission.submitId`。支持传入 `--submit-id <UUID>`、积分上限 `--credit-ceiling` 以及内置等待 `--wait` |
| `node create image … --run --dry-run --non-interactive --format json` | 用占位 UUID、`seedream_5.0_lite`、`1:1`、`2K`、单张和测试提示词通过本地校验，退出 0。响应 `sideEffects: []`。账号、画布权限、实时模型规格、额度与生成结果仍待核验 |
| `schema operation wait`、`schema operation status`、`operation wait --help` | 位置参数 `<operation-ref>` 即 submitId，支持显式 `--project-id <UUID>`。等待默认 `--timeout 10m --interval 5s`。JSON 包含 `data.state`、`data.operationRef`、`data.resources[].resourceId/state` 和可选图片尺寸、格式与来源画布信息。声明中没有图片 URL 字段 |
| `schema resource`、`resource --help`、`schema resource get`、`schema node show` | 资源组只有 `get`、`download`、`upload`。详情用 `resource get <resourceId> --project-id <UUID>`，也支持 `--resource-id`，返回资源 ID、状态、类型和图片元数据。资源详情和节点资源对象的公开契约均无图片 URL 字段 |
| `schema resource download`、`resource download --help` | `resource download <resourceId> --project-id <UUID> --output <文件或目录>`。省略 `--output` 时默认 `.`，仍会下载。响应声明为 `resourceId`、`path`、`size`、`sha256`、可选 `contentType`。没有仅打印 URL 的参数 |
| `schema auth account`、`schema auth status` | `auth account --format json` 为服务端查询，声明含 `data.userId`、可选 `displayName`、`isVip`、`vipLevel`、会员期限及 `availableCredits` / `credits.available`。`auth status` 为本地查询，声明含 `loggedIn`、`profile` 和可选 `credentialStorage`、`expiresAt` |
| `schema auth login`、`schema auth wait` | `auth login --no-browser` 可取得授权挑战。后续 `auth wait --device-code <data.challenge.deviceCode> --timeout 5m`。两条命令均可能写入登录状态 |
| `schema canvas create`、`schema canvas current`、`schema canvas ls` | `canvas create <名称> --use` 返回 `data.project.projectId/webUrl`。现有画布由 `canvas ls` 列出，`canvas current` 的绑定在 `data.currentCanvas.canvas`。这些 `webUrl` 指向画布网页 |

声明的退出码含 0 成功、1 其他失败、2 输入或请求失败、10 需确认、11 需登录、13 策略阻断、20 操作未完成。各子命令声明各自适用的子集。

## 3. 国内机登录态与服务身份

- **证据不足。** 国内机当前没有可调用的 CLI 路径，因而未能运行 `auth account --format json`，也没有可用于回退的 `auth status`。账号、会员、额度均未知。
- 元数据检查显示以下候选位置不存在。 `/root/.config`、`/root/.dreamina`、`/root/.dreamina-canvas`、`/root/.config/dreamina`、`/root/.config/dreamina-canvas`、`/root/.local/share/dreamina-canvas`、`/root/.cache/dreamina-canvas`。因此没有凭证文件名、权限或 mtime 可列，实际凭证后端待核验。root 的 `XDG_CONFIG_HOME`、`XDG_DATA_HOME` 均未设置。本次未读取凭证内容。
- **root 当前无法按命令名直接调用。** 取得安装路径后，用绝对路径核对 `file`、属主、模式、mtime、大小和 `version`。找回当初的安装账号后，优先在该账号原有 HOME、profile 和 region 下执行 `auth account --format json`。仅在它失败时用 `auth status` 确认本地状态。root 能执行 Linux 二进制与 root profile 拥有登录态需分别验证。
- **部署身份建议。** 国内机当前无 `gateway-cn` 系统用户。部署时可用 `User=gateway-cn`、`Group=gateway-cn`、`Environment=HOME=/var/lib/gateway-cn`，以 `dreamina_executable=/opt/gateway-cn/bin/dreamina-canvas` 指向由部署方管理的 Linux x86_64 程序。程序与安装目录可由 root 管理，服务账号需要可读、可执行。如果必须按名称查找，可设置单元的 `Environment=PATH=/opt/gateway-cn/bin:/usr/local/bin:/usr/bin:/bin`。程序如位于 `/root` 下，建议部署到服务账号可访问的程序目录。
- **授权与迁移。** 若最终服务身份没有有效登录态，由部署管理员在正式启用前以该服务账号、同一 HOME、`--profile gateway-cn --region cn` 发起 `auth login --no-browser --format json`。即梦账号持有人在浏览器完成确认，管理员立即在同一环境执行 `auth wait --device-code '<data.challenge.deviceCode>' --timeout 5m --format json`，成功后用 `auth account --format json` 核对。建议服务账号独立授权，并将该账号的状态目录设为私有。只有官方确认当前后端支持迁移时才迁移，由管理员执行，凭证目录建议 0700、凭证文件 0600，并在服务账号下复核。文件路径和权限以实际后端为准。

## 4. 图片 CDN 直链与带宽

**国内机结论为证据不足。对已核验的工作站 1.5.2，其公开命令契约无法用上述文生图流程直接交付图片 CDN URL。** 生成状态和资源详情返回可用于关联产物的资源 ID 和元数据，而下载入口会取回媒体字节并写文件。画布 `webUrl` 只适合打开画布。本次没有真实完成态 JSON，也没有在门店验证官方图片链接的可下载性。

定位国内机后，应使用同版本的公开 schema 和现有已成功图片的 `projectId` 加 `submitId` 或 `resourceId` 做只读复核。若返回声明明确的原图 URL，核对它与成功资源的对应关系、字节官方国内 CDN 域名、签名有效期及重定向落点，并在门店客户端验证无需携带网关或即梦登录凭证即可下载。报告或日志只留字段路径和脱敏域名。若该版本仍只提供资源 ID，需由即梦官方确认有明确支持的原图签名 URL 接口，拿到接口并通过门店验收后再开通。 [SPEC.md §2、§4.1](../../SPEC.md)

下载到国内机已经产生入方向图片流量。以临时文件、内存或丢弃输出承接也触及零图片字节的约束。如果网关还把图片发给门店，按 SPEC 的剩余公网出带宽 1.5 Mbps（187,500 B/s）估算，1 MB、2 MB、5 MB、10 MB 单张的理想出网耗时分别约为 5.3、10.7、26.7、53.3 秒（十进制 MB，未计协议开销、争抢或重试）。三张 5 MB 图片共享该带宽时，仅总出网量就约需 80 秒。纯 URL 交付将图片流量留在字节 CDN 与门店之间。 [SPEC.md §1–3](../../SPEC.md)

## 5. gateway-cn 对接建议

| 项目 | 当前实现 | 建议 |
| --- | --- | --- |
| 程序 | `dreamina_executable` 为 `dreamina` | 用已核验的国内 Linux `dreamina-canvas` 绝对路径。下方示例是部署目标路径 |
| 生成 | `text2image --prompt={prompt} --ratio={aspect_ratio} --submit_poll=120`，一次调用后搜索 CDN URL | 使用下方 argv 模板提交，再走 `operation wait <submitId> --project-id <UUID> --timeout 120s --interval 5s --profile gateway-cn --region cn --non-interactive --format json`。配置模板只能替换参数，多阶段编排需要改服务代码 |
| 回执及恢复 | 递归扫 stdout/stderr 中的 `byteimg.com` URL，非零统一失败 | 按 JSON 契约解析 `data.submission.submitId` 和完成态的图片资源 ID。持久关联同一画布、profile 和提交 ID，等待超时或退出 20 时查原提交，避免重复生图与扣费。将退出 10、11、13 与普通失败区分。仅从经门店验收的官方结果字段取图链，沿用 HTTPS 域名校验；现有 `byteimg.com` 规则仅在验证到官方新域名后按实况调整 |
| 账号与积分 | `user_credit()` 写死子命令 `user_credit`，输出扫描积分数字 | 改为同一 profile 的 `auth account --format json`，用实际账号回执选择明确的余额字段，处理字符串及字段缺失。保留初始 60 秒缓存，查询失败时以积分不可用处理 |
| 画布 | 无画布 ID 或 profile 参数 | 由运营或管理员提前选定服务账号可编辑的专用画布。将 UUID 和 profile 固定在网关配置中，提交、等待和资源查询显式传入同一值。每店需隔离时配置门店与画布的映射。画布创建与绑定放在部署操作中 |

代码依据为 [dreamina_service.py](../../gateway-cn/app/dreamina_service.py)、[config.example.json](../../gateway-cn/config.example.json) 和 [main.py](../../gateway-cn/app/main.py)。

以下为**提交阶段的建议值**。`<专用画布 UUID>` 需换成真实值，模型和规格需按最终账号可用性确认。150 秒为子进程初始超时建议，等待阶段 CLI 的 120 秒上限可在其内留出余量，整条请求另设覆盖两阶段的期限。初始并发建议为 1，若运营批准了额度上限，可按真实报价策略补充 `--credit-ceiling`。

```json
{
  "dreamina_executable": "/opt/gateway-cn/bin/dreamina-canvas",
  "dreamina_generate_args": [
    "node", "create", "image",
    "--project-id", "<专用画布 UUID>",
    "--mode", "t2i",
    "--model", "seedream_5.0_lite",
    "--ratio={aspect_ratio}", "--resolution", "2K", "--count", "1",
    "--prompt={prompt}",
    "--profile", "gateway-cn", "--region", "cn",
    "--run", "--non-interactive", "--format", "json"
  ],
  "dreamina_timeout_seconds": 150,
  "dreamina_max_concurrent": 1,
  "credit_cache_seconds": 60
}
```

继续核查需要国内机的原安装绝对路径、原安装账号或具体运行环境。若能提供一个已成功的图片任务，还可直接复核完成态输出，无需新建画布或提交生图。当前调查只交付本报告。
