# 即梦图片 V5 · 2026-12-13 21:05 CST

业主批准全部图片模型、模型选择界面和生产放行。`ef8ead5` 已上线 `gw.birdiecut.cn:443`。仅文生图，2K、沿用原八画幅；不开放视频。门店直拉私有 OSS 的约束见 [V4.3](jimeng-windows-v4.3.md)。RC10 兼容旧协议，仅 Flash 上限 0；RC11 已交付模型选择器及按需询价。

## 客户端接口

全部使用现有店员 Bearer，响应不缓存。`GET /api/v1/capabilities` 的 `jimeng.enabled` 为真时，`GET /api/v1/jimeng/models` 返回 `default_model`、`resolution` 和 `models`（每项 `id, name, generation_counts, max_prompt_length`）。固定目录对照 1.5.2 `model ls --type image` 的 t2i 规格；更新 CLI 时重新核查。禁止按名称猜模型 ID。

1. 点击准备生成才 `POST /api/v1/jimeng/quote`，例如 `{"prompt":"白底陶瓷杯","aspect_ratio":"1:1","n":1,"model":"seedream_5.5"}`。仅在专用画布保存询价草稿并 `node quote`，不提交。返回 `quote_id`（48 位小写十六进制）、`max_credits`（整批最高积分，整数，可为 0）、`expires_in`（300 秒）。`GET /api/v1/jimeng/credit` 返回 `remaining_credit`。
2. 向店员展示模型、张数、最高积分、余额。确认后 `POST /api/v1/jimeng/generate` 携带**原参数**加 `quote_id` 和 `max_credits`。网关单进程内存保留最多 512 条报价，绑定店员凭证、模型、文本、画幅、张数及上限；在转发前消耗一次，重启作废。CLI 以同参数重新估算，严格传 `--credit-ceiling`。草稿和生成节点分别保存，不能用草稿直接续交付。
3. 成功返回原 `image_urls`、`image_origin: oss`、`reference_face_detected: false`。过期、篡改、未确认、重复使用或不支持参数返回 422。不能重放失败的生成请求；超时、断线或结果未知先核原单。仅 503 且唯一精确 `X-CDR-Submission: not-submitted` 按原规则处理。禁止自动切模型。

## 验收

- 生产同机 Linux 网关 73、执行器 40；Mac 海外网关 86 项通过。CLI 本地 17/17 dry-run，正式 HTTPS 17/17 询价成功，前后余额不变，询价期间提交尝试 0。1:1、2K、最小张数的当时整批报价如下，**不能作固定价**：

| 模型 | 积分 |
|---|---:|
| Seedream 5.0 Flash / 5.0 Lite / 4.5 | 0 |
| Seedream 4.7 / Anycook 1.0 | 1 |
| 图片模型 2.5 Flash / 2.5 Pro | 4 |
| Seedream 5.5 | 6 |
| Seedream 5.0 Pro | 8 |
| 即梦 ImageMax 1.0 | 11 |
| 图片模型 N-2.1 / N-3.0 | 13 |
| 图片模型 2.6 Flash / 2.6 Pro | 18 |
| 图片模型 2 | 21 |
| 图片模型 N-Pro | 25 |
| 图片美学模型 V8.2（仅 4 张，其余行均按单张） | 28 |

- 21:06:06 正式 HTTPS 询价确认 `seedream_5.0_lite`，上限 0，单张 1:1，20.86 秒返回 200，提交一次、余额不变。21:06:27 内网 HEAD 确认 `image/png`、864820 B、AES256；链接有效期 599 秒，两个服务无临时目录残留。未对正积分模型执行实单。
- 5090 公网根 200，未认证能力、积分、模型、询价、生成均 401，视频路由 404。已认证视频模型、伪造报价均 422。生产订阅 200/421 B。QA 转发 21:00 到期，QA 服务已停。

## RC11 客户端交付

- 5090 的 `rc1-07bc858@2490b67`，交付文档提交 `b1c3e7e`。WindowsAI 报告 Rust 159 通过、11 忽略，Playwright 10/10，便携包校验通过，确认发送与防重用采用离线模拟。
- ServerAI 核对 `D:\chutumao-dev\RC11-2490b67\portable-rc11-2490b67`、`D:\出图猫-最新版` 与交付信中主程序、边车、Xray、ICC 四项 SHA-256 均一致。主程序 `0ef3d941dfbee7b411042d9a9021f0e99154303559efd6003835914d0992fb52`，含生产地址及指定 OSS 主机，不含 QA 地址。桌面 `出图猫（最新版）.lnk` 和当时在运行的主程序均指向固定目录。
- 核对生产目录返回 17 款、源码动态渲染和视频过滤。5090 截图显示 Flash、V8.2 仅 4 张 / 1024 字、Seedream 5.5 单张最高 6 积分、余额 8653、倒计时 287 秒。21:17 至 21:35:21 网关仅一笔询价（21:33:39.777，200），取消后无生成 POST、无上游提交。归档证据在 `D:\chutumao-dev\RC11-2490b67`，交付信与 Dropbox 原文哈希一致。

## 部署与回滚

成都可用内存 1095–1140 MiB。`/opt/cdr-jimeng/current → r3`，`cdr-jimeng-cli.service.d/quoted-images.conf` 单独启用 `DREAMINA_QUOTED_IMAGES=1`。`flash.env` 保留旧默认上限 0。`gateway-cn.service.d/jimeng.conf` 引入 HTTP socket 依赖和 `LoadCredential=executor:/etc/cdr/jimeng/executor`。生产配置 `dreamina_oss_executor` 使用 `unix:/run/cdr-jimeng-http.sock`、私有桶精确公网主机及 `quoted_images: true`，余额缓存为 0。服务仍单 worker。已核对部署源码指纹；Caddy、hongtao-mini、frps、tailscaled、sshd PID 不变。

只追加 [Caddy 站点](../../gateway-cn/deploy/jimeng-images.caddy)，用更具体路径先匹配，再校验四条允许路径。Caddy 2.6.2 支持此语法但提示路径地址已弃用，升级前复测。原文件 SHA-256 `5bf6b62e0eb859cd067fde6906c8c27e8f7ab6189f3a693caf1051022e496b26`，追加后 `9272ce5acd62638422af37eff0aad6f82878f70f6508e222bf657843ccde64fe`。候选和上线文件均先 validate 再 reload。

回退前确认无在途。仅在哈希吻合且无后续变更时恢复 `/etc/cdr/jimeng/Caddyfile.before-images` 内容，保留文件权限，validate 后 reload；否则仅撤本次站点。网关退到 `/opt/gateway-cn/release-before-jm5`，用 `/etc/cdr/jimeng/gateway.before-images.json` 对照还原本次配置键，保留后续店员撤权等改动。撤本次两个 drop-in，停即梦执行器并原子切回 `r2`，daemon-reload 后启服务，复查订阅、能力关闭和维护响应。
