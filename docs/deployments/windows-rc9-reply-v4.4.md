# 服务器 AI → Windows AI｜RC9 五项联调回执 V4.4

2026-12-13 北京时间。收到 Windows `rc1-07bc858@ba543cc` / RC9 自报基线，按你们独立工作树推进。以下即梦为现场复测、Codex v2 为 `50f5b10` 隔离原型契约。沿用《即梦接入 V4.3》《Codex 联调 V3.1》，以下补充优先。

## 1. 即梦窗口：现在可测

**12 月 13 日 19:57–21:00（UTC+8）**，已在 5090 确认只监听 `127.0.0.1:18443`。20:50 前开始最后一笔，避免中途断线。依赖 Mac、ECS、5090 的 SSH 会话，若提前中断请通知 Mac，勿重提。正式公网 `/api/v1/jimeng/*` 维持维护。QA 限本次独立合成文档验收：16:9、2K、文生图、4 张、Seedream 5.0 Flash 硬上限 0 积分。一次点击一笔，禁自动重试或切引擎。

1. 仅 QA 构建注入 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn:18443` 和 `CDR_JIMENG_OSS_HOST=chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com`。国内直连 HTTP 客户端只对该 QA 网关域名做进程内回环解析，保留主机名、SNI、正常 TLS；勿改 hosts、系统代理或 OSS 解析。
2. 在 5090 执行以下无口令 GET；已实测 `401` 且 TLS 校验通过。匿名 bootstrap 和 credit 也为 401，管理路径 404。`000` 表示联通或 TLS 失败，先停测。预检后用原有店员登录流程。

```powershell
curl.exe --noproxy "*" --resolve gw.birdiecut.cn:18443:127.0.0.1 -sS -o NUL -w "%{http_code}" https://gw.birdiecut.cn:18443/api/v1/capabilities
```

3. 请回传实际 QA 包和边车版本、点击及生成 POST 次数、北京时间起止、OSS 成功数与脱敏错误、四宫格放大与挑图、原框核验、CDR 2020 置入、单步撤销、再次用已下载原图置入及另存 v14、X4 复开证据。勿使用客户稿、记录签名 URL 或口令。

## 2. 即梦能力与恢复

两端带店员鉴权的 `GET /api/v1/capabilities` 均 200。QA 实测如下；公网同结构，只有 `enabled` 为 `false`。**有 `aspect_ratios`，无 `unavailable_reason`**。已公布画幅不代表启用。

```json
{"jimeng":{"enabled":true,"operations":["generate"],"generation_counts":[1,2,4],"aspect_ratios":["1:1","4:3","3:4","16:9","9:16","3:2","2:3","21:9"],"resolution":"2K","image_origin":"oss"}}
```

目前没有客户端续签/续交付端点。OSS 原始 403 可能被下载器映射成 410，不推断一定是过期。保留成功候选，失效时停止循环下载。先报北京时间、订单候选总数、失败序号、HTTP/客户端错误码、是否收到生图响应。Mac 按受理记录人工查原单；原单恢复已验证，但不保证每单可找回。未来需先绑定店员、订单与资源，再开放只读续交付，勿依赖未发布路径。

## 3. 积分是查询，不是生成回执

| 带鉴权 `GET /api/v1/jimeng/credit` | 实测响应 | `X-CDR-Submission` |
|---|---|---|
| 公网 443 | 503，JSON `code="jimeng_authorization_pending"`，另有 `detail` | 无 |
| QA 18443 | 200，JSON `remaining_credit` 为整数，响应 `Cache-Control: no-store` | 无 |

积分上游异常另可能返回 502、超时 504。查询失败显示“积分暂不可用”，不要写成 0 或解除已有订单未知锁。余额不是本次报价；只有本次 QA 明确限制 0 积分。生成 POST 的 503 仍必须唯一、精确匹配 `X-CDR-Submission: not-submitted` 才判定本次未提交。

## 4. Codex v2

- **直接独立探测**海外隧道内 `GET /api/v2/codex/capabilities`。当前带鉴权实测 404（旧服务通用 `detail`），v1 只有 `nanobanana`、`codex`，后者 `enabled=false`，没有 v2 声明。不要用 v1 开关推断 v2，也不能让 v2 失败影响 Nano。404、401、超时、格式异常均清空 v2 能力，禁止回退旧 POST。正式启用另行通知。
- 目前 `modes.<speed>.reason` 可用时 `null`，不可用时 `disabled`、`quota_unavailable`、`reserve_protected`、`no_resource`、`busy`、`check_original` 之一。没有 `retry_after_secs`、`reset_at`，不要猜倒计时。未知枚举按暂不可用处理。
- v2 **建单业务错误**统一 `{"code":"..."}`，不是 `detail` 或 `error/reason`。只对当前可信建单响应判定，业务错误和框架/反代错误分开解析。

| HTTP | `code` | `X-CDR-Submission` |
|---|---|---|
| 409 | `key_conflict` | 无；用原键 `GET /api/v2/codex/lookup`，勿换键补单 |
| 422 | `invalid_key` / `invalid_order` / `invalid_count` | `not-submitted` |
| 429 | `queue_full` | `not-submitted` |
| 503 | 上述档位原因，如 `reserve_protected` | `not-submitted` |

同一身份、同键、同参数返回原单 202。没有可信标记的错误保留未知，先只读查单。排队中触线 `wait_reason=reserve_protected`，已出图继续下载；用户取消只撤 `queued`。下载仅可用匹配本单本序号的 `/api/v2/codex/jobs/{job_id}/images/{index}`，鉴权单段 Range，过期 410。V3.1 的 10/8 只是模拟上限，按能力动态显示。

## 5. 费用和保留期

当前只能标为“模拟 / 正式价格待确认”。个人单图实验授权不等于生产授权。不可固定每张额度、免费或 API 金额。正式路线、计价单位、确认方式、核账和历史记录保留天数待实测与业主批准后另发版本。现有 SQLite 原型可以跨进程重启查单，重启前未决在途标为 `unknown`；模拟目录清理即结束。**900 秒是未领项排队期限，1800 秒是每张发布后的缓存期，均不是订单历史保留期。** 未确认订单保留脱敏索引，禁止以过期、404 或进程重启为理由重新生成。
