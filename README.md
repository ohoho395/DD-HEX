# DD HEX 海克斯助手 0.2.3

基于 [czgreat/aramhex](https://github.com/czgreat/aramhex) 的独立 Windows 衍生版本。暂定品牌为 **DD HEX**，不是原作者发行版，也不暗示原作者为本版本背书。

支持截图 OCR、选英雄胜率、三/四选一推荐、出装与加点、游戏内浮窗与托盘驻留。**只截屏识别，不读取游戏内存、不注入、不接 LCU 或游戏 2999 接口、不模拟输入。**

![英雄资料页（夜间模式）](docs/liquid-glass/Hero-Dark.png)

![英雄资料页（日间模式）](docs/liquid-glass/Hero-Light.png)

更多界面预览：[选卡页](docs/liquid-glass/Choice-Dark.png) · [设置页（夜间）](docs/liquid-glass/Settings-Dark.png) · [设置页（日间）](docs/liquid-glass/Settings-Light.png) · [游戏内助手展开效果](docs/liquid-glass/Overlay-Dark.png)

## Windows 正式版下载

- [安装包（DDHEX-Setup-0.2.3.exe）](https://github.com/ohoho395/DD-HEX/releases/download/v0.2.3/DDHEX-Setup-0.2.3.exe) · 适合常用电脑，安装后从开始菜单启动。
- [便携包（DDHEX-Portable-0.2.3.zip）](https://github.com/ohoho395/DD-HEX/releases/download/v0.2.3/DDHEX-Portable-0.2.3.zip) · 完整解压到可写目录，双击 `DD HEX.exe` 即可运行。
- [SHA-256 校验和（SHA256SUMS.txt）](https://github.com/ohoho395/DD-HEX/releases/download/v0.2.3/SHA256SUMS.txt)

面向 Windows 10/11 x64，已内置 Python 运行时与本地 OCR 模型。内置统计口径见 [数据来源](docs/DATA-SOURCES.md)，版本变更记录见 [更新日志](CHANGELOG.md)。

## 软件与数据更新

- **软件本体更新**：更新源为 **`ohoho395/DD-HEX`**。程序会定期检查 GitHub Releases，也可在设置页手动检查；发现新版本后可直接点击「立即更新」并查看下载进度。英雄、海克斯、装备等官方资料随软件版本更新。
- **统计数据自动同步**：默认开启（可在设置中关闭）。数据镜像 **`ohoho395/ddhex-data`** 每 6 小时自动同步 `czgreat/aramhex-data`，并自动构建单文件 `.pack.xz` 压缩包。客户端优先拉取 GitHub，遇网络波动自动回退至 jsDelivr CDN，支持单文件重试与失败退避；所有数据均经 SHA-256 校验，更新失败时自动保留并使用本地快照。
- **双模式界面与容错**：默认界面使用内置 Chromium（`QWebEngineView`，无需 Edge 或 WebView2），支持夜间 / 日间模式，内置快捷键设置与单卡刷新「识别中…」占位提示；若页面加载或渲染异常，自动回退到原生 Qt 界面。

## 独立版特性

- **独立身份与存储**：DD 图标、`DD HEX.exe`、安装 AppId、单实例、开机自启与 `%APPDATA%\DD HEX` 数据目录均与原版隔离；便携版将配置、日志与数据存放在程序同级 `userdata` 目录。
- **可调推荐口径**：设置中可自定义胜率数字显示、平滑强度（默认 300 局）、首选样本门槛（默认 1000 局），修改即时生效并保存；小样本与无数据状态会明确标注。
- **隐私与边界**：忽略原版云控缓存，禁用匿名编号、日志上传、远程调试与账号查分；拒绝使用原作者的程序或数据仓库更新软件。可在「设置 → 本地存储 → 清理截图」一键删除本地保存的选卡与调试截图。
- **数据免责**：统计数据来自部分对局样本，不代表全服，不保证预测结果；统计数据仅限非商业使用。
- **开发与发布流水线**：提供离线推荐演示、截图文件 OCR 排查入口与 Windows 原生 Qt/OCR 打包自检。正式 Windows 安装包与便携包发布至 GitHub Releases，手动测试构建在 Actions 保留 3 天。

## Windows 源码运行

环境要求：Windows 10/11 **64 位**，Python **3.13 64 位**。在仓库根目录打开 PowerShell：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m lolhex --demo --hero 提莫
.\.venv\Scripts\python.exe -m lolhex
```

游戏请使用**无边框或窗口化**模式。启动后可先搜索英雄核对数据；游戏前台会自动识别，未认出英雄时可手动搜索选择。关闭主窗口会最小化至托盘，从托盘退出才停止识别。默认不绑定快捷键，可在设置中自由录入或清空。

完整安装、首次使用、截图测试、EXE 打包与排查请参见 [Windows 使用与打包说明](docs/WINDOWS.md)；技术实现与验证见 [开发说明](docs/DEVELOPMENT.md)、[第一版实施记录](docs/FORK-IMPLEMENTATION.md)、[验证报告](docs/VERIFICATION.md)。

## 权利与来源

- 程序代码沿用 [MIT LICENSE](LICENSE)，完整保留原有 `Copyright (c) 2026 czgreat`。
- `lolhex/data/bundled/` 与镜像统计数据来自 [czgreat/aramhex-data](https://github.com/czgreat/aramhex-data)，遵守 [CC BY-NC 4.0](DATA-LICENSE-CC-BY-NC-4.0.txt)（**署名、附许可证、注明修改，仅限非商业使用**）。本版本原样保留内置统计文件，仅调整本地推荐参数与展示；不得用于收费版本、商业服务或变相商业用途。
- 第三方组件及腾讯 / Riot 游戏资料与图标权利说明见 [NOTICE.md](NOTICE.md) 与 [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES/README.md)。MIT 许可不会把统计数据或游戏素材变成可自由商业使用的资产。
- 本工具为非官方开源项目，与腾讯、Riot Games 无关。截图识别的技术方式不构成游戏规则许可或封禁风险保证。
- 本项目基于上游提交 `5b5d37da1c555c29d8a91499b13fc4f56ca6db14`（上游 1.1.9）。原文档备份：[上游 README](docs/UPSTREAM-README.md)、[上游开发说明](docs/UPSTREAM-DEVELOPMENT.md)（其原版服务与下载地址不适用于 DD HEX）。
