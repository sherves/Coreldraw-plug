# 出图猫 · Codex 订单联调 V3.1｜给 Windows AI（2026-12-13）

**状态：隔离模拟协议。** Mac `gateway-overseas/codex_lab` 已用 ASGI 验证下列交互，海外机已做无网络合成负载。生产网关尚未挂载 v2，两个实际模型均未获准试单。Windows 请先做独立模拟与契约测试，勿向生产环境 POST 探活。客户端只用店员授权。没有单图价格、共享额度消耗和实际路由的确认前，禁用真实购买。

## 与既有协议共存

- 即梦继续看《出图猫-即梦接入-V4.3》：复核 443 关、私有回环 18443 开，接通需约 Mac 临时转发。即梦 QA 为零积分 Flash，OSS 签名整图 GET，不能套用海外 Range。Nano 生产能力开，价格确认照旧。两者继续 `1/2/4`，不发 `speed`。
- 旧海外 `GET /api/v1/capabilities` 仍给 `codex.enabled=false`。**不要给旧的 `/api/v1/generate` 添加字段**。新客户端未来仅在明确支持 v2 的环境探测以下能力，缺失、404、鉴权失败、切换身份/环境时清空旧能力并关闭对应入口。不回退到旧通道购买。
- 以下全部是海外专用隧道内相对路径，沿用 `Authorization: Bearer <店员口令>`。模拟用自建假凭证，不记录口令、提示词、链接或客户稿。一份凭证对应一个订单所有者；共享同一店铺凭证不能区分个人。用户退出后禁止旧请求回写。

## 能力和提交

`GET /api/v2/codex/capabilities` → 200，示例上限仅供 UI 试验：

```json
{"default_speed":"normal","aspect_ratios":["1:1","3:2","2:3"],"modes":{
  "normal":{"available":true,"reason":null,"default_n":1,"quick_counts":[1,2,3],"max_n":10,"custom":true},
  "fast":{"available":false,"reason":"reserve_protected","default_n":1,"quick_counts":[1,2,3],"max_n":8,"custom":true}
}}
```

`available` 是当前可接受新订单，非保证立即执行。`disabled` 未开放，`quota_unavailable` 额度待更新，`reserve_protected` 已触发编程额度保护，`no_resource` 缺可用图片资源，`busy` 正忙，`check_original` 先核实在途原单。不要展示账号身份。普通不可用时仍要求显式选快速。仅文生图、固定 medium、无透明。生成按钮与 `n` 同步；切档超限提示重选。自定义替换总数，下一单恢复默认。

`POST /api/v2/codex/jobs`；`Content-Type: application/json`，**唯一** `Idempotency-Key: <小写带横线 UUID v4>`。点击前保存该键和原文档绑定，一次用户操作只建一次键。每行是独立例子，后两种需对应能力允许：

```jsonl
{"prompt":"青绿色陶瓷杯，白底","aspect_ratio":"1:1","speed":"normal","n":1}
{"prompt":"青绿色陶瓷杯，白底","aspect_ratio":"1:1","speed":"fast","n":3}
{"prompt":"青绿色陶瓷杯，白底","aspect_ratio":"1:1","speed":"normal","n":8}
```

`n` 必填严格正整数，不收数字字符串/小数/空值。`speed` 缺省普通，`aspect_ratio` 缺省 1:1，`prompt` 去首尾空白后 1–8000 字符，正文最多 64 KiB。拒绝额外参数，包括账号、模型、并发数。202 即已建单，返回下述状态；同所有者同键同参数返回原单，不重复提交上游。**202 不等于已经扣费或生成成功。**

## 查询、下载、取消与断线

- `GET /api/v2/codex/lookup`，附原 `Idempotency-Key`，只读找回响应丢失的订单。已知编号改用 `GET /api/v2/codex/jobs/{job_id}`。200 返回整单，按 1–2 秒一次串行查询；网络异常退避至 5–10 秒，不并发轮询。404 可能是凭证、环境或受理时序问题，不证明未扣费。保留线索，不换新键重提。
- `POST /api/v2/codex/jobs/{job_id}/cancel` 空正文，200 返回最新状态；只取消 `queued`，可重复请求。离开页面、断线或退出客户端不等于主动取消。模拟排队自建单起最多 900 秒，超时未领项为 `not_submitted`；已领项按各自时限收尾。快档触线保留已出图，余项等待或用户取消，不自动换档。
- 响应例：#2 先出，#1 失败，#3 待核。编号 `job_id` 为 32 位小写 hex，固定 `index=1..n`。以下字节数与时间为示意。

```json
{"job_id":"1234567890abcdef1234567890abcdef","speed":"fast","n":3,
 "counts":{"queued":0,"running":0,"ready":1,"expired":0,"cancelled":0,"unknown":1,"failed":1,"not_submitted":0},
 "wait_reason":null,"items":[
  {"index":1,"state":"failed"},
  {"index":2,"state":"ready","size":1573407,"content_type":"image/png","expires_at":1797161400,
   "download_url":"/api/v2/codex/jobs/1234567890abcdef1234567890abcdef/images/2"},
  {"index":3,"state":"unknown"}]}
```

- `queued` 未领，`running` 已领可能已提交，`ready` 生成成功待下载，`expired` 缓存过期，`failed` 已明确失败但未必免费，`unknown` 结果待核，`cancelled` 已取消未执行项，`not_submitted` 确认未发。`wait_reason` 表示剩余排队原因，例如 `reserve_protected`，不改变成功项。`unknown` 由服务器核账；客户端只读查单。不要伪造百分比。
- `ready` 立即并限流下载。不信任任意链接，只允许与当前任务号和序号完全一致的上述路径，禁重定向，沿用海外鉴权及单段 Range（200/206 校验总长、区间与内容；416 检查本地分段；410 已过期或文件丢失）。`expires_at` 为 Unix 秒，逐张发布后 30 分钟。仅重下原图，不重生。任务记录可跨进程重启查询；缓存被清理或主机重启后不承诺原图仍在。模拟库保留到实验目录清理，正式查单期限待定。
- 下载中、校验完成、预览、选图及 CDR 写入是客户端本地状态。先亮原格，不抢焦点、不自动写稿，置入前重新核验原文档及框，沿用既有写锁、撤销和 v14 验收。

## 失败提示

`401 unauthorized` 重新登录；`409 key_conflict` 同键参数变化，先查原单；`413 too_large` 缩短请求；`422 invalid_key/invalid_order/invalid_count` 检查参数；`429 queue_full` 队列已满；`503` 按能力原因提示。仅 v2 建单上述 401/413/422/429/503 且有唯一 `X-CDR-Submission: not-submitted` 才确认本次拒收，不能据此抹掉之前的未知提交。断连、超时、异常 200、未标记 5xx 均先查单。禁止自动转 Nano、即梦、付费 API 或再次下单。

建议回传：分支、提交、模拟版本、点击/建单/查单/Range/写入次数、候选序号与状态。重点覆盖 3、8 张，触线、#2 先出、断开重连、取消余项、过期、撤权和切换文档。
