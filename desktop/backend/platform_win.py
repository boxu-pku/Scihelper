"""backend/platform_win.py — Windows 平台能力（自老版 app.py 平移，P1）。

WPS 定位与外部打开（/open 端点用）。
"""
from __future__ import annotations

import glob
import os
import subprocess

_WPS_CACHE: list[str] = []


def find_wps() -> str | None:
    """定位 WPS Office 文字主程序 wps.exe（多版本目录取最高版本号）。"""
    if _WPS_CACHE:
        return _WPS_CACHE[0]
    candidates = []
    bases = [
        r"C:\Program Files\WPS Office",
        r"C:\Program Files (x86)\WPS Office",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Kingsoft", "WPS Office"),
    ]
    for base in bases:
        if base and os.path.isdir(base):
            candidates += glob.glob(os.path.join(base, "*", "office6", "wps.exe"))
    if not candidates:
        import shutil
        w = shutil.which("wps")
        if w:
            candidates.append(w)
    if not candidates:
        return None
    candidates.sort()
    _WPS_CACHE.append(candidates[-1])
    return _WPS_CACHE[0]


def open_with_wps(full_path: str) -> tuple[bool, str]:
    """用 WPS 打开文件，返回 (ok, error)。"""
    wps = find_wps()
    if not wps:
        return False, "未找到 WPS Office（wps.exe），请确认安装"
    try:
        subprocess.Popen(
            [wps, full_path], close_fds=True,
            cwd=os.path.dirname(wps),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) |
                         getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        return True, ""
    except OSError as e:
        return False, str(e)


def open_folder(path: str) -> tuple[bool, str]:
    """资源管理器打开文件夹（待办结果链接用），返回 (ok, error)。"""
    try:
        os.startfile(path)   # 目录 → 资源管理器
        return True, ""
    except OSError as e:
        return False, str(e)
