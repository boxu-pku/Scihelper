"""desktop/backend — 文献库桌面版后端（P0 骨架）。

分层：routers（路由）→ services（用例）→ repo（共享 JSON store / SQLite 索引）→ domain（纯逻辑）。
运行根目录为 desktop/（launcher.py 同级），包内一律绝对导入 from backend import ...
（禁止 sys.path.insert —— 环境钩子拦截该写法）。
"""
