# 科研通 AI 助手：换用 OpenAI Agents SDK 的改造记录（2026-11-24，v0.9.0）

## 一、为什么要动

体验问题集中在三处，根因都在协议层与自研循环，不在模型本身。

| 现象 | 根因 |
|---|---|
| 经常返回空回复 / "空的 API 串" | 旧 harness 不带 `tools`，要求模型在自然语言里吐 `{"tool":…}`；`response_format=json_object` 只对 DeepSeek 域名下发，智谱/Ollama 无任何 JSON 约束。围栏、并列 JSON、解释性前缀、DSML 标记、空 `content` 全靠正则兜底 |
| 任务半截就结束 | `{"reply":""}` 空回复只容忍 2 次；`max_tokens=6000` 被思考占满时 `content` 为空 |
| 工具参数类型错 | 参数无 schema，`fn(**args)` 直接调用，int/bool/list 靠模型猜 |

另有一个硬 bug：`TOOLS` 字典里 `list_tasks` 重复定义两次。

## 二、方案取舍

评估了三条路，最终选 **B：保留领域层，替换协议与循环**。

| 路线 | 结论 |
|---|---|
| A 原地加固（自研循环 + 原生 tool_calls） | 治标不治本，循环/上下文/压缩仍要自己维护，终将被替换 |
| **B OpenAI Agents SDK** | **采用**。原生 function calling、Runner 循环、工具 schema、guardrails 现成；OpenAI 兼容端点即可接智谱与 DeepSeek，无需换 Key |
| C 嵌 LobeChat / Open WebUI | 自带 Node 后端与整套 UI，塞进 WebView2 桌面包成本高，库内护栏要在别人体系里重做 |
| Claude Agent SDK | 直连 Anthropic，现有智谱/DeepSeek Key 用不上；Managed Agents 是托管容器，不适合本机离线文献库 |

工具层、护栏、数据真源一律不动——这些是资产，不是包袱。

## 三、实现结构

| 层次 | 文件 | 职责 | 变化 |
|---|---|---|---|
| 工具层 | `backend/domain/agent_tools.py`（新，约 730 行） | 25 个 `@function_tool`、`Runtime`、`run_turn` | 新建 |
| 会话层 | `backend/domain/aichat.py` | 多会话、斜杠命令、自动化任务、压缩、审批事件、线程入口 | 1424 → 916 行，删掉 ~500 行死代码 |
| 前端 | `AIChat.vue` | — | **零改动**（消息协议、审批卡、活动条、工具卡结构全部保持） |

关键设计：

1. **schema 单一来源**：工具的参数与描述由类型注解 + docstring 生成，系统提示词里的工具清单也从同一张注册表渲染，不会出现"提示词说有一个工具、实际注册表里没有"。
2. **同步实现 + 线程池**：PDF 抽取、OCR、文件 IO 都是阻塞活，经 `asyncio.to_thread` 跑，不占事件循环。
3. **跨线程运行时**：回合在 daemon 线程里 `asyncio.run`，审批等 `threading.Event` 经 `asyncio.to_thread` 阻塞；前端 approve/stop 路由仍是普通变量写入。
4. **停止用 `BaseException` 派生**：`StopRequested` 穿透 SDK 的 `except Exception` 工具错误兜底，点停止即刻中断，而不是被当成一次工具失败后继续调下一个工具动文件。
5. **历史不伪造协议**：助手答复是纯文本，工具卡还原成一条 user 事实陈述。伪造 `assistant tool_calls` + `tool` 配对会让下一回合 ID 对不上而 400。
6. **两处 harness 语义保留**：
   - 一个工具没调就断言库的现状 → 打回一次。**只在无工具执行时重试**，已执行过工具的回合绝不重跑（否则写文件会重复执行）。
   - 空回复只在无工具时重试，连续两次才收尾。
7. **检索节制**：同问题最多换 3 次关键词，无命中就如实说没有，不穷举同义词、不逐目录扫。

## 四、实测

同一台机器、同一个 DeepSeek 档案：

| 场景 | 旧 harness | 新 harness |
|---|---|---|
| "库里某主题有几篇 PDF" | 无记录 | **1 次工具 / 2.0 秒**，答"8 篇 PDF" |
| "库里关于石英声速的文献有哪些" | 常空回复/半截 | **11 次工具 / 20.5 秒**，回复带期刊、卷页、详解文件名 |
| "金刚石声速"（库里没有） | 反复换词穷举 | 28 次工具 / 60 秒（加检索节制提示后应显著下降） |
| 停止 | — | 点停止后当轮立即收尾，写入"（已按你的要求停止。）" |

## 五、打包必做（血泪）

三件事缺任何一件，表现都是**窗口正常打开、后端 import 失败、端口不监听**（`console=False` 时看不到 traceback）：

1. `hiddenimports` 加 `collect_submodules("agents"/"openai"/"griffe")`；
2. `datas` 加 `copy_metadata("mcp"/"openai-agents"/"openai"/...)` —— agents 导入时用 `importlib.metadata` 校验依赖，缺 `mcp` 的 dist-info 会 `PackageNotFoundError`；
3. `datas` 加 `collect_data_files("agents"/"openai")` —— 运行时要读 `agents/sandbox/memory/prompts/*.md`。

诊断手法：复制 `litlib.spec` 改 `console=True` 构建，直接看 stderr。`agent_tools` 在 SDK 导入失败时会把原因打到 stderr。

另修：SDK 缺失时不能把 `class _Hooks(RunHooks)` 定义在模块级——基类是 `None` 会在 import 阶段炸掉整个后端。现改为条件定义。

## 六、回归

- `_build/test_ai_harness.py`：51 例，29 例实跑通过，22 例旧 JSON 协议用例标注 `skip` 保留作历史参考；新增 `AgentHarnessTests` 10 例覆盖工具注册/schema、历史还原、审批拒绝、停止传播、工具失败回填、依赖缺失兜底。
- `_build/smoke_packaged.py`：release 包通过（frontend、元数据写入、重启持久化、无控制台句柄）。
- 打包版经 API 实跑一轮：1 次 `list_topics` → 正确回答 18 篇 PDF。

## 七、后续

1. 智谱 GLM 实机验证（当前只配了 DeepSeek；需在 AI 设置里填智谱 Key 后跑一遍同样三问）。
2. 打包体积：135 MB（新增 agents/openai 依赖）。如需瘦身，可排除 `agents` 的 sandbox/mcp 相关子模块。
3. 问答能力仍缺 RAG 管线（检索→选篇→取证→带页码出处作答、无依据不答），这是下一阶段。
4. `requirements.txt` 已钉 `openai-agents>=0.25,<0.26`；SDK 升级需同步跑回归。
