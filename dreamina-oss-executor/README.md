# 即梦 OSS 执行器

仅部署到与私有 OSS 桶同地域的中国区 Linux 环境。成都 ECS 允许同机隔离执行。国内 `gateway-cn` 调用 `POST /generate` 获取纯 JSON，图片流量为即梦 → 执行器 → OSS 内网，门店从 OSS 公网端点直拉。内网失败不得改用公网上传。

**成都常驻部署**：使用 `deploy/` 下四个 systemd 单元。`cdr-jimeng-http.socket` 只允许 `gateway-cn` 连接，执行器以 `cdr-oss-check` 运行，在本机 UDS 上接收带服务鉴权的 `/generate`，限制网络目标为 IMDS、内网 OSS 及指定 DNS。`cdr-jimeng-cli.socket` 只允许 OSS 用户连接，`cli_channel.py` 以 CLI 登录用户身份读取固定画布，禁用 IMDS。双方只传结构化任务、回执和已解除目录链接的只读文件描述符。下张下载在上张上传成功并关闭文件后才启动。CLI 私有 `/tmp` 限 48 MiB。详见[部署、实测及回滚](../docs/deployments/jimeng-oss-chengdu.md)。

`DREAMINA_CLI_SOCKET=/run/cdr-jimeng-cli.sock` 启用隔离模式，未指定模型的任务固定 `high_aes_general_v50_flash`、上限 `0`。成都 R3 的 CLI 服务显式启用 `DREAMINA_QUOTED_IMAGES=1`，由受信网关验证一次性报价后提供模型与整批上限。`/quote` 只创建草稿并查询报价；`/generate` 才能提交。详见 [V5](../docs/deployments/jimeng-images-v5.md)。同一已成功资源的 `resource download` 仅在通用退出码 1 或超时时允许再读一次；不重试生成，也不重试认证失败、无效回执和校验错误。CLI 端操作日志记录提交编号、张数、模型、上限、阶段及错误类别。以下单进程/HTTPS 配置适用于独立部署，成都不要以单进程合并两个身份。

1. 安装 `dreamina-canvas` 1.5.2，在独立服务用户的 HOME 下完成 `--region cn --profile cdr-oss` 授权，选定专用画布。生产前确认模型可用画幅、报价、`--count 2/4` 与完成回执。
2. 使用专用私有桶，开启阻止公共访问，保持版本控制关闭，给 `jobs/` 前缀配置 1 天删除生命周期。生成角色需要该前缀的 `oss:PutObject`、`oss:GetObject`、`oss:DeleteObject`，主动清理另需允许按 `jobs/` 列举对象的桶级 `oss:ListObjects`。优先向 SDK 注入短期 STS（含安全令牌）；长期 RAM 凭证仅配置在执行器的受保护服务环境。
3. 设置 `DREAMINA_CLI`（绝对路径）、`DREAMINA_PROFILE`、`DREAMINA_PROJECT`（UUID）、`DREAMINA_MODEL`、`DREAMINA_CREDIT_CEILING`、`OSS_BUCKET`、`OSS_REGION`（如 `cn-hangzhou`）、`EXECUTOR_BEARER_FILE`（与网关共享的随机服务口令文件，至少 32 个 ASCII 字符）。SDK 读取 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET` 和可选 `OSS_SESSION_TOKEN`。服务账号独占 HOME，建议 `UMask=0077`，切勿将环境值写进仓库。
4. 若使用独立 ECS，优先只设置 `OSS_ECS_ROLE_NAME` 为实例 RAM 角色名（不是策略名）。使用 IMDSv2，不降级到 v1 或环境密钥。上传、签名、清理共享进程内 STS，剩余有效期不足 870 秒时刷新；刷新失败在 CLI 计费调用前中止。需在正式生成前另验角色授权和桶访问。未设置该变量时沿用环境凭证，短期环境凭证须由部署方更新并重启。
5. 在本目录用 Python 3.12 安装依赖，启用单进程 `uvicorn app:create_app --factory --host 127.0.0.1 --port 18001 --workers 1 --no-access-log`；由可信 HTTPS 反向代理暴露固定 `/generate`，仅向 `gateway-cn` 开放。执行器生成预算为 210 秒，网关转发预算默认 260 秒，反代超时建议为 300 秒。两段反代都须把下游断开传到上游，生成 POST 禁止自动重试。

`DREAMINA_CREDIT_CEILING` 必填，单位为每批积分，可明确设为 `0`。即使即梦返回无需额外确认，也要把上限原样传入 `--credit-ceiling`。Flash 的零积分报价仅针对现场账号和当时的模型规格，不保证长期有效。缺省或负数不启动。不得用 `--yes` 替代上限。

接口输入示例 `{"prompt":"红色促销背景","aspect_ratio":"16:9","n":4}`，输出 `{"image_urls":[...]}`。开放的画幅为 `1:1`、`4:3`、`3:4`、`16:9`、`9:16`、`3:2`、`2:3`、`21:9`，`8:1` 返回 `422`。上传前校验大小、SHA-256 和静态 PNG、JPEG、WebP 容器结构。上传使用内网域名，签名使用桶的公网域名、OSS V4、有效期 600 秒。生成结果不得记录签名链接。

每个有效任务在启动计费 CLI 前，通过同一内网 SDK 客户端按 `jobs/` 列举（限一条），写入随机独立目录下的 1 字节 `probe.txt`，HEAD 核对长度和 ETag，再批量删除并核对删除回执。每批额外产生四次 OSS 请求，按桶的实际费率计费。权限、连通性、删除或凭证预检失败返回 `503` 和 `X-CDR-Submission: not-submitted`，未提交即梦。删除失败的探针由扫描和生命周期兜底。预检通过后仍可能发生上传失败，此时禁止自动重新生图。每张原图上传成功即删除临时文件，不等整批结束。

断开或超时会终止本地 CLI，阻止后续上传并回滚已尝试写入的对象。正在执行的 OSS 调用会先返回，执行器再完成回滚并释放并发槽。已经提交到即梦的任务可能继续执行和计费，`--credit-ceiling` 仍适用。

### 恢复已受理的任务

部署时为 `app` logger 配置仅运维可读的 INFO 日志，提交前记录 `id` 和张数；它表示一次尝试，不能据此推断已扣费。恢复前核对原账号、画布、业务归属及原提交编号。管理员在执行器环境中单独使用 `recover.py --submit-id <原UUID> --count <原张数>`，由受信本地程序用子进程管道直接读取 stdout JSON，禁止落文件、打印或将链接写日志。没有店员可调用的恢复端点。恢复只做存储预检、等待原任务、下载和上传，绝不创建新节点；仍会产生 OSS 请求。仅接受任务与每张资源均 `succeeded`、画布及数量相符的结果。重复交付使用新 OSS 前缀，失败回滚不影响历史交付。

### 清理

执行器启动时及每轮间隔 5 分钟扫描 `jobs/`，按 OSS 的 `LastModified` 主动删除满 23 小时的对象，为 24 小时目标留出重试时间。部分删除失败会告警并在下一轮重试。部署验收应验证分页列举、永久删除、断连传播和告警。服务停机、OSS 不可用或权限错误可能使清理超过 24 小时，按日的生命周期作为兜底。 [国内网关契约](../gateway-cn/README.md#私有-oss-元数据接入)
