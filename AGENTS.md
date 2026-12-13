# 项目指令（CDR 印前 AI 伴侣）

接手或继续本项目时，**先读这两份文档再动手**：

1. **`HANDOFF.md`** — 当前状态、已完成工作、待办任务、SSH/密钥接入位置、踩坑经验、Worker swarm 机制、接手第一步。这是最权威的现状交接。
2. **`SPEC.md`** — 产品需求、六大铁律（§2）、网络拓扑（§3）、Phase 1-3 验收标准（§7）。

## 必须遵守的红线

- **六大铁律**（SPEC.md §2）是架构红线，任何改动不得违背：① 客户端代理零落盘/零系统代理入侵；② 海外机零像素解码（256KB 分块写 `/tmp/cdr_cache` + HTTP Range + 30 分钟清理，严禁 Pillow/OpenCV）；③ 海外路由硬锁门店账号回环 `127.0.0.1:8000`；④ 印前计算 100% 在店员 Windows 本地；⑤ CDR 原生对象 + `BeginCommandGroup`/`EndCommandGroup` 单步撤销；⑥ 第三方凭证 100% 服务端驻留。
- **明文密钥/口令严禁写入将进 git 的文件**。只存服务器受保护配置（见 HANDOFF.md §1.3），密钥值仅以结构化总结转交业主。
- **客户端网关 URL 必须可配置**（编译期 `CDR_BOOTSTRAP_URL` 注入），严禁硬编码——支撑日后从 `gw.birdiecut.cn` 换回 `gw.hongtaozhouji.com`。
- **服务器改动前**：复测内存（海外机门槛 250 MiB）、避让存量服务（国内 Caddy/hongtao-mini/frps/RustDesk/tailscaled/sshd；海外 x-ui/sub-hub 严禁触碰）、Caddy 只追加站点块且先 `validate` 再 `reload`。
- **改代码前看文件所有权**（Worker 间严格互斥），改完跑对应模块的 `pytest` 再提交。最近验收记录与测试入口见 `SERVERAI_HANDOFF.md`。
- **回复用户永远用简体中文**（代码/标识符/命令/日志/报错除外）。

## 当前关键状态速览

- 接替 Mac 服务器角色时，读完上述两份文档后看 `SERVERAI_HANDOFF.md`；角色沿用 `ServerAI`，按原 Dropbox 收件箱与版本接续。
- 服务端全部已部署运行：gateway-cn（`127.0.0.1:18000`，公网入口 `gw.birdiecut.cn`）、海外隧道（`cdr-shop-xray`，TCP 10443）、gateway-overseas（`127.0.0.1:8000`，Nano Banana 3 已实测出图）。
- 5090 的 Windows 构建、CorelDRAW 2021 生产主流程、本机受控断流续传和当前 CorelDRAW 2020 另存 v14 后用 X4 打开均已实测通过；生产线路实地闪断待验收（见 HANDOFF.md §3.1）。
- 即梦 V5 已通过成都隔离执行器和私有 OSS 开通 17 款图片模型，RC11 已交付；视频禁止。Nano Banana 3 可用。
- Codex 生产通道关闭，独立订单原型仅模拟。Switcher 额度验证到 V3 已结案，不恢复旧授权或继续独立登录支线。
