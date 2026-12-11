# 即梦 OSS 执行器

仅部署到与私有 OSS 桶同地域的**独立中国区 Linux 环境**。国内 `gateway-cn` 调用其 `POST /generate` 获取纯 JSON，其余图片流量为即梦 → 执行器 → OSS 内网，门店从 OSS 公网端点直拉。

1. 安装 `dreamina-canvas` 1.5.2，在独立服务用户的 HOME 下完成 `--region cn --profile cdr-oss` 授权，选定专用画布。生产前确认模型可用画幅、报价、`--count 2/4` 与完成回执。
2. 桶设为私有，关闭公共访问，给 `jobs/` 前缀配 1 天删除生命周期。执行器只需该前缀的 `oss:PutObject`、`oss:GetObject` 和 `oss:DeleteObject` 权限。优先向 SDK 注入短期 STS（含安全令牌）；使用长期 RAM 凭证时，仅配置在执行器的受保护服务环境。OSS 按天处理生命周期，实际清除时点以对象存储为准。
3. 设置 `DREAMINA_CLI`（绝对路径）、`DREAMINA_PROFILE`、`DREAMINA_PROJECT`（UUID）、`DREAMINA_MODEL`、`DREAMINA_CREDIT_CEILING`、`OSS_BUCKET`、`OSS_REGION`（如 `cn-hangzhou`）、`EXECUTOR_BEARER_FILE`（与网关共享的随机服务口令文件，至少 32 个 ASCII 字符）。SDK 读取 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET` 和可选 `OSS_SESSION_TOKEN`。服务账号独占 HOME，建议 `UMask=0077`，切勿将环境值写进仓库。
4. 在本目录用 Python 3.12 安装依赖，启用单进程 `uvicorn app:create_app --factory --host 127.0.0.1 --port 18001 --workers 1 --no-access-log`；由可信 HTTPS 反向代理暴露固定 `/generate`，仅向 `gateway-cn` 开放。外层代理请求体上限 16 KiB，网关及代理超时应覆盖最长约 4 分钟。

接口输入示例 `{"prompt":"红色促销背景","aspect_ratio":"16:9","n":4}`，输出 `{"image_urls":[...]}`，与 [国内网关契约](../gateway-cn/README.md#私有-oss-元数据接入)一致。上传使用内网域名；签名使用公有桶域名、OSS V4、有效期 600 秒。生成结果不得记录签名链接。被拒或超时的生成不会自动重发，以免重复扣分。
