# ResearchNotebook 源码分享版

ResearchNotebook（源码中的产品名为 ResearchApp）是一个本机优先的科研工作台，包含研究方向、科研记录、AI 写作、知识中心、学习空间与交互式书本等功能。

本包面向源码交流与二次开发，包含前端、后端、测试、构建配置和静态资源。原项目的项目书、架构文档、复现报告、用户数据、依赖目录、构建产物及缓存均未收录；`THIRD_PARTY.md` 与许可证文件作为源码发行所需的法律声明保留。`guide/` 与 `examples/` 中的文档是为此分享包新编写的简要示例。

## 环境要求

- Node.js 20.19 或更高版本
- Python 3.11 或更高版本
- macOS、Linux，或具备等效命令行环境的 Windows

## 快速启动

在项目根目录执行：

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[server,test]'
npm ci
npm run researchapp:init
npm run dev
```

Windows 可将 Python 命令替换为 `.venv\Scripts\python -m ...`。

开发服务启动后访问：

- 工作台：`http://127.0.0.1:5173/workbench`
- FastAPI：`http://127.0.0.1:8001/api/v1`
- 旧版兼容入口：`http://127.0.0.1:5173/legacy`

如需修改端口或模型服务地址，可复制 `.env.example` 为 `.env` 后按实际情况调整。不要把 API 密钥写入 `.env.example` 或提交到源码仓库；应用通过操作系统钥匙串管理模型密钥。

## 本机生产模式

```bash
npm run start
```

该命令会构建前端并启动本机服务，工作台默认位于 `http://127.0.0.1:3782/workbench`。按 `Ctrl-C` 可停止相关进程。

## 常用检查

```bash
npm run typecheck
npm run test:legacy
npm run test:ui
npm run test:backend
npm run build
```

端到端测试需要先安装浏览器：

```bash
npx playwright install chromium firefox webkit
npm run test:e2e
npm run test:e2e:cross-browser
```

说明：`npm test` 中的 `repo:footprint` 与部分发布检查依赖 Git 元数据。ZIP 分享包不包含 `.git`，因此未初始化 Git 的解压目录请优先使用上面的独立检查命令。

## 数据位置

默认运行数据保存在用户主目录的 `~/.researchapp/`，不会写入源码目录。备份可执行：

```bash
npm run researchapp:doctor
npm run researchapp:backup
```

## 目录速览

```text
src/                 React / TypeScript 前端
backend/researchapp/ FastAPI、SQLite 与领域服务
backend/tests/       后端测试
server/              开发服务与旧版 Node 兼容服务
test/                旧版及纯前端逻辑测试
e2e/                 Playwright 端到端测试
scripts/             构建、校验与维护脚本
public/              图标、字体许可证等静态资源
packaging/           发行配置与依赖许可清单
guide/               本分享包新增的源码导览
examples/            本分享包新增的虚构内容示例
```

更具体的源码入口见 `guide/源码导览.md`。
