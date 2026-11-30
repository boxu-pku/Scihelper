# 科研通桌面版

与老浏览器版（`../webapp/app.py` + `../webapp/启动文献库浏览器.bat`）**相互独立、可同时运行**：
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
每个连接独立保存 Base URL、Key 与模型目录，保存新厂商不会覆盖旧厂商；Key 只存本机用户目录，
界面逐个脱敏）后，收件箱页「AI 梳理」一键逐篇：提取 PDF 全文
→ LLM 按各主题内容简介的收录判据归类 → 按库内惯例重命名（作者姓 年份 - 中文
关键词.pdf）挪入主题文件夹 →（完整模式）撰写 2500 字级详解 md + 内容简介节 →
登记总索引表格与更新日志 → 播种 refs 题录（DOI 走 Crossref 权威题录）→ 核销
收件箱条目。轻量模式跳过详解。逐篇进度/归类理由/失败原因实时展示；主题幻觉等
自动兜底（不命中现有主题一律进 _待分类，不自动建新主题）。原「外部 AI 提示词」
按钮保留为回退通路。

**✨ AI 助手（对话式，2026-11-10；2026-11-24 对齐 Zcode 的 agent 语义）**：
顶栏「✨ AI 助手」右抽屉，自然语言指挥；多会话、⚡压缩、斜杠命令、自动化任务
（内置「整理收件箱」）。权限模式两档（输入框下方，Zcode 式）：

- **🔒 逐条确认**（默认）：写操作先弹确认卡，3 分钟不响应视为拒绝；
- **🔓 完全访问**：写操作直接执行，**护栏不变**。

工具面（对标 Zcode 的 Read/Write/Edit/ls/mv/mkdir，全部限定库内）：
查文献/主题/题录、`read_pdf`（任意页，扫描页自动走系统 OCR）、`read_file`、
`list_dir`、`write_file`/`edit_file`（仅 md/txt/bib/tex/csv/ris，落盘前自动备份）、
`append_file`（末尾追加一节；给内容简介加节首选）、`move_path`、`make_dir`、`create_topic`、
`trash_path`（只进回收站，没有永久删除；只用于压缩包等非文献杂物）、
`undo_moves`、`sort_inbox`（后台批次，`hints` 指定主题、`light_ids` 让书籍只归位）、
`wait`、待办读写。

harness 架构（2026-11-24 换用 OpenAI Agents SDK，见下节「agent harness 迁移」）：
顶栏「✨ AI 助手」右抽屉，自然语言指挥；多会话、⚡压缩、斜杠命令、自动化任务
（内置「整理收件箱」）。权限模式两档（输入框下方，Zcode 式）：

- **🔒 逐条确认**（默认）：写操作先弹确认卡，3 分钟不响应视为拒绝；
- **🔓 完全访问**：写操作直接执行，**护栏不变**。

工具面（对标 Zcode 的 Read/Write/Edit/ls/mv/mkdir，全部限定库内，25 个）：
查文献/主题/题录、`read_pdf`（任意页，扫描页自动走系统 OCR）、`read_file`、
`list_dir`、`write_file`/`edit_file`（仅 md/txt/bib/tex/csv/ris，落盘前自动备份）、
`append_file`（末尾追加一节；给内容简介加节首选）、`move_path`、`make_dir`、`create_topic`、
`trash_path`（只进回收站，没有永久删除；只用于压缩包等非文献杂物）、
`undo_moves`、`sort_inbox`（后台批次，`hints` 指定主题、`light_ids` 让书籍只归位）、
`wait`、待办读写。

### agent harness 迁移（2026-11-24：自研 JSON 协议 → OpenAI Agents SDK）

**病因**：旧 harness 不带 `tools`/`tool_calls`，靠模型在自然语言里吐 JSON，再由正则取
首尾大括号解析；`response_format` 只对 DeepSeek 域名下发，智谱/Ollama 没有任何 JSON
约束。围栏文字、并列 JSON、DSML 标记、空 `content`、参数类型错全都落在解析层——这就是
「返回很多空 API 串」的来源。手写循环另有一套自己的上下文裁剪与预算。

**改法**：协议层与循环交给 SDK，领域逻辑与护栏一条不动。

| 层次 | 文件 | 职责 |
|---|---|---|
| 工具层 | `domain/agent_tools.py` | 26 个 `@function_tool`（schema 由类型注解＋docstring 生成）、`Runtime`（审批/停止/活动跨线程注入）、`run_turn`（Runner 调用） |
| 取证层 | `domain/evidence.py` | 段落级 BM25（切块/分词/打分/持久化），给 `search_evidence` 供数；零新依赖 |
| 会话层 | `domain/aichat.py` | 多会话持久化、斜杠命令、自动化任务、压缩、审批事件、`_turn` 线程入口 |
| 模型 | `config.ai_cfg()` | 智谱/DeepSeek 都走 OpenAI 兼容 `chat/completions`；智谱思考开关经 `ModelSettings.extra_body` 下发 |

要点：

- **原生 function calling**：模型直接产出 `tool_calls`，SDK 按注册 schema 校验参数，
  不再有"解析失败"这一层；工具失败回填成结果让模型自己修，不炸回合；
- **Runner 管循环**：`max_turns=40`；停止用 `StopRequested(BaseException)` 穿透 SDK 的
  `except Exception` 兜底，用户点停止即刻中断而不是被当成一次工具失败继续跑；
- **跨线程运行时**：回合跑在 daemon 线程的独立事件循环里（`asyncio.run`），审批等
  `threading.Event` 经 `asyncio.to_thread` 阻塞、不卡事件循环；前端协议一字未改；
- **历史不再伪造协议**：助手答复是纯文本、工具卡还原成一条 user 事实陈述。伪造
  `assistant tool_calls` + `tool` 配对会让下一回合 ID 对不上而 400；
- **两个保留的 harness 语义**：①没调过任何工具就断言库的现状 → 打回一次（只在无工具
  执行时重试，**绝不重跑已执行过工具的回合**，否则写文件会重复）；②空回复：无工具、
  或**只读回合**（没动过文件）才允许重跑一次，动过写操作就绝不重跑；
- **检索节制**：同问题最多换 3 次关键词，无命中就如实说没有，不穷举同义词、不逐目录扫。
  真模型实测从 28 次工具/60 秒降到 1 次工具/2 秒（问"某主题几篇 PDF"）。

**取证问答**（`search_evidence`，2026-11-24 第 3 期）：

- 问"某材料某量是多少""这篇怎么说"时走 `search_evidence` 而不是 `search_library`：
  它返回带**文件名＋页码＋分数**的原文片段，粒度到段而不是到页；
- 排序有四个先验：目录块建索引时就丢掉（点线/点空格都认）、文件名命中 ×1.35、
  区段降权（`文献PDF/` > `PHD_thesis/` > `学习资料/`）、**中英术语映射**——内置约 90 个
  高压物理词，另从库内「中文（English）」括注自动学 bigram 键，解决"中文提问、英文原文
  搜不到"这个最致命的问题（此前问「石英声速」，Li 2018 原文一条都进不了前四）；
- 作答约束写在系统提示词 2c：每条数值挂真实命中的「《文件名》第 N 页」，文件名/页码
  只能照抄检索结果，证据不足明说"库里没有"，多篇冲突并列给条件不私自选边；
- `_evidence_gap()`：查了证据却没写任何真实出处 → 打回一次（只读回合才打回）；
- 索引落盘 `data/desktop/evidence/index.pkl`，按缓存文件签名失效。本机实测：312 篇 /
  100672 块 / 202188 terms，首次建 9 秒，查询 0.15–0.45 秒；「石英声速」前四是
  Sun 2021、McCoy 2019、Li 2018（两段），全是英文原文。

**打包必做**（否则打包版一用 AI 就失败，2026-11-24 实测复核）：

1. `hiddenimports` 加 `collect_submodules("agents"/"openai"/"griffe")`；
2. `datas` 加 `copy_metadata("mcp"/"openai-agents"/...)` —— agents 导入时用
   `importlib.metadata` 校验依赖，缺 `mcp` 的 dist-info 会 `PackageNotFoundError`；
3. `datas` 加 `collect_data_files("agents"/"openai")` —— 运行时要读
   `agents/sandbox/memory/prompts/*.md`。

三件缺任何一件，表现都是：**窗口正常打开、后端 import 失败、端口不监听**（`console=False`
时看不到 traceback）。打包版出问题先用 `console=True` 的临时 spec 跑一遍看 stderr；
`agent_tools` 在 SDK 导入失败时会把原因打到 stderr，并把 `sdk_ready()` 报给前端。

回归：`_build/test_ai_harness.py`（假库，60 例：38 例实跑 + 22 例旧协议用例标注跳过；
构建脚本自动跑）；真模型实测：`_build/e2e_ai_real.py`；界面冒烟：`_build/smoke_ai_chat.py`。
打桩测试测不出真模型的失误（重复登记、把扫描节选当重复件回收），改 agent 后两样都要跑。

**上下文预算**（`aichat.py`）：`_SEND_HISTORY=400` 条 / `_HISTORY_CHARS=600000` 字符，历史回合的
工具结果只留前 `_PAST_TOOL_CHARS=4000` 字；`model_settings` 的 `max_tokens=65536`。

⚠ 两条被实测纠正的判断（都是 2026-11-24）：
1. **上下文别再随便收**。DeepSeek 是 1M，此前为修空回复把窗口收到 40k 字符是误诊；
2. **空回复的真因是 `max_tokens=8000`**。它是**生成**上限，思考 token 也算进去——复杂回合
   里思考就能吃光 8000，content 自然为空。放宽到 65536 后同类回合正常出结果。

**流式与思考过程**（`/api/ai/live`）：`run_turn` 走 `Runner.run_streamed`，把
`response.reasoning_summary_text.delta`（思考）与 `response.output_text.delta`（正文）经
`on_delta` 累积进 `_state["live"]`；前端 350ms 轮询该端点，`seq` 未变不重渲染。思考随消息
留存（上限 `_REASONING_STORE=4000` 字），可在气泡上展开回看。

**库外文献检索**（`literature.py`，2026-11-24 第 4 期）：Crossref（期刊 DOI）+ arXiv（预印本）
+ Unpaywall（合法 OA 全文）。工具 `search_online` / `fetch_paper` / `watch_add` / `watch_list` /
`watch_run`。每日订阅存 `data/desktop/lit_watch.json`，启动后后台线程跑当天未跑过的，结果写
`_文献收件箱/每日检索/YYYY-MM-DD.md`。

- **Google Scholar / Web of Science 不能直连**：前者无开放 API，后者要机构订阅 + Clarivate key。
  Crossref 覆盖同样的期刊 DOI 池，如实这么讲；别声称能查它们。
- **Crossref 两个坑**：加 `sort=published` 会把相关性排序整个顶掉（返回《水液压系统速度响应》
  这种），只用 `filter=from-pub-date`；`type=peer-review` 的「Review for "..."」要过滤，
  同一篇会有三条。
- **Unpaywall 的 email 必须真实格式**，`test@example.com` 会被 422 拒。

其余 harness 要点（2026-11-24 前一轮重做的部分，仍然有效）：

- **做完再回复**：系统提示词要求把事做完才给最终回复；等待与查进度不占轮次；
- **后台批次结束自动唤醒**：`sort_inbox` 启动后 AI 即可结束；批次结束时结果卡
  送回发起会话并自动起一回合汇报，失败的条目由 AI 用工具自行收尾；
- **不重复登记**：批次结果里写明梳理器已自动登记了什么；内容简介/总索引是"标题即
  条目"的文件，`edit_file`/`append_file` 里引入文件中已有的标题行会被拒绝并教正确写法
  （真模型实测会把相邻条目的标题复制重）；
- **历史保真**：用户当前请求置顶不被挤出窗口；上下文按条数与字符双预算裁剪；
- **停止**：处理中可随时点「■ 停止」，也能解开等待确认的回合；
- **右下角工作状态（0.8.1）**：AI 思考、执行工具或压缩会话时，发送按钮显示转圈与「处理中/压缩中」；
- **顶栏实时徽标**：抽屉关着也看得到 AI 在干什么（数据来自 `/api/ai/activity`，3 秒一刷）；
- **历史≠现状**：对话里早于本轮的记录都标成「历史记录 11-20 15:55｜…」并带发生时间；
  AI 一个工具没调就断言库的现状（或自动化任务发出的回合没动工具就收尾）时，系统打回
  一次并要求先核实——真模型曾凭四天前"批次进行中 4/11"的旧卡片答复"已在后台运行，无需操作"；
- **多厂商配置库（0.8.0）**：底部模型下拉按厂商分组，选项同时绑定连接档案与模型；远程
  `/models` 只做并集，失败不清空已存目录；AI 回合、压缩或梳理批次运行中禁止切换；
- **扫描版不判死**：梳理管线对无文本层 PDF 先做系统 OCR（Windows 自带 Windows.Media.Ocr，
  零新依赖；短文档整本识别，长文档只认开头并如实标注未通读），识别不出再仅凭题录归位；
- **可撤销**：移动/回收全部记入 `data/ai_backup/_moves.jsonl`，`undo_moves` 按日志
  撤回；覆盖/改动前的原文备份在 `data/ai_backup/files/`（镜像库内路径，每文件 5 份）；
- **禁区**（与权限模式无关）：只接受库内相对路径；隐藏项不可见不可写；
  `文献库浏览器/`（程序与数据）只读；收件箱索引只能经收件箱工具改；库根顶层条目
  不可移动/回收；主题文件夹只能在 `文献PDF/` 内改名；移动不覆盖同名目标。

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
                 ＋ aichat（对话助手 harness）/ ailib（AI 库内文件工具＋护栏）/ pdfocr（扫描版 OCR）
  routers/       api_get（20 GET）/ api_post（19 POST）/ files（/open /file/ /jimg/）
                 ＋ tasks / topics / inbox / rn / ai（/api/ai/*）
frontend/       Vue 3 + Vite（views 11 页 + components + cite.js + store）
frontend_dist/  构建产物（提交入库，无 Node 环境可跑）
launcher.py     pywebview(WebView2) 窗口 + uvicorn 线程；首启选库；--headless；失败弹窗
_build/         图标 + PyInstaller spec + Inno Setup 脚本 + 一键构建/隔离测试
                 （test_install_config.py、test_ai_harness.py；e2e_ai_real.py 为真模型手动实测）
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
