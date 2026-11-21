# 科研通桌面版

与老浏览器版（上级目录 `app.py` + `启动文献库浏览器.bat`）**相互独立、可同时运行**：
- 端口错开（本软件 8790 起，老版 8765–8780），互不抢占；
- 数据真源共用：库根文件系统 + `文献库浏览器/data/refs.json` + `userdata.json`，
  两侧 mtime 热重载 + 原子写，修改互见（老版 load() 自 2026-08-23 起带 mtime 失效）；
- 软件私有数据（PDF 全文页缓存/crossref 缓存）在 `data/desktop/`，**删之即重建**。

## 使用

首次使用可从桌面「帮助 → 中文用户手册」进入图文教程，或直接打开[中文用户手册（PDF）](manual/科研通用户手册.pdf)和配套的[温度采样练习](manual/练习-温度采样.pdf)。

打开文献标题或工作台的「精读 PDF」可在本地阅读原件。全局检索的命中页码可直接打开对应的 PDF 物理页，阅读器支持选择文字、翻页、缩放和续读。字体、字符映射及解码资源随安装包提供。需要外部阅读软件时可点击「外部打开（WPS）」。

阅读位置位于 `<库根>/文献库浏览器/data/reading.sqlite3`，备份时请一并保存。首次打开一份 PDF 时才登记其身份。工作台改名后阅读位置随文件保留，同一路径换成内容不同的文件时会建立独立的阅读记录。

- 开发机：双击 `启动软件.bat`（或 `python launcher.py`）；无窗口模式 `python launcher.py --headless`
- **安装版（推荐分发）**：`desktop/dist/科研通_Setup.exe`（自带 Python 3.12 运行时）。
  双击后按中文向导安装，无需另装 Python；首次启动选择已有文献库或新建空库。
- 旧 `文献库软件_便携版_P4.zip` 为历史产物，不再用于新分发。

## 安装与数据位置

- 默认安装到 `%LOCALAPPDATA%\Programs\ReKang\LitLib`，仅当前用户，免管理员权限。
- 每用户库根配置：`%LOCALAPPDATA%\ReKang\LitLib\config.toml`。
- 文献、笔记、题录和待办始终保存在用户选择的库中；共享元数据位于
  `<库根>\文献库浏览器\data\`，不写安装目录。
- 升级安装不覆盖文献库；卸载只移除程序，默认保留文献库和上述配置。
- 主界面使用 WebView2；安装向导检测不到时会给出微软官方下载提示。
- 安装包未做商业代码签名，首次运行可能出现 SmartScreen 提示；分发时请同时提供
  `科研通_Setup.exe.sha256.txt` 中的校验值。

## 功能（对齐老版全部）

仪表盘 / 主题浏览（卡片·紧凑·表格三视图）/ 全部文献 / 全局检索（按文献合并条目，
详解·笔记·翻译·资料·PDF 正文归并一卡；2026-11-07 扩为全库范围：任意类型文件名
检索＋全库 PDF 全文——学习资料/2026lecture/出版图表库等均可搜，结果分文献·文档·
文件三区，未建索引 PDF 一键构建）/ 文献池（五页签+主题筛选+相关度+标记）/
工作台（题录编辑·六样式引用复制·改名迁移·笔记·删除）/ 引用导出（bib/ris/csl-json/
参考文献表）/ 探索笔记（查看·编辑·乐观锁）/ 手动待办（分类·紧急度·截止提醒·
结果链接·置顶悬浮小窗）/ 速记·想读 / 问题反馈（独立页）/ 学习资料 /
拖拽 PDF 入库 / 文献删除＋回收站（还原/彻底删除，三视图与重复条目页均可删）/
亮暗双主题（Ctrl+K 检索）/

**✨ AI 梳理（2026-11-09，软件内闭环，不依赖任何外部 AI 会话）**：
工具→AI 设置配置 OpenAI 兼容 API（智谱/OpenAI/DeepSeek/本地 Ollama 预设；
Key 只存本机用户目录，界面脱敏）后，收件箱页「AI 梳理」一键逐篇：提取 PDF 全文
→ LLM 按各主题内容简介的收录判据归类 → 按库内惯例重命名（作者姓 年份 - 中文
关键词.pdf）挪入主题文件夹 →（完整模式）撰写 2500 字级详解 md + 内容简介节 →
登记总索引表格与更新日志 → 播种 refs 题录（DOI 走 Crossref 权威题录）→ 核销
收件箱条目。轻量模式跳过详解。逐篇进度/归类理由/失败原因实时展示；扫描版无
文本层、主题幻觉等自动兜底（不命中现有主题一律进 _待分类，不自动建新主题）。
原「外部 AI 提示词」按钮保留为回退通路。

## 开发

```bash
cd desktop
python -m pip install -r requirements.txt
python launcher.py --headless                 # http://127.0.0.1:8790
cd frontend && npm install && npm run dev     # 前端 dev（代理 /api→8790）
cd frontend && npm run build                  # 产物 → ../frontend_dist（提交入库）
python -m backend.audit                       # 新老后端对齐审计（须老版 8765 在跑）

# Windows 安装包一键构建（需 uv、Node.js、Inno Setup 6）
powershell -NoProfile -ExecutionPolicy Bypass -File _build\build_installer.ps1
# 仅构建 onedir、不编译安装器：在命令末尾加 -SkipInstaller
```

## 结构

```
backend/
  main.py        FastAPI 装配（API + /static 老版静态 + frontend_dist 新前端）
  config.py      TOML 配置 + 库根多锚点探测（markers：文献PDF/我的笔记）
  urlguard.py    出网 SSRF 防护（仅 http/https；拒内网/环回/保留/CGNAT）
  litjson.py     老版 JSON 分隔符逐字节复刻（审计口径）
  safepath.py    库内路径防穿越
  audit.py       新老后端对齐审计（GET 逐字节 + POST 无损 + 完整性）
  domain/        老版八个领域模块移植（逻辑零改动：路径常量改 config、包内导入、
                 pathlib 写法、Crossref 走 urlguard、缓存隔离 data/desktop/）
                 ＋ inbox（收件箱）/ ai（OpenAI 兼容客户端＋AI 梳理引擎，2026-11）
  routers/       api_get（20 GET）/ api_post（19 POST）/ files（/open /file/ /jimg/）
                 ＋ tasks / topics / inbox / rn / ai（/api/ai/*）
frontend/       Vue 3 + Vite（views 11 页 + components + cite.js + store）
frontend_dist/  构建产物（提交入库，无 Node 环境可跑）
launcher.py     pywebview(WebView2) 窗口 + uvicorn 线程；首启选库；--headless；失败弹窗
_build/         图标 + PyInstaller spec + Inno Setup 脚本 + 一键构建/隔离测试
dist/           onedir、科研通_Setup.exe 与 SHA-256 文件（.gitignore 排除）
```

## macOS 版（跨平台）

软件已平台抽象化：`backend/platform.py` 是统一门面，`platform_win.py` / `platform_mac.py`
分别是 Windows 与 macOS 实现，业务代码不再直接碰 Win32。前端（Vue 静态资源）与后端
核心（FastAPI/domain）两平台共用；pywebview 在 macOS 用系统自带 WKWebView，无需额外控件。

**构建（必须在 macOS 上，PyInstaller 不能交叉编译）：**

```bash
cd desktop
bash _build/build_macos.sh            # 产出 dist/科研通.app + dist/科研通_macOS.dmg
# 本地开发验证（源码运行）：
.venv-build/bin/python launcher.py --headless
```

构建脚本自动装依赖、按需重新构建前端、生成 `.app`（ad-hoc 签名）与 DMG。
分发给他人前需 Developer ID 签名 + 公证（notarization）以绕过 Gatekeeper：

```bash
SIGN_IDENTITY="Developer ID Application: 你的名字 (TEAMID)" bash _build/build_macos.sh
```

**云端构建（无需本地 Mac）：** 推送 `v*` 标签或在 Actions 手动触发
`.github/workflows/build-macos.yml`，用 `macos-14` runner 构建，产物上传 Artifact；
带标签/勾选 release 时自动发到 GitHub Release。下载的 DMG 若被 Gatekeeper 拦截，
右键→打开即可（未公证的 ad-hoc 签名属正常现象）。

**平台能力对照：**
- 配置目录：Windows `LOCALAPPDATA` / macOS `~/Library/Application Support/ReKang/LitLib`
- 文件/目录对话框：Windows WinForms PowerShell / macOS AppleScript
- 打开文件：Windows WPS 优先 / macOS WPS 或系统默认程序
- 悬浮窗置顶：pywebview `on_top`（两平台共用）
- 开机自启：Windows HKCU Run / macOS launchd plist
- 图标：Windows `.ico` / macOS `.icns`

## 已知边界（详见《软件化升级方案_2026-10-26.md》注记）

- 安装包采用 PyInstaller **onedir + Inno Setup**，构建环境固定 Python 3.12；
  不再依赖 Python 3.14 下不稳定的打包路径，也无须追求单文件 exe。
- SQLite FTS 全文索引：pdftext 页缓存已等价可用，FTS 为性能增强，列为后续项；
- 探索笔记编辑为 textarea+预览（老版 Vditor 富编辑等价功能，富文本增强为后续项）。
