# 海外机门店隧道部署

适用主机为 `64.186.254.39`，Debian 12，Xray `26.6.22`。门店使用独立的 `cdr-shop-xray.service`、`cdr-shop` 系统用户及 VLESS + REALITY 凭证。候选入口为公网 TCP `10443`。门店入站标签、用户、TCP 和目标 `127.0.0.1:8000` 同时匹配才会转至固定回环出站，其余 VLESS 请求走 `blackhole`。

## 1. 复测服务器容量与端口

在海外机进入 root Bash 会话，再进入仓库的 `gateway-overseas` 目录。需要 Bash、Python 3、OpenSSL、curl、iproute2（`ss`）、procps（`free`）、coreutils、util-linux 和 systemd。保留 `deploy/` 与 `proxy-routing-templates/` 的相对目录结构。

```bash
XRAY=/usr/local/x-ui/bin/xray-linux-amd64
"$XRAY" version
free -m
awk '/^MemTotal:|^MemAvailable:|^SwapFree:/' /proc/meminfo
nproc
ss -H -ltnp '( sport = :443 or sport = :8000 or sport = :10443 )'
```

记录 `free -m` 的 `available` 列。交接记录测得 1 vCPU、958 MiB 总内存、约 359 MiB 可用，容量以本次实测为准。验收峰值会增加两套临时 Xray 进程和一个 Python 探针。检查 `443` 为现有个人 Xray 监听，`8000` 和 `10443` 应为空闲再执行首次验收。若有占用，先确认归属并安排验收时段。

从 `ss` 输出取得 `443` 上 Xray 的 PID。在服务器上只读查看该进程的启动参数和工作目录，确认它实际使用的 JSON 配置。配置路径若为相对路径，以该进程的工作目录解析。只从对应 REALITY 入站选取 TLS `target`（旧配置可能写成 `dest`）和一个匹配的 `serverName`。避免输出整份个人配置或记录其中的凭证。

```bash
read -r -p '个人 Xray PID: ' PERSONAL_PID
tr '\0' '\n' <"/proc/$PERSONAL_PID/cmdline"
readlink -f "/proc/$PERSONAL_PID/cwd"
read -r -p '个人 Xray 配置绝对路径: ' PERSONAL_CONFIG
read -r -p 'REALITY TLS target (host:port): ' REALITY_TARGET
read -r -p 'REALITY serverName: ' REALITY_SERVER_NAME
```

## 2. 生成并渲染门店配置

在服务器的管理员 Bash 会话里执行。工作目录仅供管理员访问，退出会话时删除临时凭证和渲染输出。门店部署配置在安装时另存到门店实例目录。

```bash
umask 077
WORK=$(mktemp -d /root/cdr-shop.XXXXXXXX) || exit 1
trap 'rm -rf -- "$WORK"' EXIT

bash deploy/gen_credentials.sh --xray "$XRAY" \
  --target "$REALITY_TARGET" --server-name "$REALITY_SERVER_NAME" >"$WORK/credentials.json" &&
python3 deploy/render_config.py --credentials "$WORK/credentials.json" \
  --template proxy-routing-templates/xray-shop.json --out "$WORK/config.json" &&
stat -c '%a %n' "$WORK/credentials.json" "$WORK/config.json"
```

两份文件权限应为 `600`。国内网关的加密订阅只使用门店 UUID、REALITY 公钥 `CDR_REALITY_PUBLIC_KEY`、Short ID、SNI、海外机地址和端口、VLESS Vision 流控参数。Xray 26.6.22 的 `x25519` 命令将公钥标为 `Password (PublicKey)`。私钥和源凭证文件留在海外机，交接门店订阅时使用项目已有的受保护渠道。

## 3. 执行服务器回环验收

```bash
bash deploy/verify_tunnel.sh --xray "$XRAY" \
  --config "$WORK/config.json" --credentials "$WORK/credentials.json" \
  --personal-config "$PERSONAL_CONFIG"
```

- [ ] 生成的门店配置通过 `xray run -test`，探针只监听 `127.0.0.1:8000`。
- [ ] 有效凭证经本机 SOCKS 返回 `/healthz` 的 HTTP 200 和健康 JSON。
- [ ] `1.1.1.1:8000`、`127.0.0.1:9999` 和 UDP `127.0.0.1:8000` 都有服务端 `blackhole` 记录。相同 REALITY 参数下，错误 UUID 被服务端拒绝。
- [ ] 个人配置的临时副本通过 `xray run -test`。副本关闭日志输出以保护现用日志文件，`443` 仍由同一进程监听。
- [ ] 脚本退出后，临时 Xray、探针和文件已清理。可用 `ss -H -ltnp '( sport = :8000 or sport = :10443 )'` 复查监听。

## 4. 安装独立实例并从门店复验

服务器回环验收全部通过后再执行安装。重复使用同一份配置执行安装会保留运行中的门店进程。配置或 Xray 路径变更会重启门店单元以应用更新。

```bash
bash deploy/install_shop_instance.sh --config "$WORK/config.json" --xray "$XRAY" &&
systemctl is-enabled cdr-shop-xray.service &&
systemctl is-active cdr-shop-xray.service &&
stat -c '%a %U:%G %n' /usr/local/etc/cdr-shop/config.json &&
ss -H -ltnp '( sport = :443 or sport = :8000 or sport = :10443 )'
```

确认配置为 `600 cdr-shop:cdr-shop`。如需诊断启动状态，可在服务器上查看 `journalctl -u cdr-shop-xray.service -n 50 --no-pager`。仅在正式接入时按门店接入范围放行云安全组和主机防火墙的 TCP `10443`。`8000` 保持回环监听，生产时由 FastAPI 接管。若 FastAPI 尚未部署，可在服务器前台运行 `python3 deploy/healthcheck_server.py` 完成下列门店复验，结束后按 `Ctrl+C` 停止。

- [ ] **必须从店内网络复测公网 TCP `10443` 可达性与门店网络连通性。** 在店内 Windows 机器执行 `Test-NetConnection 64.186.254.39 -Port 10443`，确认 `TcpTestSucceeded`，再用门店客户端完成下一项。服务器回环验收只覆盖本机隧道和路由行为。
- [ ] 使用项目的加密订阅和内存配置启动门店客户端，经回环 SOCKS 请求 `http://127.0.0.1:8000/healthz`。复测其他目标地址、其他端口、UDP 和错误 UUID 均被拒绝。店员电脑上的客户端配置通过内存注入。
- [ ] 服务器 `ss` 仅显示 `127.0.0.1:8000`。从门店直连 `64.186.254.39:8000` 失败。
- [ ] 用既有个人节点和现有 `sub-hub` 订阅验证个人访问正常，个人订阅中没有门店节点。

## 5. 回滚门店入口

撤销本次新增的门店专用 TCP `10443` 放行规则，撤回国内网关的门店加密订阅，然后执行以下命令停止、禁用并移除门店单元。默认保留 `/usr/local/etc/cdr-shop/` 与 `cdr-shop` 账号供复查及重新安装。

```bash
bash deploy/uninstall_shop_instance.sh
ss -H -ltnp '( sport = :443 or sport = :10443 )'
```

确认任何临时前台探针已退出，`10443` 已释放，`443` 和个人订阅仍正常。确认不再需要保留门店凭证时，执行 `bash deploy/uninstall_shop_instance.sh --purge` 删除门店配置目录和专用系统账号。所有操作限定在门店单元、账号及配置。x-ui 及个人订阅文件只用于只读检查，回滚无需重启 x-ui。
