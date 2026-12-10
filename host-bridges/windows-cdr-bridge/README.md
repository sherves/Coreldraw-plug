# Windows CorelDRAW 边车

在 Windows x64 上使用 .NET 8 SDK 发布。`windows-cdr-bridge.exe` 是自包含单文件，运行时使用 JIT 和 `dynamic` COM 晚绑定。[.NET COM 互操作说明](https://learn.microsoft.com/dotnet/standard/native-interop/comwrappers-source-generation)

```powershell
dotnet publish .\WindowsCdrBridge.csproj -c Release
```

在与 CorelDRAW 相同的交互桌面和用户权限下启动边车。边车要求当前 Windows 会话中只有一个带可见窗口的 CorelDRAW 2020–2022 实例，优先通过 OLE Running Object Table 附加。缺少对应条目时，核对 COM 服务器注册路径后使用 CorelDRAW 的类工厂；只有返回对象的版本、窗口和所属进程均与目标宿主吻合，才访问活动文档。若宿主恰在查找类工厂时退出，Windows 仍可能启动新实例，边车会拒绝访问该实例的文档。

无命令行参数时，边车在同一 STA 线程逐行处理 UTF-8 JSON-RPC 请求，以换行结束每个响应。stdout 仅用于协议，诊断输出到 stderr。

```json
{"jsonrpc":"2.0","id":"inspect-1","method":"inspect_selection","params":{"export_reference_png":true}}
{"jsonrpc":"2.0","id":"place-1","method":"import_and_powerclip","params":{"imagePath":"C:\\Temp\\generated-cmyk.tif","targetFrameId":null}}
```

- `inspect_selection` 使用 `cdrMillimeter` 转换选区中心和外接尺寸。参考图为选区 PNG，按 150 dpi 估算尺寸并将长边限制在 4096 像素。成功返回后，由调用方在使用完毕时删除临时 PNG。
- `import_and_powerclip` 接收本地已转色的 CMYK 位图，将它等比缩放至适合矩形或闭合曲线的外接框并居中。`targetFrameId` 可用 CorelDRAW `Shape.StaticID` 的十进制字符串，也可传 `null` 使用导入时的单个选中框。指定其他页的 ID 时会切换到目标页。返回的 `powerClipId` 是容器的 `StaticID`，`undoGroupId` 是边车生成的事务标识。
- Phase 2/3 的三个接口返回 `-32003`，并在 `error.data.kind` 中给出 `not-implemented-in-phase1`。无可用字符串 ID 的无效请求使用 JSON-RPC 的 `id: null`。

客户端取得 RGB 图片后，可先启动一次独立本地转换，再将输出 TIFF 的绝对路径传给 `import_and_powerclip`。转换支持嵌入 RGB ICC 的输入。透明像素按白底合成，输出为 8 位 CMYK TIFF，附目标 ICC。命令以退出码 `0` 报告成功，失败信息通过 stderr 返回，已有输出文件会保留。导入策略保留 CMYK 通道数值，由 CDR 文档的 CMYK 配置文件解释颜色。用于印前校色的文档模板应与目标 ICC 一致。[目标 ICC 配置](icc-profiles/README.md)

```powershell
.\windows-cdr-bridge.exe --convert-cmyk C:\Temp\generated.png C:\Temp\generated-cmyk.tif
```

## Windows 验收

- 在 CDR 2020、2021、2022 测试已运行程序的 COM 附加、无活动文档、无选区及宿主繁忙响应。
- 用毫米、英寸、点和像素模板核对选区中心、物理尺寸和 PNG。用 `4000 × 500 mm` 框核对 `8:1`，并测试竖框、多选、群组和闭合曲线。
- 验证按当前选区及 `StaticID` 导入、跨页定位、等比居中、PowerClip 内容和 `Ctrl+Z` 单步撤销。确认失败后清理半完成导入，原选框和已有剪裁内容保留，检查只读检查是否影响撤销历史。按 Phase 1 验收要求另存 X4 并在 X4 打开。
- 用真实配置文件检查 TIFF 的 CMYK 模式、色值、嵌入 ICC 及 CorelDRAW 导入时的颜色策略，覆盖配置错误和默认文件缺失。确认 `(44,44,44)` 取 K100，每个通道恰好为 `45` 时都走 ICC 颜色映射。
- 离线 RapidOCR / ONNX、巡边刀线和拆层掩码融合属于后续阶段。接入后在 Windows 验证 OCR 识别、实物坐标和原生文字的 K100 填充链路。
