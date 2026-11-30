# 科研通 · LitLib

把本地文献库变成可检索、可打分、可被 AI 读懂的工作台。Windows 桌面应用，**全部数据留在本机**，不上传、不联网存储（除你主动配置的 AI / 文献检索接口）。

**[下载最新版](https://github.com/boxu-pku/Scihelper/releases/latest)** · 当前版本 `0.9.25` · Windows 10/11 x64

---

## 它是什么

做高压 / 冲击 / 动加载这类研究，文献是几千个 PDF 加一堆笔记，散在目录里。科研通把 `D:\我的文献库` 这种目录直接渲染成仪表盘：

- 每个 PDF 一张卡片，星级、状态、优先级、标签一点就改；
- 全文搜索同时覆盖日报、详解、简介、我的笔记和 **PDF 正文**，一篇论文的多处命中合并成一张卡；
- 每天自动去 Crossref / arXiv 检索新文献进「文献池」，按相关度打分后沉淀进库；
- AI 助手只在你的库里取证作答，结论带出处，不凭空编。

![文献库：卡片列表，点一张右侧出题录详情](docs/images/library.png)

## 功能

| 模块 | 能做什么 |
|---|---|
| **文献库** | 按主题浏览卡片；排序、状态/标签筛选；全文搜索（含 PDF 正文，逐页命中直达） |
| **文献池** | 每日检索候选池；★1–5 打相关度，≥3 留在池中并**增强后续检索**，≤2 归档；中文标题打头、英文原文垫底 |
| **工作台** | Markdown 笔记 × AI 深度详解双栏对照；文献矩阵（材料/压力/装置/诊断/结论）；块级翻译重排 |
| **阅读队列** | 手动策展，按优先级排序，读完永久计入成就 |
| **日报 / 矩阵** | 检索日报时间线；文献横向对比大表 |
| **探索笔记** | 一个主题一个 md，AI 条目带 〔AI〕 角标，跨主题全文搜索 |
| **引用导出** | GB/T 7714、BibTeX；DOI 引用关系图 |
| **AI 助手** | 工具调用式检索（库内取证、分页读 PDF），答案标注出处；支持多份 API 档案与额度/网络失败自动降级 |

![文献池：中文标题打头，英文原文小字垫底](docs/images/pool.png)

![工作台：AI 详解（一句话总结、摘要原文与中译）](docs/images/workbench.png)

常驻系统托盘、悬浮球、双击即有启动反馈（转圈光标 + 启动卡），二次启动只唤回已有窗口。

## 安装

1. 到 [Releases](https://github.com/boxu-pku/Scihelper/releases/latest) 下载 `LitLib-Setup-x.y.z.exe`（约 51 MB）。
2. 双击安装。**每用户安装，不需要管理员权限**，默认路径 `%LOCALAPPDATA%\Programs\ReKang\LitLib`。
3. 安装包只写程序目录，不碰你的文献库数据。

**依赖**：Windows 10/11 x64；界面渲染用系统 WebView2（Win11 自带，Win10 缺失时自动回退 Edge）。

**校验**：每个 Release 附带 `SHA256SUMS.txt`

```powershell
certutil -hashfile LitLib-Setup-0.9.25.exe SHA256
# 60C34071B989EAA801FAFB76A022038242038DC31B808C1922A2B54F0B287C74
```

## 从源码跑

**桌面版**（FastAPI + Vue 3 + pywebview，端口 8790 起）

```powershell
cd desktop
python launcher.py                 # 开发态启动
python launcher.py --headless      # 只起 HTTP 服务，浏览器访问 127.0.0.1:8790
```

**打包安装包**（Python 3.12 + Node 20+，PyInstaller onedir + Inno Setup）

```powershell
cd desktop
powershell -ExecutionPolicy Bypass -File _build\build_installer.ps1
# 依次：依赖检查 → 单元测试 → 前端构建 → PyInstaller → 产物自检 → ISCC → SHA-256
# -SkipFrontend 可跳过前端构建（前端没改时）
```

**发版**（构建 → 打 tag → 建 GitHub Release → 上传安装包与 SHA256SUMS）

```powershell
cd desktop
powershell -ExecutionPolicy Bypass -File _build\release.ps1
# 先改版本号：backend\main.py 的 version 与 _build\litlib.iss 的 MyAppVersion，两处必须一致
# -DryRun 只做检查不发版；-SkipBuild 复用现有安装包；-Draft 建草稿；-NotesFile 用现成说明
```

**老版网页版**（零第三方依赖，仅标准库，端口 8765–8780）

```powershell
python webapp\app.py
# 或双击 webapp\启动文献库浏览器.bat
```

## 仓库结构

```
desktop/        科研通桌面版：backend(FastAPI) + frontend(Vue3) + _build(PyInstaller/Inno) + manual(用户手册)
webapp/         老版网页版：stdlib http.server + static 前端资产，冻结维护
docs/           设计文档、升级方案、网页版使用说明
data/           运行期题录数据（refs.json、citedoi.json），本机生成、不进版本库（.gitignore）
.github/        CI
```

## 数据在哪

- 文献库本体：你指定的库根目录（PDF、日报、详解、笔记），软件不移动、不改名；
- 题录 / 用户数据：`data/refs.json`、`data/userdata.json`（两个版本共用，mtime 热重载 + 原子写，同时开也能互见）；
- 软件私有缓存：`data/desktop/`（PDF 全文页、Crossref 缓存），删掉即重建。

## 版本

版本号同步维护在两处：`desktop/backend/main.py` 的 FastAPI `version` 和 `desktop/_build/litlib.iss` 的 `MyAppVersion`。变更记录见 [Releases](https://github.com/boxu-pku/Scihelper/releases)。

## 许可

仓库尚未声明开源许可证（默认保留所有权利）。要复用代码请先联系作者。
