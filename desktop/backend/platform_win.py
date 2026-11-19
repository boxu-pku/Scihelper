"""backend/platform_win.py — Windows 平台能力。

WPS/外部打开、原生目录选择，以及源码/frozen 子进程命令。
"""
from __future__ import annotations

import glob
import os
import subprocess
import sys
from pathlib import Path

from backend import config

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


def launcher_cwd() -> Path:
    return Path(sys.executable).resolve().parent if config.FROZEN else config.resource_path()


def launcher_command(*args: str) -> list[str]:
    """frozen 后直接运行 exe；源码运行保持 python launcher.py。"""
    if config.FROZEN:
        return [sys.executable, *args]
    return [sys.executable, str(config.resource_path("launcher.py")), *args]


def detached_flags() -> int:
    return (getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _run_dialog(script: str) -> list[str]:
    dpi = ("Add-Type -MemberDefinition '[DllImport(\"user32.dll\")]"
           " public static extern bool SetProcessDPIAware();' -Name Native -Namespace Win;"
           " [Win.Native]::SetProcessDPIAware() | Out-Null; ")
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", dpi + script],
            capture_output=True, text=True, timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return [line.strip() for line in (result.stdout or "").strip().splitlines() if line.strip()]
    except Exception:
        return []


def pick_directory(description: str = "选择文件夹", *, allow_new: bool = False) -> str:
    """独立 PowerShell STA 进程弹目录框，服务进程不创建 UI 线程。"""
    title = description.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms | Out-Null;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = '" + title + "';"
        "$d.ShowNewFolderButton = $" + ("true" if allow_new else "false") + ";"
        "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK)"
        "{ Write-Output $d.SelectedPath }"
    )
    lines = _run_dialog(script)
    return lines[-1] if lines else ""
