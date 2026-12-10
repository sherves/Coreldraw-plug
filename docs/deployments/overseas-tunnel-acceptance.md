# W6 海外机门店隧道部署与验收

**结论：通过。** 2026-12-10 13:51–13:56 UTC，在 `cdr-overseas`（`64.186.254.39`）完成部署和服务器侧验收。门店单元 `cdr-shop-xray.service` 已启用并运行，Mac 实测公网 TCP 10443 可达、TCP 8000 不可达。店内网络仍须复测。

## 执行证据

服务器命令通过 `ssh -o BatchMode=yes -o ConnectTimeout=10 cdr-overseas` 执行。端口检测时间均为 UTC。

| 步骤 | 命令 | 实测输出摘要 | 结论 |
| --- | --- | --- | --- |
| 1. 前置复查 | `free -m`、`nproc`、`ss -H -ltnp '( sport = :443 or sport = :8000 or sport = :10443 )'`、`/usr/local/x-ui/bin/xray-linux-amd64 version` | 13:51:42 可用 361 MiB，总计 958 MiB，`nproc` 为 1。个人 Xray PID 1752785 监听 `*:443`。8000、10443 空闲。Debian 12.15，Xray 26.6.22（`b99c3e5`）。 | 超过 250 MiB 门槛，端口可用。 |
| 2. REALITY 目标 | 只读解析 `/proc/1752785/cmdline`、`/proc/1752785/cwd` 和进程实际加载的 `/usr/local/x-ui/bin/config.json` | 工作目录为 `/usr/local/x-ui`。现用 443 REALITY 入站的目标为 `learn.microsoft.com:443`，`serverNames` 为 `["learn.microsoft.com"]`。 | 沿用个人入站的现用目标和 SNI，生成独立门店凭证。 |
| 3. 传送工具包 | `mkdir -m 0700 /tmp/cdr-deploy`、`scp`、`chmod +x deploy/*.sh`、`find`、`stat` | `deploy/` 收到说明列出的 7 个文件，4 个 shell 脚本均为 `755 root:root`。原样传送 `proxy-routing-templates/xray-shop.json`，供渲染与安装校验。 | 部署包及模板的相对路径与部署说明一致。 |
| 4. 凭证与配置 | `bash deploy/gen_credentials.sh --xray /usr/local/x-ui/bin/xray-linux-amd64 --target learn.microsoft.com:443 --server-name learn.microsoft.com`，再运行 `python3 deploy/render_config.py --credentials work/credentials.json --template proxy-routing-templates/xray-shop.json --out work/config.json` 和 `stat` | `work/credentials.json`、`work/config.json` 均为 `600 root:root`。 | 凭证与门店配置已生成。 |
| 5. 临时隧道 | `bash deploy/verify_tunnel.sh --xray /usr/local/x-ui/bin/xray-linux-amd64 --config work/config.json --credentials work/credentials.json --personal-config /usr/local/x-ui/bin/config.json` | 退出 **0**。门店和个人配置均通过 `xray run -test`。探针仅监听 `127.0.0.1:8000`。有效凭证返回 HTTP 200 和健康 JSON。TCP `1.1.1.1:8000`、TCP `127.0.0.1:9999` 和 UDP `127.0.0.1:8000` 命中 `blackhole`，错误 UUID 被拒。脚本清理后 `ss` 只显示个人 443 PID 1752785。 | 临时隧道及隔离策略通过。 |
| 6. 常驻安装与幂等 | `bash deploy/install_shop_instance.sh --config work/config.json --xray /usr/local/x-ui/bin/xray-linux-amd64`；修复后，用同一配置连续运行两次，再用 `systemctl`、`ps`、`stat`、`cmp` 和 `ss` 核对 | 原脚本退出 1 并回滚。修复后两次退出均为 **0**，`enabled`、`active`，PID 1787010 和单调启动时间均一致。进程以 `cdr-shop:cdr-shop` 运行，监听 `*:10443`。安装配置 `/usr/local/etc/cdr-shop/config.json` 与验收配置一致，权限 `600 cdr-shop:cdr-shop`。第二次执行期间出现磁盘单元状态提示，随后只读检查为 `NeedDaemonReload=no`。 | 常驻安装及重复执行验证通过。 |
| 7a. 常驻实例端到端 | `python3 deploy/healthcheck_server.py --host 127.0.0.1 --port 8000`；使用 `xray run -config stdin:` 临时启动有效和错误 UUID 客户端，连接 `127.0.0.1:10443`；使用 `curl --socks5`、SOCKS5 UDP 关联和 `journalctl -u cdr-shop-xray.service` 核验 | 有效 UUID 返回 HTTP 200，示例为 `{"status":"ok","ts":"2026-12-10T13:55:26.497900+00:00"}`。TCP `1.1.1.1:80`、TCP `127.0.0.1:9999` 和错误 UUID 的 curl 均退出 52、状态码 `000`。UDP `127.0.0.1:8000` 发出后 3 秒内无回复。门店常驻日志确认健康请求进入 `cdr-shop-loopback`，其余目标和 UDP 命中 `blocked`，错误 UUID 被拒。 | 常驻隧道及隔离策略通过。 |
| 7b. Mac 公网 TCP | `nc -z -G 6 64.186.254.39 8000` 和 `nc -z -G 6 64.186.254.39 10443` | 13:55:35，8000 退出 **1**，10443 显示 `succeeded!` 并退出 **0**。同期服务端 `ss` 显示探针只绑定 `127.0.0.1:8000`，探针于 13:55:51 退出。 | Mac 到公网 10443 可达，公网 8000 不可达。 |
| 7c. 临时资源清理 | 临时进程退出并回收后，以 `/proc`、`ss -H -ltnp`、`ss -H -lunp`、`find` 复查，删除本次 `/tmp/cdr-deploy` | 探针 PID 1787205、临时客户端 PID 1787208 和 1787223 均已退出。8000 和临时 SOCKS 端口 57483 的 TCP、UDP 均无监听。暂存工具包、凭证 JSON、渲染输出、回归副本和日志已删除。未发现验收或安装临时目录及配置暂存文件。 | 临时资源清理通过。 |
| 8. 个人业务回归 | `systemctl is-active x-ui sub-hub`、`systemctl show`、`ss -H -ltnp 'sport = :443'`，对禁用日志的私有配置临时副本运行 `/proc/1752785/exe run -test -config <临时副本>` | x-ui 和 sub-hub 均为 `active`，主 PID 分别为 1752777 和 1758559，均与部署前一致。443 仍由 Xray PID 1752785 监听。配置测试输出 `Configuration OK.`，退出 **0**。 | 个人业务回归通过。 |

## 内存对比

| `free -m`（MiB） | 部署前 13:51:42 | 部署后 13:56:23，已清理探针与客户端 |
| --- | ---: | ---: |
| 物理内存总量 | 958 | 958 |
| 已用 | 597 | 586 |
| 可用 | 361 | 372 |
| Swap 已用 | 102 | 102 |

## 脚本修复

- `gateway-overseas/deploy/install_shop_instance.sh`。现场诊断重跑证实，门店 Xray 已进入 `active`，`ss -6 -H -ltnpe` 显示其持有 `*:10443 v6only:0`，IPv4 回环 TCP 连接成功。原脚本只用 `ss -4` 查找 `0.0.0.0:10443`，两次均超时并自动回滚。修复后的检查同时识别 IPv4 通配监听和明确支持 IPv4 的双栈通配监听，并要求唯一监听归属 systemd 的 `MainPID`。本地和服务器的 `bash -n` 均通过，重新传送后连续两次安装通过。

## 遗留事项与回滚入口

- **店内网络复测。** 从店内 Windows 机器执行 `Test-NetConnection 64.186.254.39 -Port 10443`，检查 `TcpTestSucceeded`，再用门店客户端复测隧道。Mac 已实测可达，当前无需因本次验收调整云安全组。若店内 TCP 探测失败，核对云安全组、主机防火墙与店内出口策略，并按门店接入范围处理 TCP 10443。
- **正式网关。** FastAPI 正式网关尚未部署。8000 本次只用于回环临时探针，现已清理并处于未监听状态。
- **门店客户端凭证接入。** 由协调者从海外机的受保护门店配置读取 UUID、Short ID 和 SNI，并在服务器端导出对应的 REALITY 公钥。通过项目已有的受保护渠道交接这些客户端参数，以及 `64.186.254.39:10443` 和 `xtls-rprx-vision`，供国内网关生成门店加密订阅。REALITY 私钥保留在海外机，店员电脑通过内存注入客户端配置。
- **回滚入口。** 从仓库重新传送 `gateway-overseas/deploy/uninstall_shop_instance.sh`，在海外机以 root 执行 `bash deploy/uninstall_shop_instance.sh`，停止、禁用并移除门店单元，默认保留门店配置和专用账号。如已接入，撤回门店加密订阅和本次专用的 TCP 10443 放行规则。确认无需保留凭证时可使用 `--purge`。回滚后用 `ss -H -ltnp '( sport = :443 or sport = :10443 )'` 确认 10443 释放、443 仍在监听。
