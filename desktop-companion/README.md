# CDR 印前伴侣

Windows 10/11 x64 桌面端。登录后读取 CorelDRAW 选框，按画幅生成候选图。相中后点击置入，才用本机 ICC 转为 CMYK 并由 Windows 宿主边车写入 PowerClip。最近 16 张预览保留在当次登录会话。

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

启用即梦 OSS 下载时，构建应另外注入 `CDR_JIMENG_OSS_HOST=<桶名>.oss-cn-<地域>.aliyuncs.com`，与国内网关的签名链接下载主机一致。客户端直连该公有 HTTPS 域名下载私有对象，不向 OSS 发送店员口令。

NSIS 默认安装到 Program Files。管理员在主程序旁放置 `admin.argon2id`，文件内容为一行 Argon2id PHC 哈希。保持该目录对店员 Windows 账户只读。开发运行时，哈希文件由操作者放在主程序的构建输出目录。管理员口令由门店安全交付，设置面板通过验证后最多开启五分钟，关闭或应用设置时重新锁定。订阅网关和 ICC 覆盖随应用退出清空。

有效店员口令来自国内和海外网关的同一授权配置。客户端在 `%LOCALAPPDATA%\com.cdrshop.prepress\staff.sha256` 保存 SHA-256，每次启动重新输入口令。登录后的会话每五分钟检查订阅更新，并在空闲期检查隧道健康。Xray 启动失败时，可继续用已通过国内网关鉴权的即梦通道。

## Windows 验收

- 默认可自由拖拽和缩放。开启图钉时伴侣窗口右边缘留在 CDR 右边缘左侧至少 52 个逻辑像素，给调色板留出空间。跨不同 DPI 的显示器检查自由拖拽、缩放、吸附和焦点；`Ctrl+Alt+K` 在伴侣聚焦时折叠或展开。
- 登录、退出和重启分别核对 Xray 进程生命周期、回环 TCP 监听、旧端口回收和一次性 SOCKS5 帐密。检查无认证和错误认证被拒，服务端只接受门店网关目的地。比对前后系统代理注册表、TUN 网卡和落盘文件。
- 验证海外图像的四段 `206` 请求、网络闪断后的偏移、360 秒下载时限和分段合并。下载中断后，在缓存有效期内用相同选框与参数重试，可复用已下载分段；重启应用后需重新发起任务。
- 使用 `4000 × 500 mm` 选框以 Nano Banana 3 生成门头底纹，核对 CMYK TIFF、PowerClip 位置、一步撤销和 X4 另存文件。导入前后台复查选框类型、位置、尺寸和画幅。配套新版边车还会返回 `shapeId` 和 `documentId`，用于识别等尺寸同位置的不同对象。
- 透明素材预览后可生成专色刀线；选中位图后可做 4K/8K 重绘或单色/彩色洗图。核对原图与结果，确认后才写入。原位替换要求不透明、未裁切、无特殊效果的嵌入位图。边车 IPC 和样稿检查见 [Windows 边车说明](../host-bridges/windows-cdr-bridge/README.md)。
- 用正确和错误的管理员密码验证设置门禁、过期和关闭行为。候选图被历史淘汰、清空、退出账号或正常关闭应用时清理；正常关闭时保存自由窗口的尺寸与位置。
