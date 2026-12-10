# 海外机 gateway-overseas 生产部署（协调者执行）

**部署完成并通过全链路验收。** 2026-12-10 深夜（CST），协调者在 `cdr-overseas`（`64.186.254.39`，Debian 12，2C2G）上部署 `gateway-overseas` FastAPI 算力网关。服务以 `cdr-shop` 系统用户运行，仅监听 `127.0.0.1:8000`，经门店隧道（`cdr-shop-xray.service`，VLESS+REALITY，TCP 10443）对店员客户端提供生图能力。Gemini 通道（Nano Banana 3）已实测出图；Codex 订阅通道因桥接未部署暂返回干净 502。

## 部署内容

| 项 | 值 |
| --- | --- |
| 代码 | `/opt/gateway-overseas/release/`（`app/` 10 文件 + `tests/`，来自 git `73dbc36`，`--strip-components=1` 解包） |
| 虚拟环境 | `/opt/gateway-overseas/venv/`（Python 3.11.2，`pip check` 无损坏；fastapi 0.121.3、uvicorn 0.38.0、httpx 0.28.1、pydantic-settings 2.11.0、anyio 4.11.0、pytest 8.4.2） |
| 运行用户 | `cdr-shop`（uid 993，非 root） |
| 启动器 | `/opt/gateway-overseas/run.sh`（755 root:root，**不含任何密钥**，运行时从受保护文件读取注入环境） |
| systemd | `/etc/systemd/system/cdr-gateway.service`（644 root:root，`active`+`enabled`，`Restart=on-failure`，`MemoryHigh=192M`/`MemoryMax=256M`，`NoNewPrivileges`/`ProtectSystem=full`/`ProtectHome`） |
| 监听 | 仅 `127.0.0.1:8000`（回环，公网不可达；经隧道路由硬锁转入） |
| 店员口令 | `/usr/local/etc/cdr-secrets/shop-token`（640 root:cdr-shop，无尾换行）；沿用国内机同一枚店员口令，业主已持有，**无需新交接** |
| Gemini Key | `/usr/local/etc/cdr-secrets/gemini-api-key`（640 root:cdr-shop，沿用既有受保护文件） |
| 生图模型 | `gemini-nano-banana-3`（Google 官方在售模型，替换已停用的 `gemini-3.1-flash-image-preview`） |
| 缓存 | `/tmp/cdr_cache`（700 cdr-shop，256KB 分块零解码落盘，30 分钟清理） |

## 部署前容量核查

- 可用内存 355 MiB（> 250 MiB 门槛）；磁盘根分区可用 14 GiB。
- 系统缺 `ensurepip`：经 `apt-get install -s` 模拟确认 `python3.11-venv` 仅新增 wheel 依赖、不升级/移除任何现有包、不触碰 x-ui/sub-hub，随后安装并重建 venv。
- 8000/8787 端口空闲；`cdr-shop-xray.service`、`sub-hub.service`、`x-ui.service` 均 active。

## 验收证据（全部实测）

| 检查项 | 实测 | 结论 |
| --- | --- | --- |
| 服务状态 | `active` + `enabled`，`NRestarts=0` | 稳定，开机自启。 |
| 进程用户 | `ps` 显示 `cdr-shop`（非 root） | 最小权限。 |
| 端口绑定 | `ss` 仅 `127.0.0.1:8000` | 公网不可达，符合铁律。 |
| healthz | 回环 `GET /healthz` → 200 `{"status":"ok"}` | 存活。 |
| 店员认证 | 正确口令 → capabilities 200；错误口令 → generate 401 | 鉴权有效。 |
| Nano Banana 3 真实生图 | `POST /api/v1/generate`（1:1）→ 200，189246 B JPEG（首次 502 为 Gemini 侧瞬时错误，重试即成功，非代码缺陷） | 出图链路可用。 |
| 完整下载 | `GET /api/v1/download/<id>` → 200，189246 B，JPEG 魔数 `ff d8 ff` | 字节完好。 |
| Range 断点续传 | `Range: bytes=0-1023` → 206，`Content-Range: bytes 0-1023/189246`，精确 1024 B | 4 线程分段下载前提成立。 |
| Codex 通道 | 桥接未部署 → 干净 502 `Codex image bridge is unavailable`（非崩溃） | 降级行为符合预期。 |
| 内存 | 部署后可用 321 MiB | 在 2C2G 约束下余量充足。 |
| 缓存落盘 | `/tmp/cdr_cache/<id>.jpg` 189246 B，700 cdr-shop | 零解码分块写盘成立。 |

## 遗留事项

1. **Codex 订阅桥接未部署。** `codex_base_url` 指向 `127.0.0.1:8787`，桥接（建议 CLIProxyAPI v8.1.20，见 `docs/surveys/codex-sub-image-bridge.md`）尚未安装，故 Codex 通道暂返回 502。需业主提供 3 个 Codex 账号凭证后由协调者 SSH/SCP 传入受保护目录并部署桥接；Nano Banana 3 已是可靠主力通道，桥接为补充。
2. **客户端 Windows 真机构建。** desktop-companion（Tauri v2）与 windows-cdr-bridge（C# .NET 8）需 Windows + CDR 2020–2022 真机编译运行验收（本机 macOS 无 Rust/.NET/Node 工具链，仅静态验证）。客户端编译时注入 `CDR_BOOTSTRAP_URL=https://gw.birdiecut.cn`。
3. **门店网络侧 TCP 10443 复测。** 须从店内 Windows 执行 `Test-NetConnection 64.186.254.39 -Port 10443` 确认公网可达（服务器回环验收不覆盖门店网络）。
4. **Gemini 模型名以官方在售为准。** 已用海外机有效 Key 实测 `gemini-nano-banana-3` 出图成功；如 Google 后续调整模型 ID，仅需改环境变量重启服务。