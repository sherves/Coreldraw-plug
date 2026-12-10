# W8 国内机 gateway-cn 生产部署

**国内机部署完成，公网验收未通过。** 2026-12-10 22:04–22:12 CST，`aliyun-ecs`（`8.156.88.87`，Debian 13，x86_64）上的 `gateway-cn.service` 已启用并运行。服务以 `gateway-cn` 账号监听 `127.0.0.1:18000`。Caddy 已签发并加载 `gw.hongtaozhouji.com` 的 Let’s Encrypt 证书，国内机上通过域名访问 HTTPS 返回 200。工作站与海外机的公网 HTTPS 均在握手阶段断开，公网 HTTP 返回阿里云 ICP 备案拦截页。存量服务的前后实测一致。

## 执行与验收证据

国内机命令通过 `ssh -o BatchMode=yes -o ConnectTimeout=10 aliyun-ecs` 执行。海外配置经 `ssh -o BatchMode=yes -o ConnectTimeout=10 cdr-overseas` 只读提取。下表时间均为 CST。

| 步骤 | 命令或操作 | 实测输出 | 结论 |
| --- | --- | --- | --- |
| 1. 前置复查 | `free -m`、`df -h`、`ss -ltnp`、`ss -H -lunp`、`id gateway-cn`、`runuser -u gateway-cn -- test -x /opt/gateway-cn/bin/dreamina-canvas`、`caddy validate --config /etc/caddy/Caddyfile`、对两个 BirdieCut 域名执行 `curl -fsSI` | 内存总量 1746 MiB，可用 1282 MiB。根分区可用 33 GiB。18000 空闲。账号 UID 994、GID 984，CLI 可执行且报告版本 1.5.2。Caddy 2.6.2 配置通过，两个静态站域名均为 HTTP/2 200。 | 部署前基线通过。 |
| 2. 代码与依赖 | `git archive HEAD gateway-cn/app gateway-cn/tests gateway-cn/config.example.json gateway-cn/requirements.txt` 经 SSH 解包到 `/opt/gateway-cn/release`。`python3 -m venv /opt/gateway-cn/venv` 后，以 `PIP_CONFIG_FILE=/dev/null` 在 venv 中执行 `python -m pip install --index-url https://pypi.org/simple/ --only-binary=:all: --no-cache-dir -r /opt/gateway-cn/release/requirements.txt`，再执行 `pip check`、`pip freeze`，服务账号执行 `python -m pytest -q -p no:cacheprovider`。 | 发布归档来自 `171e0ef`，网关代码最后一次提交为 `5a1e0f3`。原默认镜像连接超时，切换到官方 PyPI HTTPS 后安装成功。Python 3.13.5，pip 25.1.1，`No broken requirements found.`，`25 passed in 3.10s`。 | 独立 venv 验证通过，系统 Python 包保持原状。 |
| 3. 生成口令 | 在国内机用 `secrets.token_urlsafe(36)` 生成管理员密码并用 `PasswordHasher().hash()` 生成 Argon2id 哈希。用 `secrets.token_urlsafe(32)` 生成一枚店员口令，配置保存 `hashlib.sha256()` 摘要。 | Argon2id 本地验证成功。店员口令同为 Bootstrap v1 的订阅加密输入，保护文件权限 `0600 root:root`。服务账号无该文件的读取权限。 | 口令已生成并落位。实际加密契约见下文。 |
| 4. 海外客户端参数 | 读取 `/usr/local/etc/cdr-shop/config.json` 的 10443 VLESS 入站，校验门店路由指向 `cdr-shop-loopback`。在海外机调用 `/usr/local/x-ui/bin/xray-linux-amd64 x25519 -i <本机私钥>`，仅提取 `Password (PublicKey)` 的值，通过 SSH 管道向国内机配置程序传送客户端字段。 | 海外单元 `active`，配置 `0600 cdr-shop:cdr-shop`。提取门店 UUID、REALITY 公钥、Short ID、SNI、地址、端口及 flow，设定指纹 `chrome`。目标为 `64.186.254.39:10443`，flow 为 `xtls-rprx-vision`。 | 私钥留在海外机，客户端字段通过网关订阅解析校验。 |
| 5. 生产配置 | 按 `config.example.json` 生成 `/var/lib/gateway-cn/config/config.json`，运行 `GatewayConfig.model_validate` 与 `parse_subscription`，再执行 `stat` 与服务账号可读性检查。用 `dreamina-canvas --profile gateway-cn --region cn --format json --non-interactive auth status` 核对登录态。 | 生产配置 `0600 gateway-cn:gateway-cn`，父目录 `0700 gateway-cn:gateway-cn`，支持应用原子替换。CLI 使用指定绝对路径，`--project-id` 为空，`loggedIn=false`。 | 配置通过，订阅可解析，即梦暂缓启用。 |
| 6. systemd | `systemd-analyze verify /etc/systemd/system/gateway-cn.service`、`systemctl daemon-reload`、`systemctl enable --now gateway-cn.service`、`systemctl show gateway-cn`、`ss -H -ltnp '( sport = :18000 )'` | `active`、`enabled`、`running`。PID 64540，用户和组均为 `gateway-cn`，`HOME=/var/lib/gateway-cn`。Uvicorn 单进程，仅监听 `127.0.0.1:18000`。22:12 复核 `NRestarts=0`。 | 服务及开机启用通过。 |
| 7. Caddy 与证书 | 先验证候选配置，再追加 `/etc/caddy/Caddyfile` 的 `gw.hongtaozhouji.com` 独立站点块，执行 `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile`、`systemctl reload caddy`。通过 `journalctl -u caddy`、`openssl s_client -verify_hostname` 与 `openssl x509` 核对证书。 | 22:10:04 重载成功，PID 43225。HTTP-01 收到公网 403，Caddy 随后通过 TLS-ALPN-01 签发生产证书，约 14 秒后加载。签发者 Let’s Encrypt YE1，SAN 为 `gw.hongtaozhouji.com`，有效期至 2027-03-10 13:11:45 UTC。源站 TLS 1.3，`Verification: OK`。 | 自动 HTTPS 和反代源站通过。 |
| 8a. 回环验收 | `curl -sS http://127.0.0.1:18000/api/v1/bootstrap`，再用受保护的店员口令发送带认证请求并解密。使用有效管理员密码向订阅配置端点发送不可用的测试订阅。 | 缺口令返回 401。店员认证返回 200，载荷 407 B、JSON 421 B，解密字段与海外门店配置一致。管理员端点缺口令返回 401，有效密码进入业务校验并返回预期的 422，生产配置未被该测试写入。 | 网关引导、认证和 AES-256-GCM 解密通过。 |
| 8b. 源站反代与即梦 | 在国内机执行 `curl -sSI https://gw.hongtaozhouji.com/`，经域名 HTTPS 请求 Bootstrap 和即梦两个 API。 | `HEAD /` 与 `GET /` 均为 200，根路径通过反代探测回环 Bootstrap。未认证 Bootstrap 为 401，店员认证 Bootstrap 为 200 且可解密。持有效店员口令调用 `POST /api/v1/jimeng/generate`、`GET /api/v1/jimeng/credit` 均返回 503 和 `即梦通道待授权`。 | 源站反代和即梦待授权行为通过。 |
| 8c. 公网验收 | 工作站轮询 `curl -sSI https://gw.hongtaozhouji.com/`，另以 `--resolve` 固定公网地址，并从海外机执行同一 HTTPS 请求。对公网 HTTP 执行 `curl -sSI` 及 `curl -sS`，用 Google DoH 核对 A 记录。 | A 记录为 `8.156.88.87`。两处公网出口 HTTPS 均握手失败，海外机报告 TCP reset。HTTP 返回 `403 Forbidden`、`Server: Beaver`，页面标题为 `Non-compliance ICP Filing`，页面指向阿里云备案拦截说明。 | 公网 HTTPS 未验收。业主需核对网站备案及阿里云接入状态。 |
| 8d. 存量回归 | 对比归一化的 `ss -H -ltnp`、`ss -H -lunp`、`systemctl show` 和两个站点 `curl -fsSI`、`openssl x509 -fingerprint -sha256`。 | 仅新增回环 TCP 18000。两个 BirdieCut 域名的重载前后检查均返回 200，跨重载窗口每个域名的 12 次采样也均为 200。两个域名各自的证书指纹、HSTS、ETag、Last-Modified 和页面长度前后一致。 | 存量业务回归通过。 |
| 9. 交接与补验 | `stat` 核对凭证保护位置，分别验证管理员密码和店员口令，将明文交接从报告中剔除。 | 本报告记录存放位置、交接方式和公网阻塞证据。 | 业主收讫与公网补验待确认。 |

虚拟环境的直接依赖为 `fastapi 0.115.12`、`uvicorn 0.34.2`、`argon2-cffi 23.1.0`、`httpx 0.28.1`、`pydantic 2.11.4`、`pydantic-settings 2.9.1`、`anyio 4.9.0`、`cryptography 50.0.2`、`PyYAML 6.0.4`、`pytest 8.3.5`。

## 部署前后对比

`systemctl show` 对比涵盖 `ActiveState`、`MainPID`、`NRestarts`、主进程启动及进入 active 的单调时间。基线与重载后采样一致。Caddy 原配置前 416 字节前后 SHA-256 均为 `6356d73fdba5514499edc607d9ff60c98f62462b29be96bb764bc81eaa2f754b`，覆盖 BirdieCut 站点块及 HSTS 配置。工作站同时验证了两个 BirdieCut 公网证书的指纹。

| 对象 | 部署前 | 部署后 |
| --- | --- | --- |
| gateway-cn | 18000 空闲，无服务单元 | `127.0.0.1:18000`，PID 64540，`active`、`enabled`。国内机网卡地址访问 18000 被拒，海外机访问公网 18000 超时。 |
| Caddy | PID 43225，TCP 80/443、`127.0.0.1:2019`，UDP 443 | 同一 PID、启动时间和端口，追加新域名后只执行 reload。 |
| hongtao-mini | PID 43704，`127.0.0.1:8100` | 同一 PID、启动时间和端口。 |
| frps | PID 33034，TCP 7000 | 同一 PID、启动时间和端口。`frps-ratelimit` 仍为 `active`。 |
| RustDesk | hbbs PID 45326，TCP 21115/21116/21118、UDP 21116/34737。hbbr PID 45327，TCP 21117/21119。 | 同一 PID、启动时间和端口。`rustdesk-guard` 仍为 `active`。 |
| tailscaled | PID 27913，Tailscale IPv4/IPv6 TCP 40410/64325，UDP 41641 | 同一 PID、启动时间和端口。 |
| systemd-resolved | PID 331，TCP/UDP 回环 53，IPv4/IPv6 TCP/UDP 5355 | 同一 PID、启动时间和端口。 |
| sshd | PID 915，IPv4/IPv6 TCP 22 | 同一 PID、启动时间和端口。 |
| 服务器资源 | 可用内存 1282 MiB，根分区已用 5.0 GiB、可用 33 GiB | 22:12 可用内存 1252 MiB，根分区已用 5.1 GiB、可用 33 GiB，Swap 已用仍为 0 MiB。 |

## 凭证交接

- 管理员密码的 Argon2id 哈希和店员口令的 SHA-256 摘要位于 `/var/lib/gateway-cn/config/config.json`。管理员明文仅由协调者通过受保护渠道转交业主，店员口令按授权范围交付。业主收讫待确认。
- Bootstrap v1 用店员口令的 ASCII 字节作为 PBKDF2-HMAC-SHA256 输入，以每次请求的随机盐和 600,000 次迭代派生 AES-256-GCM 密钥。配置中的口令摘要用于授权校验，对应的 256 位随机口令同时是订阅加密主密钥输入，保管在 `/etc/cdr/gateway-cn-secrets`（`0600 root:root`）。当前代码没有独立主密钥或密钥文件引用字段。交付同一枚店员口令即可完成客户端认证和解密。 [Bootstrap v1 契约](../../gateway-cn/README.md#bootstrap-载荷-v1)

## 遗留事项

1. **公网验收。** 业主在阿里云 ICP 备案控制台核对 `hongtaozhouji.com` 的网站备案和阿里云接入状态，按控制台提示补办或提交核查。解除拦截后，从公网复测 `curl -fsSI https://gw.hongtaozhouji.com/`、证书主机名校验以及带认证的 Bootstrap。网关和 Caddy 配置已保留，以便补验。 [阿里云网站备案阻断排查](https://help.aliyun.com/zh/icp-filing/basic-icp-service/web-site-for-the-record-to-block-1)
2. **即梦授权和画布。** 账号持有人准备扫码后，以 `gateway-cn` 系统账号、`HOME=/var/lib/gateway-cn`、`--profile gateway-cn --region cn` 执行 `auth login --no-browser`。私下传递本次授权 URL，持有人扫码确认后，在同一环境用 `auth wait` 和 `auth account` 核对登录，再补录专用画布 UUID。启用前验证当前 CLI 的积分查询、单张生图和国内 CDN 直链交付。现有应用的积分调用使用 `user_credit`，生图调用预期一次 CLI 执行返回直链，当前 CLI 的公开画布命令需要单独验证这两条契约。 [扫码步骤](domestic-cli-install.md#下一步--用户扫码和一次真实生图验证) · [CLI 命令和输出字段](../surveys/dreamina-cli.md)
3. **门店客户端实测。** 工作站测得公网 TCP 10443 可达，生产 Bootstrap 解密字段与海外门店入站一致。公网网关解除拦截后，从门店 Windows 客户端使用本次口令拉取订阅，建立 VLESS + REALITY 连接，并访问海外应用的回环目标。 [海外隧道验收](overseas-tunnel-acceptance.md)

## 补充验收（协调者实测，2026-12-10 晚）

即梦授权、画布补录与积分路径已闭环；即梦生图入口按铁律暂关。证据如下。

| 项 | 实测 | 结论 |
| --- | --- | --- |
| 扫码授权 | `auth wait` 返回 `status=logged_in`，会话有效期至 2026-12-11 04:19（CST）。 | 登录态就绪。 |
| 账号核验 | `auth account`：用户 8188069304745，可用积分 8653，VIP `maestro`（至 2027-04-15）。 | 账号与积分正常。 |
| 专用画布 | 新建画布「门店印前专用」，UUID 已补录至服务器生产配置 `/var/lib/gateway-cn/config/config.json` 的 `--project-id`（不写入本文件）。 | 画布绑定完成。 |
| 真实生图 | `node create image --run --wait` 成功（state=succeeded，2048×2048 PNG，8.7 MB，`creditsAmount=0`，VIP Flash 模型零积分）。 | 生图链路可用且免费。 |
| CDN 直链 | CLI 1.5.2 公开契约无 URL 字段：`node create`/`node show`/`resource get`/`resource download` 输出均无图片直链；`resource download` 仅落地文件（违反零图片字节铁律）。 | **即梦生图入口 Phase 1 暂关**；客户端生图改走海外 Nano Banana 3（Gemini Key 已存海外机并验证有效）。待即梦 CLI 更新提供直链后，仅需改配置即可重开。 |
| 积分路径修复 | 原 `user_credit` 子命令在 1.5.2 不存在（必败）。已改为可配置 `dreamina_credit_args`（生产填 `auth account`）并补 `available_credits` 键；pytest 27/27、smoke 通过，已部署。 | `GET /api/v1/jimeng/credit` 实测返回 `{"remaining_credit":8653}`。 |
| generate 端点 | 持店员口令调用，CLI 完整执行约 18 秒后无直链，返回干净 `502 {"detail":"Dreamina generation unavailable"}`（非 500 崩溃）。 | 入口暂关行为符合预期。 |

代码修复提交：`59c1afd`（gateway-cn 积分路径 + 即梦入口暂关说明）。

## 域名切换补验（协调者实测，2026-12-10 深夜）

公网入口由待过审的 `gw.hongtaozhouji.com` 切换为已备案的 `gw.birdiecut.cn`（子域名自动被主域名备案+接入覆盖，阿里云 ICP 不拦截）。切换全程仅追加 Caddy 站点块并 `reload`，静态站与既有配置零扰动。

| 项 | 实测 | 结论 |
| --- | --- | --- |
| DNS | 业主在阿里云 DNS 控制台添加 `gw` A 记录 → `8.156.88.87`；DoH 复核 `Status=0`、解析一致。 | 解析生效。 |
| Caddy 变更 | 本地 `printf` 精确生成 `gw.birdiecut.cn` 站点块（与 `gw.hongtaozhouji.com` 同构，反代 `127.0.0.1:18000`），base64 经 SSH 追加；`caddy validate` 通过（`Valid configuration`）后 `systemctl reload caddy`，非 restart。备份留存于 `/etc/caddy/Caddyfile.bak.pre-gwbc`。 | 变更原子、可回滚。 |
| 存量回归 | `birdiecut.cn` 与 `www.birdiecut.cn` 切换前后均 HTTP/2 200、`server: Caddy`、证书指纹一致。 | 静态站零扰动。 |
| 证书 | Caddy 经 TLS-ALPN-01 为 `gw.birdiecut.cn` 签发 Let's Encrypt 生产证书（22:45:56 加载）。 | 自动 HTTPS 就绪。 |
| 公网 HTTPS | `https://gw.birdiecut.cn/` 返回 HTTP/2 200、`server: Caddy`（非 `Beaver`，ICP 未拦截）、body `{"status":"ok"}`。 | 公网入口打通，无 ICP 阻断。 |
| Bootstrap 认证 | 持店员口令 `Authorization: Bearer …` 返回 200、payload 421 B（<2 KB，AES-256-GCM `AQ` 前缀）；错误口令与无口令均 401。 | 认证与加密订阅下发正常。 |
| 旧域名 | `gw.hongtaozhouji.com` 站点块保留不动，待 `.com` 过审后客户端改一处配置即切回，服务器零改动。 | 回退路径就绪。 |

客户端网关 URL 未硬编码：desktop-companion 以编译期 `CDR_BOOTSTRAP_URL` 注入默认值，管理员面板可会话级覆盖（见 `desktop-companion/README.md`）。生产构建应注入 `https://gw.birdiecut.cn`。
