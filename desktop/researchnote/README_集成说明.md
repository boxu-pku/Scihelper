# ResearchNotebook 集成说明（文献库浏览器·探索笔记宿主）

2026-11-02 起本目录由文献库浏览器桌面版托管：探索笔记页默认嵌入
ResearchApp 工作台（iframe），经典 md 笔记保留为第二模式。

## 运行方式
- 端口：工作台 http://127.0.0.1:3782/workbench ／ API http://127.0.0.1:8001/api/v1
- 数据目录：`研究文献库/ResearchNotebook数据/`（RESEARCHAPP_DATA_DIR 指定）
- 由主程序 `POST /api/rn/start` 按需 detached 拉起（`.venv/Scripts/python -m
  backend.researchapp.cli start --host 127.0.0.1 --web-port 3782 --api-port 8001`，
  cwd=本目录），日志：`rn_embed.log`；`GET /api/rn/status` 探测。
- 依赖未装 llama-index-core（懒加载设计）：混合检索自动降级 SQLite BM25。

## 新机部署（venv/node_modules 不随包分发）
```bash
cd desktop/researchnote
python -m venv .venv
.venv/Scripts/python -m pip install "SQLAlchemy>=2.0.36,<2.1" "alembic>=1.14,<2" \
  "pydantic>=2.7,<3" "keyring>=25,<26" "fastapi>=0.115,<1" "uvicorn[standard]>=0.30,<1" \
  "httpx>=0.27,<1" "pypdf>=5,<7"
.venv/Scripts/python -m pip install --no-deps -e .
RESEARCHAPP_DATA_DIR=<库根>/ResearchNotebook数据 .venv/Scripts/python -m backend.researchapp.cli init
```
前端产物已随包（dist/）；如需重建：`npm ci && npm run build`。

## 上游
源码来自库根 ResearchNotebook-source.zip（ResearchApp 2.0.0a1，本机优先科研
工作台）。修改上游代码前请先读其 README 与 THIRD_PARTY.md。
