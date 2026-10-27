# 文献库桌面版（软件）

与老浏览器版（上级目录 `app.py` + `启动文献库浏览器.bat`）**相互独立、可同时运行**：
- 端口错开（本软件 8790 起，老版 8765–8780），互不抢占；
- 数据真源共用：库根文件系统 + `文献库浏览器/data/refs.json` + `userdata.json`，
  两侧 mtime 热重载 + 原子写，修改互见（老版 load() 自 2026-08-23 起带 mtime 失效）；
- 软件私有数据（PDF 全文页缓存/crossref 缓存）在 `data/desktop/`，**删之即重建**。

## 使用

- 开发机：双击 `启动软件.bat`（或 `python launcher.py`）；无窗口模式 `python launcher.py --headless`
- 便携版：`desktop/dist/文献库软件_便携版_P4.zip`（35MB，自包含 Python 运行时），
  解压到「研究文献库」内/旁，双击 `start_litlib.bat`

## 功能（对齐老版全部）

仪表盘 / 主题浏览（卡片·紧凑·表格三视图）/ 全部文献 / 全局检索（按文献合并条目，
详解·笔记·翻译·资料·PDF 正文归并一卡）/ 文献池（五页签+主题筛选+相关度+标记）/
工作台（题录编辑·六样式引用复制·改名迁移·笔记·删除）/ 引用导出（bib/ris/csl-json/
参考文献表）/ 探索笔记（查看·编辑·乐观锁）/ 手动待办（分类·紧急度·截止提醒·
结果链接·置顶悬浮小窗）/ 速记·想读 / 问题反馈（独立页）/ 学习资料 /
拖拽 PDF 入库 / 文献删除＋回收站（还原/彻底删除，三视图与重复条目页均可删）/
亮暗双主题（Ctrl+K 检索）。

## 开发

```bash
cd desktop
python -m pip install -r requirements.txt
python launcher.py --headless                 # http://127.0.0.1:8790
cd frontend && npm install && npm run dev     # 前端 dev（代理 /api→8790）
cd frontend && npm run build                  # 产物 → ../frontend_dist（提交入库）
python -m backend.audit                       # 新老后端对齐审计（须老版 8765 在跑）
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
  routers/       api_get（20 GET）/ api_post（19 POST）/ files（/open /file/ /jimg/）
frontend/       Vue 3 + Vite（views 11 页 + components + cite.js + store）
frontend_dist/  构建产物（提交入库，无 Node 环境可跑）
launcher.py     pywebview(WebView2) 窗口 + uvicorn 线程；--headless；失败弹窗
_build/         图标 + PyInstaller spec（单 exe 为后续项，见方案注记）
dist/           便携发行 zip（.gitignore 排除）
```

## 已知边界（详见《软件化升级方案_2026-10-26.md》注记）

- 单文件 exe：PyInstaller 在 Python 3.14 挂死（modulegraph 初始化），待其适配后
  用 `_build/litlib.spec` 出包；
- SQLite FTS 全文索引：pdftext 页缓存已等价可用，FTS 为性能增强，列为后续项；
- 探索笔记编辑为 textarea+预览（老版 Vditor 富编辑等价功能，富文本增强为后续项）。
