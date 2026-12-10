# 印刷 ICC 配置文件

从 ICC 注册库获取 `JapanColor2011Coated.icc`，保留原文件名，放在 `icc-profiles` 目录。发布项目时会把此目录中的 `.icc` 文件复制到可执行文件旁。部署后也可补放文件。[ICC 注册库与授权条款](https://registry.color.org/profile-registry/JapanColor2011Coated)

管理员可在启动边车前将环境变量 `CDR_CMYK_ICC_PROFILE` 设置为门店 CMYK ICC 文件的绝对路径。替代文件读取失败时，边车会在 stderr 记录并尝试加载默认文件。两个文件都不可用时，本地转换以 `-32004` 失败并保留源图。已有 CMYK 图仍可经 `import_and_powerclip` 导入。

当前目录提供默认文件的引用。发布时随包配置取得的 ICC 文件，并根据供应方授权条款分发。
