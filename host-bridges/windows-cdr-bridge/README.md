# Windows CorelDRAW 边车

在仓库根目录用 Windows x64 的 .NET 8 SDK 构建和发布。依赖现有的 `Magick.NET-Q8-x64` 15.1.2。`windows-cdr-bridge.exe` 是自包含单文件，使用 JIT 和 `dynamic` COM 晚绑定。[.NET COM 互操作说明](https://learn.microsoft.com/dotnet/standard/native-interop/comwrappers-source-generation)

```powershell
dotnet restore .\host-bridges\windows-cdr-bridge\WindowsCdrBridge.csproj -r win-x64
dotnet build .\host-bridges\windows-cdr-bridge\WindowsCdrBridge.csproj -c Release -r win-x64 --no-restore
dotnet publish .\host-bridges\windows-cdr-bridge\WindowsCdrBridge.csproj -c Release -r win-x64 --self-contained true --no-restore
```

在与 CorelDRAW 相同的交互桌面和用户权限下启动边车。边车要求当前 Windows 会话中只有一个带可见窗口的 CorelDRAW 2020–2022 实例，优先通过 OLE Running Object Table 附加。缺少对应条目时，核对 COM 服务器注册路径后使用 CorelDRAW 的类工厂；只有返回对象的版本、窗口和所属进程均与目标宿主吻合，才访问活动文档。若宿主恰在查找类工厂时退出，Windows 仍可能启动新实例，边车会拒绝访问该实例的文档。

无命令行参数时，边车在同一 STA 线程逐行处理 UTF-8 JSON-RPC 请求，以换行结束每个响应。stdout 仅用于协议，诊断输出到 stderr。

```json
{"jsonrpc":"2.0","id":"inspect-1","method":"inspect_selection","params":{"export_reference_png":true}}
{"jsonrpc":"2.0","id":"place-1","method":"import_and_powerclip","params":{"imagePath":"C:\\Temp\\generated-cmyk.tif","targetFrameId":null}}
```

- `inspect_selection` 使用 `cdrMillimeter` 转换选区中心和外接尺寸。新增 `shapeId`（单选对象的十进制 `StaticID`，多选时为 `null`）、`documentId`（当前边车进程内的文档会话标识，关闭重开文档或重启边车后须刷新）。单选位图返回 `pixelWidth` / `pixelHeight`、原始像素画幅 `bitmapAspectRatio` 和两轴较低的 `bitmapDpi`。位图参考 PNG 由 `Bitmap.SaveAs` 导出，不烘焙对象旋转；其他选区按 150 dpi 估算。长边最多 4096 像素，超过 12 MiB 时缩小。调用方在使用完毕时删除临时 PNG。
- `import_and_powerclip` 接收本地已转色的 CMYK 位图，将它等比缩放至适合矩形或闭合曲线的外接框并居中。`targetFrameId` 可用 CorelDRAW `Shape.StaticID` 的十进制字符串，也可传 `null` 使用导入时的单个选中框。指定其他页的 ID 时会切换到目标页。返回的 `powerClipId` 是容器的 `StaticID`，`undoGroupId` 是边车生成的事务标识。
- `assemble_editable_poster` 返回 `-32003` 和 `error.data.kind = "not-implemented-in-phase1"`。无可用字符串 ID 的无效请求使用 JSON-RPC 的 `id: null`。

客户端取得 RGB 图片后，可先启动一次独立本地转换，再将输出 TIFF 的绝对路径传给 `import_and_powerclip`。转换支持嵌入 RGB ICC 的输入。透明像素按白底合成，输出为 8 位 CMYK TIFF，附目标 ICC。命令以退出码 `0` 报告成功，失败信息通过 stderr 返回，已有输出文件会保留。导入策略保留 CMYK 通道数值，由 CDR 文档的 CMYK 配置文件解释颜色。用于印前校色的文档模板应与目标 ICC 一致。[目标 ICC 配置](icc-profiles/README.md)

```powershell
.\windows-cdr-bridge.exe --convert-cmyk C:\Temp\generated.png C:\Temp\generated-cmyk.tif
```

## Phase 2 调用约定

新版客户端、边车须配套发布。写入请求附带 `documentId` 与 `pageIndex`，来自同一边车进程的 `inspect_selection`，或无选区时 `inspect_document`（参数 `{}`）。置框传 `targetFrameId`，描摹传 `sourceShapeId`，原位替换传 `oldBitmapId`。边车再次核对文档、页和适用的选中对象；旧调用省略身份字段不能提供完整保护。更换文档、页或重启边车后须重新取样。`document-mismatch` 和 `selection-changed` 均表示本次目标已失效。

`tests/VerifyPlacement.ps1` 在 2020 交互会话创建两个独立文档，检查相同 ID 的跨文档请求、错页、绑定置框、旋转大图原位替换及一次撤销。传入 `-Bridge`、`-CmykTiff`、`-SourcePng`（不透明位图）、`-TransparentPng`（单个连通主体）的绝对路径和 TIFF 的 `-Width`、`-Height` 像素值；可选 `-ExportV14` 指定未存在的输出文件。图片限制为长边 16384、总像素 80 × 1024²，换图 CMYK TIFF 上限 352 MiB，其余 Phase 2 位图上限 128 MiB。

```json
{"jsonrpc":"2.0","id":"replace-1","method":"replace_bitmap_inplace","params":{"oldBitmapId":"123","documentId":"从 inspect_selection 取得","newImagePath":"C:\\Temp\\upscaled-cmyk.tif"}}
{"jsonrpc":"2.0","id":"cut-1","method":"import_transparent_with_cutline","params":{"imagePath":"C:\\Temp\\subject.png","cutlinePoints_mm":[],"bleed_mm":2,"targetWidth_mm":140}}
{"jsonrpc":"2.0","id":"trace-1","method":"trace_clean_bitmap_to_vector","params":{"imagePath":"C:\\Temp\\logo.png","style":"monochrome"}}
```

- `replace_bitmap_inplace` 返回 `{replaced,undoGroupId}`。使用本地 `--convert-cmyk` 生成的正常方向、不透明 CMYK TIFF。`oldBitmapId` 取前次 `inspect_selection` 的 `shapeId`，建议同时传 `documentId` 以启用跨文档校验。边车在活动页内查找该对象。原对象保留在原图层、组或 PowerClip 内，保留 `StaticID`、相对层序和物理变换。支持平移、旋转和正向缩放。会显式拒绝镜像、斜切、剪裁、链接、锁定、带透明蒙版或效果、以及会牵连克隆的原图。选中 PowerClip 内位图并读取 ID 后，若当时处在 PowerClip 编辑模式，先退出编辑模式并留在原页再执行替换。[CorelDRAW 2020 Bitmap.SetImageData](https://community.coreldraw.com/sdk/api/draw/22/m/bitmap.setimagedata?lang=cs) · [Shape.SetMatrix](https://community.coreldraw.com/sdk/api/draw/22/m/shape.setmatrix)
- `import_transparent_with_cutline` 返回 `{groupId,cutlineNodeCount,undoGroupId}`。PNG 须含实际透明像素及可见主体。空 `cutlinePoints_mm` 由本地 Alpha 生成单条外缘。`bleed_mm` 默认 `2`，范围 `-1` 至 `10`。`targetWidth_mm` 或 `targetHeight_mm` 可单独传入，另一边按等比换算。两项同传须与像素比例相符。自动模式省略尺寸时按 300 dpi 换算。刀线采用实线极细轮廓（0.0762 mm）、无填充和 `CutContour` 专色。自动模式包围一个连通轮廓，保留原位图透明孔洞，生成外缘时跳过内部孔。输入断裂、有自交或无法在 30–150 节点内可靠拟合时返回错误。[CorelDRAW 2020 原生曲线](https://community.coreldraw.com/sdk/api/draw/22/m/layer.createcurve) · [Corel 专色调色板格式](https://community.coreldraw.com/sdk/w/articles/177/creating-color-palettes)
- 非空 `cutlinePoints_mm` 直接使用调用方已计算的文档绝对毫米坐标。首点后每三个点依次为控制点 1、控制点 2、段终点，末点回到首点。此时 `bleed_mm` 表示调用方已计算的偏移，位图按 CorelDRAW 的导入尺寸放置，除非另外传入目标尺寸。低于 30 个节点的闭合曲线通过细分保持几何不变。
- `trace_clean_bitmap_to_vector` 接收本地 PNG、JPEG 或 WebP。`monochrome` 以阈值预处理配合 `cdrTraceLineArt`，`flat_color` 使用 `cdrTraceHighQualityImage`，最多 16 色。边车调用 PowerTRACE 去底、合并相邻同色并 `Finish()`，检查产物是仅含闭合原生曲线的群组，再返回 `{groupId,curveCount,undoGroupId}`。`curveCount` 统计群组内曲线对象，含多个子路径的曲线仍算一个对象。位图仅作描摹输入并在事务内清理。[CorelDRAW 2020 Bitmap.Trace](https://community.coreldraw.com/sdk/api/draw/22/m/bitmap.trace?lang=cs) · [TraceSettings.Finish](https://community.coreldraw.com/sdk/api/draw/22/m/tracesettings.finish)

Phase 2 路径须为 Windows 本机磁盘的绝对路径。写入在当前活动页的 CorelDRAW 撤销组中完成。回滚先确认同一活动文档及该次操作的修改证据，再执行一次 `Undo`。宿主断开、无法关闭撤销组或无法确认归属时返回 `-32005`，由协调者核对当前样稿状态。

## Windows 真机最短验收

在同一交互桌面启动一个 CorelDRAW 2020 实例，在新建测试文档中持续运行同一边车进程。可把上面的请求逐行粘贴到边车标准输入，把路径与 ID 换成测试值。替换用 TIFF 可以先用 `--convert-cmyk` 生成，ICC 配置同 Phase 1。

1. 在同一个样稿中放三张可辨像素的模糊位图，分别放在普通图层、组内两个对象之间、PowerClip 内两个对象之间。对各位图旋转并记录选框及层序。反复调用 `inspect_selection`，确认尺寸、原像素和连续相同的 ID，并检查历史无新条目。在原页用不同像素尺寸的 CMYK TIFF 替换，核对 ID、位置、角度、物理尺寸和层序。逐次 `Ctrl+Z`，每次确认旧图像素恢复。
2. 在样稿先画一条可识别的标记线。测试用错误 `documentId`、剪裁或镜像的原图发起替换，再用不透明 PNG 请求刀线。确认均被拒绝且一次 `Ctrl+Z` 仍撤回标记线。另用全白图片请求单色描摹制造导入后无曲线的失败，核对临时位图被清理且上一条撤销仍可用。
3. 用一张半透明边缘清晰的异形 PNG，在同一目标宽度下分别导入 `-1`、`2`、`10` mm。检查实际轮廓偏移、30–150 个节点、闭合、位图 Alpha、极细实线和单独 `CutContour` 色版。旧协议另以非空闭合控制点数组验证绝对坐标。分别用白底单色 Logo（含单连通图形）和扁平彩色 Logo 测试描摹，核对原生曲线群组、填色和一次撤销，确认没有残留位图。
4. 保留一份成功的刀线及两类描摹结果，从 2020 另存 v14。退出 2020 后在 X4 打开并检查群组、曲线节点、原位替换结果、透明位图和 `CutContour` 分色。`Bitmap.SetImageData` 在该 2020 小版本中的实际撤销行为、单曲线编组及专色随 v14 保存均须以这份真机样稿确认。

## Phase 1 回归

- 在 CDR 2020、2021、2022 测试已运行程序的 COM 附加、无活动文档、无选区及宿主繁忙响应。
- 用毫米、英寸、点和像素模板核对选区中心、物理尺寸和 PNG。用 `4000 × 500 mm` 框核对 `8:1`，并测试竖框、多选、群组和闭合曲线。
- 验证按当前选区及 `StaticID` 导入、跨页定位、等比居中、PowerClip 内容和 `Ctrl+Z` 单步撤销。确认失败后清理半完成导入，原选框和已有剪裁内容保留，检查只读检查是否影响撤销历史。按 Phase 1 验收要求另存 X4 并在 X4 打开。
- 用真实配置文件检查 TIFF 的 CMYK 模式、色值、嵌入 ICC 及 CorelDRAW 导入时的颜色策略，覆盖配置错误和默认文件缺失。确认 `(44,44,44)` 取 K100，每个通道恰好为 `45` 时都走 ICC 颜色映射。
