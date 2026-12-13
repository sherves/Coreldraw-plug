# gateway-overseas 生图 API

下列业务请求都需要店员 `Authorization: Bearer <口令>`。海外网关经门店隧道访问，图片继续使用 `/api/v1/source` 上传和 `/api/v1/download/{cache_id}` 下载。上传支持 PNG、JPEG 和 WebP。下载支持 `Range`，缓存保留 30 分钟。

## `POST /api/v1/generate`

```json
{"channel":"codex","prompt":"红金餐饮门头底纹","aspect_ratio":"3:2","n":4}
```

```json
{"channel":"nanobanana","operation":"vector_cleanup","source_cache_id":"0123456789abcdef0123456789abcdef","vector_style":"monochrome"}
```

```json
{"channel":"nanobanana","operation":"upscale","source_cache_id":"0123456789abcdef0123456789abcdef","resolution":"8K","upscale_style":"redraw","prompt":"恢复纸张纹理"}
```

成功响应沿用 `{"channel":"…","images":[{"cache_id":"…","download_url":"/api/v1/download/…","size":1234,"content_type":"image/png"}]}`，候选按生成顺序排列。`n` 默认为整数 `1`，普通生图可选 `2` 或 `4`。一组候选全部成功后才返回下载列表，中途失败或断开会清理本批产物。`GET /api/v1/capabilities` 可查询张数、操作和样式。各通道 `enabled` 表示已配置凭证，不保证上游实时可用。Codex 必须在桥接验收后才配置 `CODEX_PROXY_BEARER`。禁用通道提交返回 503 和 `X-CDR-Submission: not-submitted`，不会自动改走另一模型。其他 503 可能来自已提交的上游请求。

`vector_cleanup` 仅走 Nano Banana，要求上传源图并指定 `monochrome` 或 `flat_color`，固定输出 2K。`upscale` 支持 4K 和 8K，缺省分辨率为 4K，默认 `upscale_style` 为 `preserve`。`redraw` 允许重绘材质。源图短边小于 2048 像素时，8K 超分先生成临时 2K 参考图，再转 8K，整条请求有 360 秒上限。

Codex 的一组候选独占单并发，按顺序向本地桥接发送 `n: 1`。单张上限默认 40 秒，相邻请求继续遵守默认 5 秒冷却。默认排队 90 秒，获准执行后整批上限 180 秒。CLIProxyAPI v8.1.20 的生成路由和 JSON 回包已核对源码。 [CLIProxyAPI 生图路由](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.20/sdk/api/handlers/openai/openai_images_handlers.go#L744)

Gemini 默认单并发，`GEMINI_MAX_CONCURRENT` 可以配置为 `1` 或 `2`。同一任务内的候选、拆层及 8K 两级任务均顺序生成。常规任务上限默认 240 秒，包含排队时间。

## 离线测试

```sh
cd gateway-overseas
.venv/bin/python -m pytest tests/ -q
```

测试使用模拟的 Gemini、Vertex 和 Codex 回包。本次接入的真实 Codex 账号及三槽桥接、Gemini 多张和专用样式的实际出图、海外主机并发 8K 的时延和内存峰值仍待实测。
