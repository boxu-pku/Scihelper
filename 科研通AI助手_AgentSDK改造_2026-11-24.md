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
3. ~~问答能力仍缺 RAG 管线~~ → 已在 v0.9.1 完成，见下节。
4. `requirements.txt` 已钉 `openai-agents>=0.25,<0.26`；SDK 升级需同步跑回归。

---

# 第 3 期：库内取证问答（v0.9.1）

## 八、旧检索为什么答不了"某材料某量是多少"

`pdftext.search` 的做法是：空格分词 → 要求**所有词出现在同一页** → 按目录顺序凑满 limit 就返回。四个毛病直接导致问答不可用：

| 毛病 | 后果 |
|---|---|
| 中文不分词，整串子串匹配 | 「石英声速」查得到，「石英 的声速」查不到 |
| 无打分，按扫描顺序凑数 | 真正相关的那页可能根本没进结果 |
| 页级粒度 | 整页塞给模型，噪声大，页码只能算"某页" |
| 纯中文词去匹配英文原文 | **最致命**：库里 PRL/PRB 原文是英文，中文提问一条都搜不到 |

最后一条是实测撞出来的：问「石英声速」，Li 2018（标题里就有 Quartz 和 sound velocity）**一条都进不了前四**——不是排序问题，是词对不上。

## 九、evidence.py 做了什么

`backend/domain/evidence.py`（零新依赖，纯标准库）：

1. **切块**：逐页按行聚成 ~260 字带页码的 chunk，`CHUNK_MAX=520` 硬切，<30 字的碎块丢弃。
2. **分词**：中文按 bigram（连续中文段切 2 字一片），英文/数字按词元，全小写。
3. **BM25**：`k1=1.5, b=0.75`，候选取「命中任一 term」的并集，按命中词数粗筛 500 条再精排；同篇限条数保证多样性。
4. **四个排序先验**（每一个都是被实测逼出来的）：
   - **目录块过滤**：点线点数 ≥16 或开头是「目录/Table of Contents」→ 建索引时就丢掉。目录块词条密集，最容易被 BM25 顶到第一。实测「MgO 声速 冲击」top1 曾是「4.4 推荐的理论计算工作流 .....」，「温稠密物质 电导率」top1 是 Word 导出的「4.6 小结 . . . . .」（点间带空格，单独正则）。共滤掉 2458 块。
   - **文件名加权** `TITLE_BOOST=1.35`：正文里谈某主题的报告，未必是写该主题的那篇。
   - **区段降权**：`文献PDF/` 1.0 > `PHD_thesis/` 0.92 > `学习资料/` 0.85 > 其它 0.75。只调排序不排除文件——问「年报里有什么」照样搜得到。
   - **中英术语映射**：内置约 90 个高压物理高频词（石英→quartz、声速→sound velocity、斯石英→stishovite…），外加**从库内文档自动学**「中文（English）」括注对（461 个 bigram 键）。学习时对学到的词连同其 2 字后缀一起记，因为正则只能从最左贪婪匹配，「，测了声速（sound velocity）」会整段吃成「测了声速」。
5. **索引持久化**：按全部缓存文件的 `(路径, mtime_ns, size)` 签名失效，落盘 `data/desktop/evidence/index.pkl`，原子替换。

## 十、实测

全库 312 篇、**100672 块**、202188 terms，首次构建 **9 秒**，之后查询 **0.15–0.45 秒**。

| 查询 | 结果 |
|---|---|
| 石英声速 | Sun 2021 p6 / McCoy 2019 p13 / Li 2018 p3、p1 —— 全是英文原文 |
| MgO 声速 冲击 | McCoy 2019 p15 / Chen 2024 p2 / Huff 2023 p73 |
| 温稠密物质 电导率 | 高畅博士论文 p121（EBTP 程序）、p128（铍电导率） |
| Hugoniot 弹性极限 | McWilliams 2008 p100、p103 |

端到端（真实 DeepSeek + 真实库）：

- 问「Li 2018 测的石英 Hugoniot 声速大概多少？给出处」→ **12 次工具 / 32.8 秒**，回复给出压力段、密度段、与 KD 模型的偏差区间，每条都挂《文件名》第 N 页；并主动声明"论文正文没有逐点数值表，我不能从曲线上替你读出精确数"。
- 问「库里有温稠密物质电导率吗？谁说的、第几页」→ **6 次工具 / 17.4 秒**，找到 Guarguaglini 2021（SiO₂ 双冲击）与高畅论文，给出 6×10⁴ S·m⁻¹、η≈13 m²·s⁻¹ 等数值及页码。

## 十一、harness 层的两条约束

1. 系统提示词新增 **2c 取证流程**：具体物理问题必须走 `search_evidence`（不是 `search_library`）；每个数值/结论挂真实命中的「《文件名》第 N 页」；文件名与页码只能照抄检索结果，不许自己拼；证据不足明说"库里没找到"，不许用常识补；多篇冲突时并列给出各自条件，不私自选边。
2. `_evidence_gap()`：本轮查了证据但答复里没落到任何真实文件名/页码 → 打回一次。**只在只读回合生效**——打回等于把 Runner 重跑一遍，动过写操作就绝不重跑。

## 十二、回归与版本

- `test_ai_harness.py`：59 例（新增 `EvidenceTests` 8 例：分词、切块页码、目录过滤、术语学习、出处格式、空结果语义、提示词约束、打回判据；工具数断言 25→26）。
- 版本 0.9.1：`backend/main.py`、`_build/litlib.iss`、`frontend/src/views/Help.vue`。
- 新工具 `search_evidence(query, limit=8, per_paper=2, only=)`，参数 `only` 用于"只在这篇里找"，核对原文时避免跨篇串味。

## 十三、还差什么

1. **智谱 GLM 仍未实机验证**——用户日常用智谱，但配置里只有 DeepSeek。
2. 长文档块数归一：年报、书籍单篇可达 4500 块，靠区段降权压制，未做块数归一。
3. 语义检索仍缺：同义改写（「测声速的实验」vs「声速测量实验」）靠 bigram 会漏，真要做需向量库，代价是依赖和体积。

