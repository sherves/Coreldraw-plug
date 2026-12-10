# W4 国内机只读核查报告

核查日期为 2026-12-10，远端首批采样时间为 21:29:50 CST，目标为 `aliyun-ecs`（`root@8.156.88.87:22`）。**核查完成率 9/9。** 第 1–7、9 项已取得远端实测结果，第 8 项已基于实测完成部署评估。完成率按核查项目计算。Dreamina 登录态、网关域名与证书归属、公网出方向剩余带宽仍待确认。

实测为 Debian 13.7、2 个可用逻辑 CPU、总内存 1746 MiB。SPEC 给出的约 2 核 2 GB 和公网出方向剩余带宽约 1.5 Mbps 是容量规划基线。 [SPEC.md §1](../../SPEC.md#1-门店真实硬件软件与网络环境基线)

## 连接实测

| 核查命令 | 真实输出摘要 | 结论 |
| --- | --- | --- |
| `ssh -G aliyun-ecs`（本地解析） | `hostname 8.156.88.87`、`user root`、`port 22`、`identityfile ~/.ssh/aliyun_ecs_ed25519` | 别名解析与提供的接入参数一致。 |
| `ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ControlMaster=no -o ControlPath=none aliyun-ecs …` | 5 批连接均成功并返回远端输出。首批 `date -Is` 返回 `2026-12-10T21:29:50+08:00`，各命令的实际结果见下表。 | 使用本地已信任的主机密钥完成身份校验，批处理认证可用。 |
| `find gateway-cn -maxdepth 2`（本地，跳过 `gateway-cn/app`） | 顶层列出 `requirements.txt`、`config.example.json` 和 `.gitignore`，另有本地 `.venv/pyvenv.cfg`。 | 网关依赖清单和配置示例已存在。部署时以最终交付的入口和服务配置为准。 |

## 核查命令、输出与结论

| 核查命令（按项目） | 真实输出摘要 | 结论 |
| --- | --- | --- |
| 1. `cat /etc/os-release` | `PRETTY_NAME="Debian GNU/Linux 13 (trixie)"`，`DEBIAN_VERSION_FULL=13.7`。 | 确认为 Debian 13.7。 |
| 1. `uname -a` | `Linux iZ2vchxdqypih8tgga2q59Z 6.12.113+deb13-amd64 #1 SMP PREEMPT_DYNAMIC Debian 6.12.113-1 (2026-10-15) x86_64 GNU/Linux`。 | 内核为 6.12.113，架构为 x86_64。 |
| 1. `nproc` | `2`。 | 当前有 2 个可用逻辑 CPU。 |
| 1. `free -m` | 内存总量 1746、已用 451、空闲 128、共享 2、缓存 1332、可用 1295 MiB。交换空间 2047 MiB，已用 0。 | 采样时可用内存约 1.26 GiB。 |
| 1. `df -h` | 根分区 `/dev/vda3` 共 40G、已用 5.0G、可用 33G、使用率 14%。`/boot/efi` 可用 180M，`/tmp` 为 874M 的 tmpfs。未列出独立 `/opt` 挂载。 | 候选部署目录 `/opt/gateway-cn` 可使用根分区空间。 |
| 2. `ss -tlnp` | Caddy 监听 `*:80`、`*:443`、`127.0.0.1:2019`。Uvicorn 监听 `127.0.0.1:8100`。FRP 监听 `*:7000`，RustDesk 的 `hbbs` 监听 `*:21115/21116/21118`、`hbbr` 监听 `*:21117/21119`。SSH 监听 IPv4 和 IPv6 的 22。另有 systemd-resolved 的 53/5355 和 Tailscale 接口上的 40410/64325。 | Web 端口、现有回环 API 端口和远程接入业务端口均需保留。 |
| 2. `systemctl list-units --type=service --state=running --no-pager` | 共 19 个运行单元，含 `caddy`、`hongtao-mini`（WeChat MiniProgram API）、`frps`、`rustdesk-hbbs`、`rustdesk-hbbr`、`tailscaled`、`ssh`、`aliyun`、`chrony`。 | 已有静态站点、小程序 API 和远程接入服务。 |
| 3. 分别运行 `command -v nginx`、`command -v caddy`、`command -v traefik` | Caddy 为 `/usr/bin/caddy`。另两项无输出，均退出 127。 | 可复用已安装的 Caddy 提供 HTTPS 和反代。 |
| 3. `systemctl status --no-pager --lines=0 nginx.service caddy.service traefik.service`，`systemctl show` 查询 Caddy 的启动参数及账号 | Caddy 为 `enabled`、`active (running)`，PID 43225。单元为 `/usr/lib/systemd/system/caddy.service`，以 `caddy:caddy` 运行，使用 `/etc/caddy/Caddyfile`。Nginx 和 Traefik 均报 `Unit … could not be found`，合并查询退出 4。 | 已确认实际入口的单元、配置路径和运行身份。 |
| 3. `ss -tlnp '( sport = :80 or sport = :443 )'`，另查 18000 | 80 和 443 均由 PID 43225 的 Caddy 监听。包含 18000 的查询无该端口监听行。 | 保留 Caddy 统一入口，新增 FastAPI 可选用 `127.0.0.1:18000`。 |
| 3. `find` 配置目录，`grep -En` 提取 Caddyfile 站点与指令，`stat` 并解析 Caddy 自动保存配置 | `/etc/nginx`、`/etc/traefik` 均无目录。`/etc/caddy` 有 `Caddyfile` 和 `Caddyfile.bak.20261206211609`。首次过滤无匹配（退出 1），扩大到支持逗号分隔域名后提取到 `birdiecut.cn, www.birdiecut.cn`、`root * /var/www/birdiecut` 和 `file_server`，无 `reverse_proxy`、显式 `tls` 或 `import`。两份配置文件最后修改于 12-08 21:44 CST，自动保存配置 `srv0` 显示 `:443`、上述两个域名和 `file_server`。 | 当前配置为静态站点。新增网关域名应使用独立站点块，保留现有域名及站点根目录。 |
| 3. `getent passwd caddy`、`find` 证书目录、`openssl x509 -noout -subject -issuer -dates -ext subjectAltName` | Caddy 家目录为 `/var/lib/caddy`。找到两张 Let's Encrypt 证书，分别仅覆盖 `birdiecut.cn` 和 `www.birdiecut.cn`，到期均为 `2027-03-08 12:45:51 UTC`。路径见下方。未发现 `/etc/letsencrypt/live` 或 `/etc/ssl/localcerts`。 | Caddy 已有 ACME 证书。新域名需确认管理权，由 Caddy 为新域名签发并续期。 |
| 4. `python3 --version`，`command -v python3.12`，`apt-cache` 禁用磁盘缓存后查询 Python 包 | 系统默认 `Python 3.13.5`。`python3.12` 在 PATH 中无输出（退出 127）。本机 APT 索引只列出 `python3-venv` 已装及候选均为 `3.13.5-1`，无 `python3.12` 或 `python3.12-venv` 条目。 | SPEC 的 Python 3.12 尚无可用来源。需要补齐 3.12 或明确验证并批准 3.13。 |
| 4. `PYTHONDONTWRITEBYTECODE=1 pip3 --version` | `pip 25.1.1 from /usr/lib/python3/dist-packages/pip (python 3.13)`。 | 系统 Python 3.13 的 pip 可调用。 |
| 4. `python3 -B -m venv --help` | 正常输出 `usage: venv … ENV_DIR` 和 `Creates virtual Python environments`，退出 0。 | 3.13 的 venv 模块可加载。虚拟环境创建和依赖安装留待部署验收。 |
| 5. `command -v dreamina` | 无输出，退出 127。条件性版本查询和积分查询无可调用的 CLI。 | root 当前 PATH 中未发现 Dreamina CLI，版本和账户积分未核实。 |
| 5. 检查 `$HOME/.dreamina` 和 `${XDG_CONFIG_HOME:-$HOME/.config}/dreamina`，`getent passwd gateway-cn` | 返回 `absent /root/.dreamina` 和 `absent /root/.config/dreamina`。账号查询无输出，退出 2。 | root 的常见路径无配置，候选专用账号不存在。实际服务账号及登录态待确认。 |
| 6. 清华 HTTPS 探测，见下方第一条 `curl` | `http=200 dns=0.839397 tcp=0.877389 tls=0.921445 ttfb=0.996432 total=1.054989`，退出 0，时间单位为秒。 | 国内 HTTPS 出站成功。本次约 0.996 秒收到首字节，总时长约 1.055 秒。 |
| 6. 分别运行 `command -v tailscale`、`command -v wg` | Tailscale 为 `/usr/bin/tailscale`，`tailscaled.service` 正在运行。`wg` 无输出，退出 127。 | 已有 Tailscale 接入。当前 PATH 中无 WireGuard 管理命令。 |
| 6. `ufw status` | `sh: 5: ufw: not found`，退出 127。 | UFW 状态无法查询，现场规则以 iptables/nftables 输出为准。 |
| 6. `iptables -L -n` | IPv4 的 INPUT、FORWARD、OUTPUT 默认均为 `ACCEPT`。INPUT、FORWARD 调用 Tailscale 链，含 UDP 41641 放行和部分 `100.64.0.0/10` 源流量丢弃规则。 | 默认策略允许流量，仍需结合专用规则和云侧防火墙判断访问范围。 |
| 6. `nft list ruleset` | 退出 0，列出 iptables-nft 管理的 IPv4/IPv6 Tailscale 规则，伴有 `XT target MASQUERADE not found` 提示。另有 `inet frps_ratelimit` 对 7000/TCP 的新连接限速，以及 `inet rustdesk_guard` 对非回环、非 Tailscale 的 21118/21119 TCP 流量执行丢弃。 | 现网有 FRP 和 RustDesk 专用保护规则。云防火墙及门店到新域名的实际可达性待确认。 |
| 7. 中科大镜像范围下载，见下方第二条 `curl` | `http=206 bytes=1048576 seconds=0.366206 bytes_per_second=2863350`，退出 0。 | 国内机接收约 22.91 Mbps。SPEC 的公网出方向剩余 1.5 Mbps 仍需外部测点或云监控核实。 |
| 8. 综合第 1–7 项，并核对本地 `gateway-cn/requirements.txt`、`config.example.json` | 当前 2 核、可用内存 1295 MiB、根分区可用 33G。80/443 已由 Caddy 接管，18000 未见监听。仓库依赖清单列有 FastAPI 和 Uvicorn；现场只有 Python 3.13 已验证，Dreamina 和专用账号有缺口。 | 可用现有 Caddy 加独立 HTTPS 域名、FastAPI 监听回环的方案接入。部署前待补齐项及命令见就绪度表。 |
| 9. `dpkg-query -W fail2ban unattended-upgrades` | 两包均报 `dpkg-query: no packages found matching …`，退出 1。 | Fail2ban 和 unattended-upgrades 未安装。 |
| 9. 对 `fail2ban.service`、`unattended-upgrades.service`、`apt-daily-upgrade.timer` 分别查询 `systemctl is-active`、`systemctl is-enabled`，并查定时器 | 两服务为 `inactive`、`not-found`，查询退出 4。定时器为 `active`、`enabled`，列表显示上次于 12-10 06:36:15 CST 触发。 | APT 定时器已启用，unattended-upgrades 软件包和服务仍缺失。 |
| 9. `apt-config dump` 筛选 `APT::Periodic` 和 `Unattended-Upgrade` 的软件源字段 | 无匹配输出，筛选退出 1。 | 本次未获取周期更新开关或允许来源的有效配置，自动安全升级未得到验证。 |
| 9. `sshd -T` 并筛选认证项，检查 `Include`、`Match` 后用 `sshd -T -C` 复核当前 root 连接 | `permitrootlogin yes`、`pubkeyauthentication yes`、`passwordauthentication no`、`kbdinteractiveauthentication no`。主配置包含 `sshd_config.d/*.conf`，`tplusbackup.conf` 有 `Match User tplusbackup`。按当前 root 的连接地址和监听端口复核，四值一致。 | 当前配置允许 root 登录且公钥认证可用，密码和键盘交互认证关闭。 |

### Web 配置与证书

`caddy.service` 的启动配置为 `/etc/caddy/Caddyfile`。已读取 `/var/lib/caddy/.config/caddy/autosave.json` 中的监听、站点和处理器字段，静态站点配置与 Caddyfile 一致。现有证书文件均在 `/var/lib/caddy/.local/share/caddy/certificates/acme-v02.api.letsencrypt.org-directory/` 下。

- `birdiecut.cn/birdiecut.cn.crt`，签发者 Let's Encrypt YE1，SAN 为 `birdiecut.cn`。
- `www.birdiecut.cn/www.birdiecut.cn.crt`，签发者 Let's Encrypt YE2，SAN 为 `www.birdiecut.cn`。

两个目录均有对应的 `.key` 和 `.json` 文件，核查仅列出路径，并用 `openssl x509` 读取公开证书元数据。

### 即梦配置目录

以 SSH 的 root 身份检查常见目录，两个路径均不存在。

```sh
for dir in "$HOME/.dreamina" "${XDG_CONFIG_HOME:-$HOME/.config}/dreamina"; do
  if test -d "$dir"; then ls -ld "$dir"; else printf 'absent %s\n' "$dir"; fi
done
```

本轮 `command -v dreamina` 未找到可执行文件，因此登录态和积分无实测。部署时由账号所有人在最终服务账号下完成授权，再按届时确认的 CLI 版本和行为验收 `dreamina user_credit`。

### 延迟与带宽

两条探测均从国内机执行。`-q` 禁止读取本机 curl 启动配置。

```sh
curl -q -sS -o /dev/null --max-time 10 \
  -w 'http=%{http_code} dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}\n' \
  https://www.tsinghua.edu.cn/

curl -q -sS --fail -o /dev/null --max-time 15 --range 0-1048575 --max-filesize 1048576 \
  -w 'http=%{http_code} bytes=%{size_download} seconds=%{time_total} bytes_per_second=%{speed_download}\n' \
  https://mirrors.ustc.edu.cn/debian/dists/stable/main/binary-amd64/Packages.xz
```

中科大镜像返回 HTTP 206，实际接收 1 MiB。`2,863,350 B/s × 8 ÷ 1,000,000 = 22.9068 Mbps`，为国内机的单次**接收速率**。SPEC 的 **1.5 Mbps（约 187,500 B/s）** 指有存量业务时国内机的**公网出方向剩余带宽**，本轮没有该方向的样本。可由门店或另一外部测点直连源站，读取经授权的现有非图片静态小文件，确认绕过 CDN 和中间缓存并记录同时段存量负载。也可由用户提供云监控出方向流量和带宽上限。容量规划暂沿用 SPEC 的 1.5 Mbps、加密订阅小于 2 KB 及即梦只返回图片 CDN 链接的约束。 [SPEC.md §1–3](../../SPEC.md)

## gateway-cn 就绪度与补齐建议

- **已就绪**。SSH 可用，采样时有 1295 MiB 可用内存及 33G 根分区空间。Caddy 已接管 80/443 并管理存量证书，候选回环端口 18000 空闲。仓库已有依赖清单和配置示例。
- **缺失**。SPEC 规定的 Python 3.12 尚未找到可用解释器或本机 APT 候选。候选专用账号 `gateway-cn` 不存在，root 的 PATH 未找到 Dreamina。新 HTTPS 域名及其证书、服务账号的 Dreamina 授权、门店到新域名的可达性仍待落实。

下表是后续获准部署时的命令级建议。本轮执行范围为前述只读核查。示例使用 `/opt/gateway-cn`、`gateway-cn` 服务账号和 `127.0.0.1:18000`。

| 前置条件或缺项 | 命令级补齐与验收建议 |
| --- | --- |
| 端口与存量业务 | 用 `ss -tlnp '( sport = :80 or sport = :443 or sport = :8100 or sport = :18000 )'` 复核。保留 Caddy、静态站点和 `127.0.0.1:8100`，存量 FRP、RustDesk 与 Tailscale 保持现有端口和规则。仅在现有 Caddy 增设独立域名站点，FastAPI 只监听回环。若 18000 在上线前被占用，选择其他空闲回环端口并同步两处配置。 |
| Python 与依赖 | 需满足 SPEC 时，采用经项目批准的 Python 3.12 安装来源。用 `python3.12 --version`、`python3.12 -B -m venv --help` 校验，并执行 `python3.12 -m venv /opt/gateway-cn/.venv`。若批准验证本机 3.13，可用 `python3 -m venv /opt/gateway-cn/.venv`，在交付环境验证依赖和应用测试后决定是否采用。虚拟环境内执行 `/opt/gateway-cn/.venv/bin/python -m pip install -r /opt/gateway-cn/requirements.txt` 和 `/opt/gateway-cn/.venv/bin/python -m pip check`。 |
| 服务身份、CLI 和回环后端 | 确定使用专用账号后，以 `useradd --system --user-group --create-home --home-dir /var/lib/gateway-cn --shell /usr/sbin/nologin gateway-cn` 创建。使用获准来源安装 Dreamina 到该账号可执行的绝对路径，由账号所有者完成授权。用 `sudo -u gateway-cn -H "$dreamina_bin" --version` 验证 CLI 可执行。按最终交付确认 ASGI 入口，示例启动命令为 `/opt/gateway-cn/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18000`。对正式单元先用 `systemd-analyze verify /etc/systemd/system/gateway-cn.service` 验证，再用 `systemctl daemon-reload` 和 `systemctl enable --now gateway-cn.service` 启动，最后用 `ss -tlnp '( sport = :18000 )'` 核对绑定地址。 |
| HTTPS 域名与证书 | 从管理端用 `dig +short A "$domain"` 和 `dig +short AAAA "$domain"` 核对解析，并确认域名归属、云防火墙和 ACME 验证路径。为选定域名新增 Caddy 站点，由现有 Caddy ACME 流程签发和续期。 |
| 反代接入与验收 | 在新增站点块内设置 `reverse_proxy 127.0.0.1:18000`，用 `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` 校验，再执行 `systemctl reload caddy`。用 `curl -sS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:18000$check_path"` 校验后端，再从门店请求 `https://$domain$check_path`，按交付件核对预期状态。同时复测 `birdiecut.cn` 和 `www.birdiecut.cn`。 |

## 未核实、需用户确认

1. **网关域名与 HTTPS 接入**。确认可用域名、DNS 管理者、云防火墙配置权限、Caddy 站点变更及证书续期负责人，约定存量站点回归验证窗口。
2. **Python 版本**。确认按 SPEC 补齐 Python 3.12 的安装来源，或同意在验证依赖和应用后采用宿主机 Python 3.13。
3. **Dreamina 登录态**。确认网关服务账号、CLI 来源、即梦会员账号和授权负责人，由该账号核验登录态。
4. **公网出方向带宽**。确认外部测点、已获准使用的源站文件及测试时段，或提供同一时段的云监控出方向数据和带宽上限，以核实 SPEC 的 1.5 Mbps。
