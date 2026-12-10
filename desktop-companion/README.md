# CDR 印前伴侣 · Phase 1

Windows 10/11 x64 桌面端。登录后读取 CorelDRAW 选框，按画幅生成背景，下载后用本机 ICC 转为 CMYK，再由 Windows 宿主边车置入 PowerClip。

## Windows 构建与部署

使用 Windows x64、Rust stable MSVC、Visual Studio C++ Build Tools、Node.js 22 和 Edge WebView2。构建前放入以下部署资产。

| 路径 | 资产 |
| --- | --- |
| `src-tauri/binaries/xray-x86_64-pc-windows-msvc.exe` | 与门店 VLESS + REALITY 服务实测兼容的官方 Windows x64 Xray。 |
| `src-tauri/binaries/windows-cdr-bridge-x86_64-pc-windows-msvc.exe` | 实现仓库 IPC 1.0.0 的 Windows x64 单文件边车。 |
| `src-tauri/resources/JapanColor2011Coated.icc` | 门店获准随安装包分发的默认 CMYK 印刷配置。 |

Tauri 将两个边车安装到主程序旁边，ICC 安装到同目录下的 `resources/`。从本目录运行以下命令。

```powershell
$env:CDR_BOOTSTRAP_URL = "https://gw.birdiecut.cn"
npm install
npm run check
npm run tauri build -- --target x86_64-pc-windows-msvc
```

生产国内网关公网入口为 `https://gw.birdiecut.cn`（已备案子域名，反代国内机 `127.0.0.1:18000`）。待 `gw.hongtaozhouji.com` 过 ICP 备案后，仅需把此处改为 `https://gw.hongtaozhouji.com` 重新构建，或运行时由管理员在面板临时覆盖，服务器与客户端代码零改动。

开发模式使用 `npm run tauri dev`。保持相同的资源路径和目标架构。编译时的 `CDR_BOOTSTRAP_URL` 只接受 HTTPS 源站地址，可包含端口。订阅路径固定为 `/api/v1/bootstrap`。首次调试也可以由管理员在面板里指定会话地址。

NSIS 默认安装到 Program Files。管理员在主程序旁放置 `admin.argon2id`，文件内容为一行 Argon2id PHC 哈希。保持该目录对店员 Windows 账户只读。开发运行时，哈希文件由操作者放在主程序的构建输出目录。管理员口令由门店安全交付，设置面板通过验证后最多开启五分钟，关闭或应用设置时重新锁定。订阅网关和 ICC 覆盖随应用退出清空。

有效店员口令来自国内和海外网关的同一授权配置。客户端在 `%LOCALAPPDATA%\com.cdrshop.prepress\staff.sha256` 保存 SHA-256，每次启动重新输入口令。登录后的会话每五分钟检查订阅更新，并在空闲期检查隧道健康。Xray 启动失败时，可继续用已通过国内网关鉴权的即梦通道。

## Phase 1 验收

- 在 CorelDRAW 2020、2021、2022 中移动、最大化、最小化和恢复窗口，跨不同 DPI 的显示器检查吸附、置顶、折叠和焦点。右侧有空位时贴在 CDR 右边，空间不足时贴显示器工作区右边。
- 登录、退出和重启分别核对 Xray 进程生命周期、回环 TCP 监听、旧端口回收和一次性 SOCKS5 帐密。检查无认证和错误认证被拒，服务端只接受门店网关目的地。比对前后系统代理注册表、TUN 网卡和落盘文件。
- 验证海外图像的四段 `206` 请求、网络闪断后的偏移、360 秒下载时限和分段合并。恢复以同一应用会话中的缓存对象与工作目录为单位，重启应用需重新发起任务。即梦图像由客户端直接从 `byteimg.com` 下载。
- 使用 `4000 × 500 mm` 选框以 Nano Banana 3 生成门头底纹，核对 CMYK TIFF、PowerClip 位置、一步撤销和 X4 另存文件。导入前后台复查选框类型、位置、尺寸和画幅。IPC 1.0.0 的读取回包没有形状 ID，设计师确认当前选框后置入，等尺寸同位置的对象仍需设计师辨认。
- 用正确和错误的管理员密码验证设置门禁、过期和关闭行为，核对磁盘只留部署的管理员哈希、店员哈希及业务需要的临时图像。正常完成或放弃任务会清理本地图像工作目录。
