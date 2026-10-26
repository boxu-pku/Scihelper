"""backend.domain — 老版领域逻辑移植层（P1，2026-10-26）。

自仓库根目录的 app.py 家族模块机械移植：路径常量改 backend.config、函数内兄弟
import 改包内绝对导入、open(w) 改 pathlib、Crossref 加 urlguard、crossref/pdftext
缓存目录隔离到软件私有 data/desktop/（双活不与老版抢写）。**逻辑零改动**——对齐审计
脚本（backend/audit.py）保证新老后端行为逐字节等价。
"""
