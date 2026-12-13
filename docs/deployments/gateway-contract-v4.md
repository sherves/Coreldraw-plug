# 出图猫｜Windows 与云端联调说明 V4.1

2026-12-13，补充桌面《AI 接手 V4》。国内、海外网关均已发布 `60b2965`。本说明是客户端接口交付，Windows 在自己的分支实施；服务器改动由 Mac 侧处理。

## 先做这三件事

1. **试用包显式选择 Nano Banana 3。** 现场 `FrameGenPanel.tsx` 对另两项已有待上线提示，但 `src-tauri/src/workflow.rs` 的 `Engine::route` 仍把普通画幅 `Auto` 解析成 `Jimeng`。核查所有 UI 与 IPC 路径：自动模式只从已启用且支持当前操作的引擎中选，价格确认前固定并展示实际引擎。显式选择未上线引擎应在本地阻止，不能默默改用另一付费通道。
2. **按不同来源分别获取能力。** 国内普通 HTTPS 与海外现有专用隧道各一次 `GET /api/v1/capabilities`，用各自现有店员鉴权，不发生成 POST 探活。只接受对应来源的字段；`enabled` 仅表示已配置，不保证额度、账号、连通性。若缺字段或请求失败，保留未上线通道关闭，现有 Nano 显式路径按已知兼容策略处理。不要把账号、节点或签名 URL 落日志。
3. **保护计费边界。** 目前 `rejected_before_generation` 只接收状态码。若支持新版协议，应在解析错误前从该次可信网关响应读取 `X-CDR-Submission`。仅 `503` 且该头精确为 `not-submitted` 可证明此次禁用通道在网关未提交。**不能一概把 503 当成免费失败**。旧客户端维持保守处理即可。不得利用一次拒绝清除之前的未知任务。

## 实测配置与路径

| 来源 | 配置或端点 | 当前状态 |
|---|---|---|
| 国内 | 构建注入 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn`。`GET /api/v1/bootstrap` | 公网鉴权实测 200，421 字节，`no-store`。不要写死域名。 |
| 国内 | `GET /api/v1/capabilities` | 公网鉴权实测 `jimeng.enabled=false`，5090 匿名 401。 |
| 海外 | 专用隧道内 `GET /api/v1/capabilities` | 回环鉴权实测 `nanobanana.enabled=true`、`codex.enabled=false`。勿经国内转发或改成公网直连。 |
| 即梦 | `POST /api/v1/jimeng/generate`、`GET /api/v1/jimeng/credit` | 公网 `/api/v1/jimeng/*` 仍由 Caddy 维护规则返回 503，不一定有新响应头。国内机回环积分 200 不代表公网已开。 |

两侧分别返回如下字段（节选），不是一个合并端点：

```json
{"jimeng":{"enabled":false,"operations":["generate"],"generation_counts":[1,2,4],"image_origin":"oss","resolution":"2K"}}
```
```json
{"nanobanana":{"enabled":true,"operations":["generate","decompose","upscale","vector_cleanup"],"generation_counts":[1,2,4]},"codex":{"enabled":false,"operations":["generate"],"generation_counts":[1,2,4],"aspect_ratios":["1:1","3:2","2:3"]}}
```

## 生图与下载

- 海外 `POST /api/v1/generate`，JSON。普通文生图示例 `{"channel":"nanobanana","operation":"generate","prompt":"红金门头底纹","aspect_ratio":"8:1","n":4}`。普通候选 1/2/4，透明素材传 `background:"transparent"`。画幅枚举 1:1、1:4、1:8、2:3、3:2、3:4、4:1、4:3、4:5、5:4、8:1、9:16、16:9、21:9；上游可用性以实际结果为准。
- 海外 `POST /api/v1/source`：店员鉴权，正文直接发 PNG/JPEG/WebP，指定对应 Content-Type，默认上限 12 MiB，成功 201 返回单个缓存条目。该传输上限不同于边车原图 12×1024² 像素的取样上限。
- 高清：`{"channel":"nanobanana","operation":"upscale","source_cache_id":"<上传返回的32位小写hex>","resolution":"8K","upscale_style":"preserve"}`。4K/8K，`preserve` 或 `redraw`。短边小于 2048 时 8K 先做 2K，可能产生两次上游调用。8K 整体预算 360 秒，常规 240 秒，客户端应留出传输余量。
- 净底：`operation:"vector_cleanup"`，源图必填；`vector_style` 为 `monochrome` 或 `flat_color`，固定 2K。非普通生成 `n=1`。`decompose` 只说明上游适配存在，不是完整死图拆层已交付。
- 海外生成成功 `{"channel":"nanobanana","images":[{"cache_id":"<id>","download_url":"/api/v1/download/<id>","size":1234,"content_type":"image/png"}]}`。候选按生成顺序返回。仅用现有隧道及鉴权请求相对路径；30 分钟缓存，单段 Range 取 206，校验 Content-Range、总长和内容。取消后能恢复则只补缺段。
- 即梦上线后请求 `{"prompt":"红金底纹","aspect_ratio":"16:9","n":4}`，支持 1:1、4:3、3:4、16:9、9:16、3:2、2:3、21:9。8:1 不可用。成功 `{"image_origin":"oss","image_urls":["<签名链接>"],"reference_face_detected":false}`，链接数须等于 n。仅直连编译变量 `CDR_JIMENG_OSS_HOST=chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com` 的 `/jobs/` 路径，V4 GET 有效期最多 600 秒，不带店员口令、禁止重定向。尚未实测执行器生成与直拉。
- Codex 仍禁用：预定只支持 1:1、3:2、2:3 文生图，默认 1K，单图 `medium`，不支持编辑和透明。网关串行逐张提交。没有自动切换 Nano 或重新下单。

## B4 联调验收

| 情形 | 处置 |
|---|---|
| 生成路由鉴权拒绝 401、明确排队未受理 429、新网关禁用 503 带指定头 | 该请求没进入生成；提示用户，禁止自动重新购买。仅限可信网关的本次生成响应。 |
| 403（例如提交后撤权）、无标记的 5xx、断连、超时、回包损坏 | 可能已计费。保留未知状态，核账后再明确确认新任务。上游繁忙也可能映射为 503。 |
| 下载失效、部分损坏 | 保留成功候选，必要时只重取损坏项；失效不循环，绝不将重新生成说成续传。 |
| COM 写入结果未知 | 与生成是否计费独立处理，沿用本地写锁与原回执核验。 |

每组分别记录客户端 POST 次数、候选数、下载 GET/Range、摘要和写入次数。四候选一次客户端 POST 可能对应四次上游调用，不能据此推算单价。当前生成接口没有跨重启幂等或查账 API。以合成素材先做取消/断流各 10 组；首次真实付费待业主明确预算。联调反馈给 Mac：版本、北京时间、引擎、画幅/张数、脱敏错误和计数，不附签名链接、账号凭证或客户原稿。
