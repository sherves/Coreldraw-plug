# 出图猫即梦 OSS 配置与实测（2026-12-12）

使用现有阿里云 OSS 服务，新建按量计费的成都私有桶。未购买资源包或计算实例。

- 执行器：`OSS_BUCKET=chutumao-jimeng-cd-7f3a92`、`OSS_REGION=cn-chengdu`，上传与清理走 `oss-cn-chengdu-internal.aliyuncs.com`。
- 国内网关 `dreamina_oss_executor.download_host` 和客户端编译变量 `CDR_JIMENG_OSS_HOST` 均应为 `chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com`。仅在执行器就绪后切换路由。
- 标准本地冗余，私有，阻止公共访问，版本控制关闭，OSS 完全托管 AES256。`expire-jobs-1d` 已启用：仅对 `jobs/` 下文件和未完成分片执行 1 天过期。OSS 异步处理，不保证整 24 小时删除。
- RAM 自定义策略 `ChutumaoJimengOssJobs` v1：`jobs/*` 的 `PutObject`、`GetObject`、`DeleteObject`，以及仅当 `oss:Prefix` 等于 `jobs/` 时允许该桶 `ListObjects`。未绑定身份，未创建长期密钥。

控制台上传 `jobs/chutumao-check-7f3a92.png`（2×2 合成 PNG，75 字节）；同一对象匿名 GET 403，控制台生成的 300 秒签名 GET 200，响应标明 AES256，内容逐字节一致，SHA-256 `eee8f71c85a0bc539bcc183e7d1f16208632726a612c0039e7aaf89321b583ee`。保留该样本供后续核验过期删除。用已授权的列表核验，不能用匿名 403 判断对象是否存在。

## 2026-12-13 复测与发布 `e12eeff`

业主首选复用现有成都服务器，不增加计算资源，门店从 OSS 直拉。当时的限制要求国内网关机零图片字节，后续已按业主要求调整（见末节）。`dreamina-canvas 1.5.2` 只能下载到运行 CLI 的机器，不能指定 OSS 作为交付目的地。此阶段网络测试只交换元数据。

### 内网

- ECS 控制台与 IMDSv2 实测机型 `ecs.e-c1m1.large`、地域 `cn-chengdu`，历史文档的「轻量」是误称。ECS 角色列表接口返回 404；RAM 控制台 `ChutumaoJimengOssJobs` 无授权主体。原 75 字节样本在本次刷新列表时尚未满一天，仍可见。
- 实例的 OSS 内网域名解析至 `100.115.155.11`–`100.115.155.18`。初始连接超时，`ts-input` 对非 Tailscale 流量的 CGNAT 丢包计数增加。对单个本机发起连接临时允许已建立连接的回包后，TLS 证书检查通过，匿名 `HEAD /` 获 `403 AliyunOSS` 和请求 ID。IMDSv2 也有同一冲突，仅临时核查机型、地域和角色绑定情况，规则已撤销。未打开元数据服务的持久例外。
- 已安装并启用 [cdr-oss-internal.service](../../gateway-cn/deploy/cdr-oss-internal.service)，只允许 `eth0` 上上述 8 个源地址从 TCP 443 回复本机临时端口的已建立连接。未改动 `ts-input`、Tailscale 服务或路由。`systemd-analyze verify` 通过，实测停止后 INPUT 恢复原状，再次启动后 8/8 地址和内网桶域名的认证前 HEAD 均返回 403。此结果仅证明网络可达，不代表已授予读写权限。若 OSS 地址池、临时端口范围或规则顺序发生变化，重新核实后再调整。主机未重启验证。
- 回滚：`systemctl disable --now cdr-oss-internal.service`，核对 `iptables -S INPUT` 无 `cdr-oss-chengdu-https` 标记、存量服务正常。不要清空防火墙或关闭全局 CGNAT 保护。

### 生图与计费

- 现有 CLI 的 `auth account` 成功、有可用积分，`canvas current` 可读可编辑。Seedream 5.0 Flash、16:9、2K 的 1/2/4 张 `--dry-run` 均通过，`sideEffects=[]`。仅校验参数；测试积分上限 1 不是实际报价。未发起生成。
- 执行器新增每批提交前的 OSS 内网读写与删除预检；本机 22 项通过。模拟 HTTP 验证真实 SDK 列举、写、HEAD、批量删除的请求与回执；使用合成 STS 的 4 条 600 秒 V4 链接通过网关解析。尚未用真实 RAM 身份执行。执行器支持 `OSS_ECS_ROLE_NAME` 及 IMDSv2 自动续期，部署环境须能连通元数据服务。
- 国内网关 67 项本机及目标机均通过，安装新版时可用 1228 MiB，检查无在途连接后原子交换 `release`，仅重启 `gateway-cn`，回滚目录 `/opt/gateway-cn/release-before-e12eeff`。公网鉴权 bootstrap 200/421 B、capabilities 200 且 `jimeng.enabled=false`；回环积分 200。Caddy 维护规则保留。`503` 加唯一的 `X-CDR-Submission: not-submitted` 表示此次未发单，其他异常不得自动重新购买。

## 2026-12-13 12:03 CST · 即梦四候选真实生成

在原账号创建 `出图猫 · 生图联调` 专用画布，未切换用户当前画布。保留分组报价草稿供复核，均为 16:9、2K、无参考图，`node quote` 报价为该批最高积分：

| 模型 | 1 张 | 2 张 | 4 张 |
|---|---:|---:|---:|
| Seedream 5.0 Flash | 0 | 0 | 0 |
| Seedream 5.5 | 6 | 未询价 | 24 |
| Seedream 5.0 Pro | 8 | 未询价 | 32 |

仅对 Flash 四张执行过一次 `--credit-ceiling 0 --run`。提交前复查报价和 dry-run；服务端回执 `accepted`、`quote.maxCredits=0`，`operation wait` 与 `operation status` 均为 `succeeded`。四个资源 ID 不同，逐项 `resource get` 均为 2560×1440、`success`、`creditsAmount=0`，提交前后可用积分相同。报价随账号和时段变化，不保证永久免费。注意 `operation` 返回 `png`，`resource get` 返回 `jpeg`，正式交付以下载回执、文件签名和容器验证为准。

原提交 ID 和画布 ID 保存在国内机 root 私有文件 `/etc/cdr/jimeng-flash-zero-check.json`，未保存图片或登录态到该文件。原图仅在即梦侧。执行器已支持显式零积分上限、逐资源状态核验和 `recover.py` 原单续交付；本地 29 项测试通过。待验收时优先复用上述原任务，无需为验证 OSS 重新下单。

## 2026-12-13 12:30 CST · RAM 实例角色和 5090 联调

业主明确批准创建并绑定 `ChutumaoJimengJobsEcs` 到现有成都 ECS，信任主体 `ecs.aliyuncs.com`，只绑定 `ChutumaoJimengOssJobs`。未创建长期 AccessKey。只用服务器上的无登录专用用户 `cdr-oss-check` 和 `/opt/cdr-oss-check/venv`；`/opt/cdr-oss-check/release-aa4d92e` 使用原执行器 SDK 封装进行元数据和非图片读写验收，未启动生图服务。见 [Windows V4.2 联调证据](jimeng-oss-windows-v4.2.md)。

主机在绑定前已限制实例元数据访问：

- `/etc/cdr/cdr-oss-imds.nft` 及 `/etc/systemd/system/cdr-oss-imds.service` 在网络启动前原子装入独立 nft 表，仅允许专用 UID 访问 `100.100.100.200:80`，拒绝其他本机用户及转发。系统管理员仍可切换用户。角色依赖 IMDSv2，凭证只在服务进程内。`gateway-cn` 及 `nobody` 实测被阻止。
- `/etc/systemd/system/cdr-oss-imds-replies.service` 依赖上述早期规则，在 `tailscaled` 后仅接收已建立的元数据回包。`cdr-oss-internal.service` 同样在 `tailscaled` 后接收 OSS 回包。两者跟随 `tailscaled` 服务重启重建规则。部署源位于 `gateway-cn/deploy/`。`systemd-analyze verify`、回包单元单独重启及重启后真实 STS、写入、负权限测试通过；未重启主机或 Tailscale。公网订阅 200/421 B。
- 回滚顺序：先停用依赖角色的任务，控制台从实例收回该专用角色并确认；再 `systemctl disable --now cdr-oss-imds-replies.service cdr-oss-imds.service`。早期服务停止刻意保留拒绝规则，确认角色已解绑后才可 `nft delete table inet cdr_oss_imds`。如需撤回 OSS 内网回包，使用上文独立回滚步骤。不得清空全机规则或在角色仍在用时移除用户隔离。

## 2026-12-13 · 真实四张原图从即梦交付到 5090 和 Mac

业主确认保护的是 ECS 公网出网带宽。`SPEC.md` §2 允许同机临时下载并仅经同地域内网上传，禁止 ECS 公网分发图片。此轮使用受保护记录中的原提交 ID，未新建生图节点。

- 一次性运维任务在 `/run` 的两个私有目录分别执行 CLI 和 OSS 操作。启动器在子进程中清空附加组并降权，`gateway-cn` 身份只执行原任务 `operation wait` 及四次 `resource download`，逐张校验后解除文件名绑定，通过私有 Unix 套接字传只读文件描述符。`cdr-oss-check` 身份经临时适配器调用 `aa4d92e` 的 `storage_preflight` 和 `deliver`，重新核验后逐张上传、删除。OSS 进程只允许连接 IMDS 和已核实的内网地址，实际连接 `100.100.100.200:80`、`100.115.155.17:443`。两进程正常退出，临时目录已清空，存量服务 PID 稳定。
- 交付批次 `d843526e-cbe2-4451-a339-12ced99732ea`。四张实际均为 RGB PNG、2560×1440，合计 14,221,417 字节。下载回执、文件头、容器和本地解码一致；`resource get` 的 `jpeg` 字段不准确。OSS 内网 HEAD 确认 AES256。签名经网关校验函数验证，由运维管道只传元数据，未走公网生成接口。
- Windows 复用 V4.2 下载模块，以 `D:\playground\chutumao-oss-check-v1\target\debug\check-live.exe` 接受每张独立摘要。匿名 GET 403，签名篡改映射 410，四次有效 GET 均 200，临时目录零残留。Mac 从 OSS 独立取回原图。两端与即梦下载回执的 SHA-256 逐张相符：

| 文件 | 字节 | SHA-256 |
|---|---:|---|
| 1.png | 2730889 | `9d989a69ea0820dbf9425e66685fec25ec1dbb0deb7b1ff6051154f45d7f5def` |
| 2.png | 5020889 | `24f7eca3ffcb8ec1a234cf6403995bdd98d36562becf86757a0e63c2ad1d9a58` |
| 3.png | 2346187 | `8f3390929cb91110f8467045bd42c838aceec4fd3f55fe2656e335bdca8ee525` |
| 4.png | 4123452 | `348c53309dfefd987545c8262b0084705ffe8a55e5829cbaf42c118de883f912` |

本批 OSS 副本已批量删除，逐个授权 HEAD 均为 404。原画布保留。常驻跨用户交接、断连回滚、正式 UI 选图和 CDR 置入尚待验收；公网即梦入口继续关闭。

## 2026-12-13 14:35–14:56 CST · 常驻隔离执行器和 HTTPS 联调 `6bb6cea`

**已部署**：`/opt/cdr-jimeng/current` 指向 `r2`；`r1` 为第一版常驻回滚点。使用 `/opt/cdr-oss-check/venv`，systemd 源在 `dreamina-oss-executor/deploy/`。`cdr-jimeng-http.service` 和两个 socket 已启用；CLI 服务由 socket 拉起。网关进程仅能向 `gateway-cn:0600` 的 `/run/cdr-jimeng-http.sock` 提交元数据；`cdr-oss-check` 以 IMDSv2 获取 STS，并通过仅该用户可连接的 `/run/cdr-jimeng-cli.sock` 交付结构化任务。跨用户反向连接及 `nobody` 实测 EACCES。CLI 使用既有登录用户，私有 48 MiB tmpfs，逐张发只读、已 unlink 的文件描述符，下一张须等 OSS 上传确认。HTTP 服务出网白名单为 ECS 元数据、8 个内网 OSS IP 和两台 DNS，公网上传无回退。存量服务 PID 稳定，复测可用内存超过 1 GiB。

- `/etc/cdr/jimeng/` 为 root 0700，`flash.env`（CLI、profile、画布、Flash 和上限 0）、`oss.env`（桶、地域、角色）、`qa.env`（公网下载主机）、`executor`（服务凭证）、`staff-digest`（联调账号摘要）均 0600。服务密钥经 `LoadCredential` 传递。`replay-submission` 仅保存本次恢复用原单编号。禁止在诊断中输出完整链接、账号、凭证或配置内容。
- QA 网关 `/opt/cdr-jimeng/gateway-qa`，`cdr-jimeng-qa.service` 手动启动，无自启。Caddy 按 `gateway-cn/deploy/jimeng-qa.caddy` **仅追加**站点块，复用已有证书，候选和上线前均 `validate` 后 `reload`；TCP/UDP `18443` 及后端 `18002` 均仅 `127.0.0.1`。QA 仅放行订阅、积分、能力和生成；真实店员凭证在转发前和成功后由现网能力接口复核。生产 `gateway-cn` 仍为 `e12eeff`，公网能力 `false`，QA `true`，两侧鉴权订阅均 200/421 B、匿名能力 401，QA 管理路由 404。受控联调见 [V4.3](jimeng-windows-v4.3.md)。
- 5090 临时转发由 Mac 操作员在两个前台终端分别执行 `ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:18444:127.0.0.1:18443 aliyun-ecs`、`ssh -NT -o ExitOnForwardFailure=yes -R 127.0.0.1:18443:127.0.0.1:18444 win5090`（端口空闲时）。只在验收期间保持，结束按 Ctrl+C 关闭两条转发。实测同机制动态 Mac 端口，5090 TLS 验证成功，匿名订阅及能力 401，管理 404，测试后已关闭。
- 蓝银：隔离网关 ASGI → 常驻 UDS → 一次真实生成，28.2 秒，网关返回 4465 B。四张 PNG 共 6,107,225 B，提交前后积分相同。墨绿：HTTPS 联调第一次生成成功、逐项 0 积分，但初次交付未取得首张，未证明具体原因。`r2` 对相同已受理资源的下载退出码 1 或超时仅补读一次，不重试生成。用该原单临时替换 QA 执行器入口为只读恢复，在第一张 PUT 后设置测试停顿，授权列举确认已有一个对象，随即切断 HTTPS，临时文件目录和新增 OSS 对象均归零。临时覆盖已移除，恢复正常服务后用 `recover.py` 取回四张共 15,893,755 B。两批日志共两次提交尝试。
- 两批均为 2560×1440 RGB PNG，Mac 与 5090 `check-live.exe` 各自直拉，8/8 文件逐一哈希一致；匿名 GET 403、篡改后客户端 410、Windows 临时目录零残留。两批对象均在核验后删除并逐项授权 HEAD 404；最终 `jobs/` 列举为空，早期样本已不在，无法区分生命周期与主动清理。网关 71 项通过；执行器 Linux 39 项通过，Mac 35 项通过、4 项 Linux 专用跳过。未启动正式 UI 和 CDR 验收。

**回滚**：先停止 `cdr-jimeng-qa.service` 和临时 SSH 转发。Caddy 变更前哈希 `a142315f4bc1ef597be3cce9a57d413a546ce553874b6b1a88ef310a3c108166`，备份 `/etc/cdr/jimeng/Caddyfile.before-qa`。仅在当前文件仍精确等于备份加本次站点块时才可恢复备份，出现后续变动须保留，仅撤本次追加；同样先 `validate` 再 `reload`。若需关闭常驻执行器，确认无在途后停止两个 socket 和两个服务，禁用已启用的三个单元。版本回退仅在停用期间原子切换 `current`，再启动。角色解绑与网络回滚顺序见上节。
