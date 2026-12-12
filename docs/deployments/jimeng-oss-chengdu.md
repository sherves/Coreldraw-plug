# 出图猫即梦 OSS 配置与实测（2026-12-12）

使用现有阿里云 OSS 服务，新建按量计费的成都私有桶。未购买资源包或计算实例。

- 执行器：`OSS_BUCKET=chutumao-jimeng-cd-7f3a92`、`OSS_REGION=cn-chengdu`，上传与清理走 `oss-cn-chengdu-internal.aliyuncs.com`。
- 国内网关 `dreamina_oss_executor.download_host` 和客户端编译变量 `CDR_JIMENG_OSS_HOST` 均应为 `chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com`。仅在执行器就绪后切换路由。
- 标准本地冗余，私有，阻止公共访问，版本控制关闭，OSS 完全托管 AES256。`expire-jobs-1d` 已启用：仅对 `jobs/` 下文件和未完成分片执行 1 天过期。OSS 异步处理，不保证整 24 小时删除。
- RAM 自定义策略 `ChutumaoJimengOssJobs` v1：`jobs/*` 的 `PutObject`、`GetObject`、`DeleteObject`，以及仅当 `oss:Prefix` 等于 `jobs/` 时允许该桶 `ListObjects`。未绑定身份，未创建长期密钥。

控制台上传 `jobs/chutumao-check-7f3a92.png`（2×2 合成 PNG，75 字节）；同一对象匿名 GET 403，控制台生成的 300 秒签名 GET 200，响应标明 AES256，内容逐字节一致，SHA-256 `eee8f71c85a0bc539bcc183e7d1f16208632726a612c0039e7aaf89321b583ee`。保留该样本供后续核验过期删除。用已授权的列表核验，不能用匿名 403 判断对象是否存在。

待办：独立成都执行环境落地后，只向专用角色绑定上述策略。当前 SDK 使用环境变量凭证提供者，需要短期 STS 注入与自动续期，不能只绑定实例角色就假定可用。验证限定前缀列举、越权拒绝、批量删除、600 秒 V4 签名、店员 Windows 直拉、即梦生成及断连回滚。以上控制台测试不等于执行器权限验收。
