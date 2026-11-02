"""backend/routers/rn.py — ResearchNotebook 嵌入服务管理（2026-11-02）。

探索笔记页整体重做为 ResearchNotebook 工作台的宿主：
- GET  /api/rn/status → {running, web}（探测 3782 /workbench）
- POST /api/rn/start  → 未运行则 detached 拉起 researchnote/.venv 的服务
  （researchapp cli start，数据目录=库根 ResearchNotebook数据/），日志
  落 researchnote/rn_embed.log；已在运行直接返回。

服务进程独立于本软件（8790 关闭不影响已开的嵌入服务；下次进入页面
start 幂等拉起）。llama-index 依赖未装——混合检索自动降级 SQLite BM25
（其 retrieval.py 懒加载设计）。
"""
from __future__ import annotations

import http.client
import os
import subprocess
from pathlib import Path

from fastapi import APIRouter

from backend import config
from backend.litjson import lit_json

router = APIRouter()

WEB_PORT = 3782
API_PORT = 8001
WEB_URL = "http://127.0.0.1:%d/workbench" % WEB_PORT


def _rn_root() -> Path:
    return Path(__file__).resolve().parents[2] / "researchnote"


def _data_dir() -> Path:
    return Path(str(config.library_root())) / "ResearchNotebook数据"


def _probe() -> bool:
    """探测 3782：不仅看 200，还校验页面含 root 挂载点——防端口被其它
    本地程序占用时误报 running（校验报告 C-3）。"""
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", WEB_PORT, timeout=1.5)
        conn.request("GET", "/workbench")
        resp = conn.getresponse()
        if resp.status != 200:
            return False
        return 'id="root"' in resp.read(2048).decode("utf-8", "ignore")
    except Exception:
        return False
    finally:
        try:
            if conn:
                conn.close()
        except Exception:
            pass


@router.get("/api/rn/status")
def rn_status():
    return lit_json({"running": _probe(), "web": WEB_URL})


_starting_at = 0.0   # 拉起去抖（校验报告 C-2）：冷启动窗口内重复 start 不双拉起


@router.post("/api/rn/start")
def rn_start():
    import time
    global _starting_at
    if _probe():
        _starting_at = 0.0
        return lit_json({"ok": True, "running": True, "web": WEB_URL})
    now = time.time()
    if now - _starting_at < 15:
        return lit_json({"ok": True, "running": False, "starting": True, "web": WEB_URL})
    _starting_at = now
    root = _rn_root()
    py = root / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        return lit_json({"ok": False, "error": "researchnote/.venv 不存在——需先安装依赖（见 researchnote/README）"}, 500)
    env = {**os.environ, "RESEARCHAPP_DATA_DIR": str(_data_dir())}
    log = open(root / "rn_embed.log", "ab")
    try:
        subprocess.Popen(
            [str(py), "-m", "backend.researchapp.cli", "start",
             "--host", "127.0.0.1", "--web-port", str(WEB_PORT), "--api-port", str(API_PORT)],
            cwd=str(root), env=env,
            creationflags=(getattr(subprocess, "DETACHED_PROCESS", 0)
                           | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                           | getattr(subprocess, "CREATE_NO_WINDOW", 0)),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
    finally:
        log.close()
    return lit_json({"ok": True, "running": False, "starting": True, "web": WEB_URL})
