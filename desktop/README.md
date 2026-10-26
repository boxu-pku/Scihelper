# desktop — 文献库桌面版（软件）

与老浏览器版（上级目录 `app.py` + `启动文献库浏览器.bat`）**相互独立、可同时运行**：
- 端口错开（本软件 8790 起，老版 8765–8780），互不抢占；
- 数据真源共用且双向热重载：库根文件系统 + `文献库浏览器/data/refs.json` + `userdata.json`
  （P1 落地 store 适配层：mtime 感知重载 + 原子写，两侧修改互见）；
- 本软件私有数据（SQLite 全文索引/日志）在 `data/desktop/`，**删之即重建**，不影响老版。

## 开发

```bash
cd desktop
python -m pip install -r requirements.txt     # 一次性
python launcher.py --headless                 # 只起服务（开发/自动校验用）→ http://127.0.0.1:8790
python launcher.py                            # 完整桌面窗口（WebView2）
cd frontend && npm install && npm run dev     # 前端开发服务器（代理 /api 到 8790）
```

## 构建

```bash
cd frontend && npm run build    # 产物输出到 ../frontend_dist（提交入库，无 Node 环境也能跑软件）
```

## 目录

```
backend/          FastAPI 应用（routers/services/repo/domain 分层，P1 起填充）
frontend/         Vue 3 + Vite 工程（P2 起重写 UI）
frontend_dist/    前端构建产物（提交入库）
launcher.py       桌面启动器（pywebview 窗口 + uvicorn 服务线程）
config.toml       配置（端口/窗口/路径）
```

`data/desktop/`（软件私有：SQLite 全文索引/日志/私有状态）在 P1 store 首次使用时自动创建，
已在 .gitignore 排除；删除该目录即整体重建，不影响文献数据与老版。
