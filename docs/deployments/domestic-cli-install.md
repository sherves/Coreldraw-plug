# W7 · 国内机即梦画布 CLI 安装与服务账号准备

2026-12-10 CST，国内机 `aliyun-ecs`（`root@8.156.88.87`，Debian 13，x86_64）。**安装成功。** `gateway-cn` 以 UID 994 直接运行 `/opt/gateway-cn/bin/dreamina-canvas version`，退出码为 0，返回国内发行版 `1.5.2`。存量业务 TCP 监听及 PID 通过前后对比。即梦扫码授权和真实生图待另行执行。 [前轮核查](../surveys/dreamina-cli.md)

## 安装前后

| 项目 | 安装前 | 安装后 |
| --- | --- | --- |
| 物理内存、交换空间 | 可用 1289 / 1746 MiB，交换空间可用 2047 MiB | 可用 1262 / 1746 MiB，交换空间可用 2047 MiB |
| `/opt` 所在根分区 `/dev/vda3` | 40 GB，可用 33 GB，使用率 14% | 可用 33 GB，使用率 14% |
| `/opt/gateway-cn`、`/opt/gateway-cn/bin` | 安装根目录不存在 | `root:root`，目录 `0755` |
| `/opt/gateway-cn/bin/dreamina-canvas` | 不存在，root 的 PATH 中也无该命令 | `root:root`，`0755`，Linux x86-64 静态 ELF，版本 `1.5.2` |
| `/opt/gateway-cn/skill/dreamina-canvas-cli` | 不存在 | 技能树归 `root:root`，目录 `0755`，常规文件 `0644`。服务账号可读取 `SKILL.md` |
| `gateway-cn` 与 HOME | 账号、同名组和 `/var/lib/gateway-cn` 均不存在 | 系统账号 UID 994，专用组 GID 984，密码锁定，登录 shell 为 `/usr/sbin/nologin`。HOME 为 `/var/lib/gateway-cn`，`gateway-cn:gateway-cn`，`0700` |

## 执行与验证记录

| 步骤 | 命令 | 输出摘要与结论 |
| --- | --- | --- |
| 前置复查，21:54:32 | `id`、`uname -m`、`free -m`、`df -h /opt`、目标路径检查、`getent passwd gateway-cn`、`getent group gateway-cn`、`command -v dreamina-canvas` | SSH 会话为 UID 0，系统为 Debian 13 x86_64。资源和既有目录检查见上表 |
| 下载及审查 | `curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --output "$work/install.sh" https://jimeng.jianying.com/canvas-cli/install.sh`，随后执行 `sha256sum`、`bash -n`，并审查完整脚本 | HTTP 200，14,745 字节，重定向到官方脚本发布使用的 `lf3-lv-buz.vlabstatic.com`。脚本校验和为 `0d5cac6041215afc24b521be3838b393b8fed851a7f1ddd523b9d7547ebc964b`，语法校验通过。脚本对 x86_64 选用 `linux_amd64`，按指定路径安装，检查技能归档路径并在二进制就位前运行 `version`。安装结束会尝试提交安装遥测。脚本的 CDN 下载分支未校验发布方签名 |
| 执行官方安装，21:55:12 | 在 root 私有临时目录中复核同一脚本的 SHA-256 和 `bash -n`，随后执行下方安装命令 | 官方路径 `/canvas-cli/install/1_0_0_83/` 的 Linux amd64 二进制和 `skill.tar.gz` 下载成功，两处输出均为 `installed`，安装退出 0。临时脚本和暂存目录已清理 |
| 创建账号与设置权限，21:56:01 | `useradd --system --user-group --create-home --home-dir /var/lib/gateway-cn --shell /usr/sbin/nologin gateway-cn`，`chown -R --no-dereference root:root /opt/gateway-cn`，用 `find` 和 `chmod` 设置目录 `0755`、技能文件 `0644`、二进制 `0755` | `useradd` 退出 0。 `getent`、`id`、`passwd -S`、`stat` 证实上表中的账号和权限，遍历检查通过 |
| 服务账号执行验证 | `runuser -u gateway-cn -- /opt/gateway-cn/bin/dreamina-canvas version` | 退出 0。单独核实该运行方式的 UID 为 994，HOME 为 `/var/lib/gateway-cn`，并验证二进制可执行、技能可读。直接调用走进程执行，账号的 `nologin` shell 无需启动 |
| root 帮助核对 | `/opt/gateway-cn/bin/dreamina-canvas --help` | 退出 0，列出 `auth`、`briefing`、`canvas`、`catalog`、`completion`、`director`、`help`、`model`、`node`、`operation`、`resource`、`schema`、`skill`、`space`、`team`、`version`、`voice`、`workflow`。帮助显示默认区域为 `cn` |
| 凭证目录检查，21:56:44–21:56:56 | `getent passwd`、`env`、`stat` 和 `find`，仅读取路径、文件名及元数据 | 两个 HOME 均未发现即梦登录凭证文件或子目录。CLI 新建的配置目录及其内容见下文 |
| 存量业务复查，21:56:19 | `ss -tlnp`（机器比较使用 `ss -H -tlnp`）、`ss -H -ulnp`、`systemctl show` | 前后均有 TCP 18 条、UDP 14 条，地址、端口、进程、PID 及套接字 fd 一致。被检查单元的状态、主 PID 和启动时间一致 |

安装命令从已审查的脚本所在目录执行，显式传入 HOME 和 PATH，以使用脚本的官方默认发布源。

```bash
env -i HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  DREAMINA_CANVAS_INSTALL_DIR=/opt/gateway-cn/bin \
  DREAMINA_CANVAS_SKILL_DIR=/opt/gateway-cn/skill \
  bash install.sh
```

[即梦官方安装脚本](https://jimeng.jianying.com/canvas-cli/install.sh)

服务账号的 `version` 输出字段摘录如下。CLI SHA-256 为 `534c6a186c6a1dba7414fd59308b2b37099926e972aa8935ecd26a2fe5949d15`。

```json
{
  "ok": true,
  "data": {
    "version": "1.5.2",
    "commit": "df220ba1",
    "buildTime": "2026-12-07T06:56:18Z",
    "edition": "public",
    "distribution": "cn",
    "serviceOrigins": {
      "configured": true,
      "apiOrigin": "https://jimeng.jianying.com",
      "passportOrigin": "https://jimeng.jianying.com"
    }
  }
}
```

## 登录态与安装提示

- 两个 HOME 现在都存在 `.config/dreamina-canvas`（`0700`）。root 下的目录创建于 21:55:42，落在安装器时段。服务账号下的目录创建于 21:56:01，落在 `version` 验证时段。每处仅有两个普通文件 `update-cn.json` 和 `instance-id`（均为 `0600`），共计两个子项。检查覆盖其他常见即梦路径及 HOME 内五层的相关名称，未见既有凭证。检查仅使用文件系统元数据，未读取文件内容，也未执行任何 `auth` 子命令。
- 安装器提示 `/opt/gateway-cn/bin is not in PATH`，安装及绝对路径调用均已成功。后续调用使用绝对路径。
- 本次 SSH 会话的 `XDG_RUNTIME_DIR=/run/user/0` 被 `runuser` 继承。该目录为 root 专有，服务账号无法进入。后续授权命令显式去掉这个继承值及会话 D-Bus 地址，并使用已核实的服务账号 HOME。

## 存量业务前后对比

比较 21:54:59 与 21:56:19 CST 采样的所有 TCP 和 UDP 套接字，按地址、端口和进程归一化，忽略瞬时队列长度与输出顺序。下表列出关键 TCP 监听的共同值。 `systemctl show` 显示所查单元前后均为 `active/running`，主 PID 与启动时间相同。RustDesk 使用 `rustdesk-hbbs.service` 与 `rustdesk-hbbr.service`，由监听进程的 cgroup 定位。

| 业务 | 安装前后相同的 TCP 监听 | 安装前后相同的 PID |
| --- | --- | --- |
| Caddy（birdiecut.cn） | `*:80`、`*:443`、`127.0.0.1:2019` | 43225 |
| hongtao-mini | `127.0.0.1:8100` | 43704（uvicorn） |
| frps | `*:7000` | 33034 |
| RustDesk | `*:21115`、`*:21116`、`*:21118`（hbbs）<br>`*:21117`、`*:21119`（hbbr） | 45326、45327 |
| Tailscale | `100.75.86.126%tailscale0:40410`、`[fd7a:115c:a1e0::f838:567f]%tailscale0:64325` | 27913 |
| systemd-resolved | `127.0.0.53%lo:53`、`127.0.0.54:53`、`0.0.0.0:5355`、`[::]:5355` | 331 |
| sshd | `0.0.0.0:22`、`[::]:22` | 915 |

UDP 补核包含 Caddy 的 `443`、RustDesk 的 `21116` 和 `34737`、Tailscale 的 `41641`，均与安装前一致。本次未修改存量服务或 Caddy、SSH/sshd 配置，也未重启任何存量服务。

## 下一步 · 用户扫码和一次真实生图验证

1. 即梦账号持有人准备好在浏览器操作时，再由管理员在国内机发起授权。使用独立的 `gateway-cn` profile。

   ```bash
   runuser -u gateway-cn -- env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS \
     HOME=/var/lib/gateway-cn /opt/gateway-cn/bin/dreamina-canvas \
     --profile gateway-cn --region cn --format json --non-interactive auth login --no-browser
   ```

2. 将返回的 `data.challenge.verificationUriComplete` 私下交给账号持有人，由其在浏览器打开、扫码并确认。使用本次 `data.challenge.deviceCode` 在同一服务账号、HOME、profile、区域下完成等待。成功以 `data.status=logged_in` 为准，随后在同一环境用 `auth account --format json` 核对账号和可用积分。

   ```bash
   runuser -u gateway-cn -- env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS \
     HOME=/var/lib/gateway-cn /opt/gateway-cn/bin/dreamina-canvas \
     --profile gateway-cn --region cn --format json --non-interactive \
     auth wait --device-code '<data.challenge.deviceCode>' --timeout 5m
   ```

3. 授权完成并确认测试画布与可用积分后，使用同一身份运行一次单张文生图 `node create image … --count 1 --run`。取 `data.submission.submitId`，用同一画布 ID 执行 `operation wait` 并核对成功资源及 `resource get` 的实际响应。如果官方响应提供图片原始链接，从门店网络验证 HTTPS 官方国内 CDN 落点、有效期，以及在无即梦或网关凭证时能否下载。国内机只处理元数据和链接文本。如果公开响应只给资源 ID，记录直链未通过并保持入口关闭，待官方提供支持的直链接口再验收。 [CLI 命令与公开字段核查](../surveys/dreamina-cli.md) · [国内网关图片流量约束](../../SPEC.md)
