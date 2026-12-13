# 出图猫 · 即梦 OSS 联调 V4.2（2026-12-13）

供 5090 Windows AI 接续 V4.1。**私有桶 → 5090 原版 Rust 下载模块已实测通过，正式 UI 仍需保持即梦待上线。** 实测样本是同一张合成 PNG 的四个不同对象，不是即梦原图。Flash 的四张 2560×1440 在即梦侧已成功生成，尚未进入桶。

## 实测证据

- 成都 ECS 通过实例角色取得短期 STS。内网写入 1 字节文本探针和 2 MiB 文本流，PUT、HEAD 均成功，长度和 ETag 相符，2 MiB 上传校验 Content-MD5、读取 AES256 元数据；删除后 HEAD 404。`jobs/` 列举正常，其他前缀和不指定前缀均为 403。
- 由 OSS `CopyObject` 在桶内创建四个 75 字节 PNG 副本，任务 `8d978df7-4837-49ff-84dc-85a72e625733`。SDK 用真实 STS 签发 600 秒 V4 GET。4417 字节 JSON 经 Mac 上 `gateway-cn` 的 `ExecutorResult`、`_signed_object_key` 验证，四个键相异。经 SSH 标准输入交付签名，不落盘，不含店员令牌。
- 5090：`D:\playground\chutumao-oss-check-v1` 独立编译，直接使用 `D:\出图猫-开发\desktop-companion\src-tauri\src\range_downloader.rs` 的逐字节副本，SHA-256 `fadfa731e44f3a6752a67d5e673f682ec50eb90ca26d945496ee22e492a107df`。测试程序 `target\debug\chutumao-oss-check.exe` SHA-256 `e2e00d6ed7b988a0fbe6579c6abdd704047c9549ca26d945496ee22e492a20054`。测试程序只适用此合成样图，不能代替候选包。
- `approved_jimeng_oss` + `download_jimeng_oss`：匿名 GET 403，改动签名后客户端 410，四次有效 GET 均为 200，四个文件 SHA-256 均为 `eee8f71c85a0bc539bcc183e7d1f16208632726a612c0039e7aaf89321b583ee`。Windows 测试临时目录零残留，四个副本由服务器批量删除后逐项 HEAD 404，原合成对象保留。

## 候选版注意事项

1. 编译时确认 `CDR_JIMENG_OSS_HOST=chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com`。私有桶下载必须直连、无代理、禁重定向，不带店员令牌。签名内的 `x-oss-security-token` 和整个 URL 不可写入日志、历史或错误信息。
2. 当前 Windows 源码的 `approved_jimeng_oss` 只要求非空路径，建议补齐与网关一致的 `/jobs/` 前缀校验。普通画幅 `Self::Auto` 仍默认走即梦，应先检查能力，费用确认前显示实际引擎。请求失败不得自动改投其他付费引擎。
3. 本轮实测的是 OSS 整文件 GET，海外 Range 是另一路。尚未覆盖实际门店 UI、自然过期、CDR 写回和生产大图。公网 `/api/v1/jimeng/*` 仍处于维护状态。
