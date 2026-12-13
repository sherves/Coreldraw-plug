# 出图猫 · 即梦接入 V4.3（2026-12-13）

给 Windows AI：接续 V4.1 和 V4.2。Mac `6bb6cea`，成都常驻执行器 `r2`，隔离联调网关已就绪。Windows 现场 `windows-dev@07bc858` 有未提交修改；按 Windows 侧实际基线开发。**只有受控联调入口开启即梦，普通生产域名继续关闭。** 本文不含凭证，不能作为正式放行依据。

## 接入

1. 约 Mac 侧开启临时 SSH 转发。5090 本机目标是 `127.0.0.1:18443`，仅限本次联调期间。访问 `https://gw.birdiecut.cn:18443`，保持原域名、SNI 和正常证书校验。已经从 5090 验证以下命令应为 401，000 代表转发未就绪：
   ```powershell
   curl.exe --noproxy "*" --resolve gw.birdiecut.cn:18443:127.0.0.1 -sS -o NUL -w "%{http_code}" https://gw.birdiecut.cn:18443/api/v1/capabilities
   ```
2. 仅在隔离 QA 构建使用 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn:18443` 和 `CDR_JIMENG_OSS_HOST=chutumao-jimeng-cd-7f3a92.oss-cn-chengdu.aliyuncs.com`。`workflow.rs` 创建 `direct` 的 `http_builder()` 在 QA 下用 `ClientBuilder::resolve` **仅**将上述编译期网关域名定向 `127.0.0.1:18443`。不修改系统 hosts、代理或证书信任；不要重定向 OSS、海外通道。普通构建禁用这项局部解析覆盖。店员口令使用已有登录流程，禁止写入编译参数和日志。
3. 登录、积分分别 `GET /api/v1/bootstrap`、`GET /api/v1/jimeng/credit`，与现有账户一致。`GET /api/v1/capabilities` 带同一店员鉴权，私有 QA 的 `jimeng.enabled=true`，普通公网 `false`。新旧配置切换、注销、失效或查询失败时清除旧能力。不得用 POST 探活。QA 管理路由 404。

## 界面和状态

- `FrameGenPanel.tsx` 当前将即梦写死为 `pending`；改成根据能力、登录、画幅和用途决定。`generationHint` 的 `domesticOnly` 不应一律阻止已登录且即梦可用的国内任务。`workflow.rs` 普通画幅 `Auto` 仍默认即梦，须同时在 Rust 复核能力。禁止自动改投付费模型。
- `POST /api/v1/jimeng/generate`，仅文生图。`{"prompt":"蓝银色几何底纹，无文字","aspect_ratio":"16:9","n":4}`；1/2/4 张、2K；1:1、4:3、3:4、16:9、9:16、3:2、2:3、21:9。首验用 16:9。账号当前在 QA 强制 Seedream 5.0 Flash，每批最高 0 积分，不能据此推定其他线路或未来价格。保持现有费用确认。
- 成功示例（单张）：`{"image_origin":"oss","image_urls":["<V4签名GET>"],"reference_face_detected":false}`。数量等于请求，顺序即候选顺序。实际 PNG，四张签名响应约 4.5 KB。仅指定桶 `/jobs/` 下有效期不超过 600 秒的链接，整文件 GET、无代理、无重定向、无店员口令，别把链接写进错误、日志或历史。Windows `approved_jimeng_oss` 需补 `/jobs/` 限制。
- HTTP 401、429、`503` 且唯一 `X-CDR-Submission: not-submitted` 为本次明确未提交；422 参数不符。403、其他 5xx、断连、响应损坏和超时保留未知结果。不得自动重提。下载 410 提醒签名失效；需要原单恢复时给 Mac 时间、候选数和脱敏错误，禁止把“重新生成”当成“重试下载”。

## 验收边界

已验证独立的 5090 Rust 下载器，四张蓝银、四张墨绿均 GET 200 且与 Mac 逐张 SHA-256 一致。HTTPS 中断时实测回滚已上传对象，原单恢复无需新生成。正式 UI 未验。请只用自建合成文档，记录候选包和边车版本、网关 POST 次数、GET 成功数、四宫格及放大、挑图置框、单步撤销、2020 另存 v14 / X4 实开。公网禁用必须显示待上线。不要修改生产网关、现有 CDR 稿件或其他 AI 的工作树。
