"""backend/platform_mac.py — macOS 平台能力。

与 platform_win.py 同接口；所有 Cocoa/AppleScript 调用都延迟到函数内部导入，
保证本模块可在 Windows 上被安全 import（platform.py 门面会同时导入两侧）。

macOS 上 pywebview 使用系统自带 WKWebView，无需额外浏览器控件；
窗口置顶用 pywebview 的 on_top，目录/文件选择用 AppleScript，
开机自启用 launchd plist，配置目录用 ~/Library/Application Support。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from backend import config

_APP_SUPPORT = "ReKang/LitLib"
_LABEL = "com.rekang.litlib.float"
_AGENT_NAME = _LABEL + ".plist"


def _osascript(script: str, *, timeout: int = 600) -> str:
    """执行 AppleScript，返回 stdout；失败返回空串（不抛异常，对话框取消是常态）。"""
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True,
                           text=True, timeout=timeout)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _esc(s: str) -> str:
    """AppleScript 字符串转义。"""
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


# ------------------------------------------------ 文件/链接打开

def find_wps() -> str | None:
    """macOS 上 WPS 是 .app，返回其可执行文件（存在才返回）。"""
    for base in ("/Applications", os.path.expanduser("~/Applications")):
        p = Path(base) / "WPS Office.app" / "Contents" / "MacOS" / "wpsoffice"
        if p.is_file():
            return str(p)
    return None


def open_with_wps(full_path: str) -> tuple[bool, str]:
    """优先 WPS，未安装则回退系统默认程序（macOS 上 WPS 覆盖率低）。"""
    wps = find_wps()
    try:
        if wps:
            subprocess.Popen([wps, full_path], close_fds=True,
                             start_new_session=True)
        else:
            subprocess.Popen(["open", full_path], close_fds=True,
                             start_new_session=True)
        return True, ""
    except OSError as e:
        return False, str(e)


def open_folder(path: str) -> tuple[bool, str]:
    """Finder 打开目录。"""
    try:
        subprocess.Popen(["open", path], close_fds=True, start_new_session=True)
        return True, ""
    except OSError as e:
        return False, str(e)


def open_path(path: str) -> tuple[bool, str]:
    """系统默认程序打开文件。"""
    return open_folder(path)


# ------------------------------------------------ 子进程

def launcher_cwd() -> Path:
    return Path(sys.executable).resolve().parent if config.FROZEN else config.resource_path()


def launcher_command(*args: str) -> list[str]:
    if config.FROZEN:
        return [sys.executable, *args]
    return [sys.executable, str(config.resource_path("launcher.py")), *args]


def detached_flags() -> int:
    """macOS 无 creationflags 概念，保留接口供门面兼容。"""
    return 0


def popen_detached(cmd, *, cwd=None, env=None, stdin=None, stdout=None, stderr=None):
    """脱离终端启动子进程（macOS 用 start_new_session 替代 DETACHED_PROCESS）。"""
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=stdin, stdout=stdout,
                            stderr=stderr, close_fds=True, start_new_session=True)


# ------------------------------------------------ 原生对话框

def pick_directory(description: str = "选择文件夹", *, allow_new: bool = False) -> str:
    """AppleScript 目录选择；取消返回空串。"""
    script = ('tell application "System Events" to activate\n'
              'set d to choose folder with prompt "' + _esc(description) + '"\n'
              'POSIX path of d')
    return _osascript(script)


def pick_files(description: str = "选择文件", *, multi: bool = False,
               pdf_first: bool = False) -> list[str]:
    """AppleScript 文件选择（支持多选），返回路径列表；取消返回空列表。"""
    multi_s = " with multiple selections allowed" if multi else ""
    script = ('tell application "System Events" to activate\n'
              'set fs to choose file with prompt "' + _esc(description) + '"' + multi_s + '\n'
              'set out to {}\n'
              'repeat with f in fs\n'
              '  set end of out to POSIX path of f\n'
              'end repeat\n'
              'set AppleScript\'s text item delimiters to linefeed\n'
              'out as text')
    raw = _osascript(script)
    return [ln.strip() for ln in raw.splitlines() if ln.strip()]


def alert(msg: str) -> None:
    """无控制台场景的可见提示。"""
    _osascript('display dialog "' + _esc(msg) + '" buttons {"好"} default button 1 '
               'with title "科研通" with icon caution')


def ask_library_choice() -> str:
    """首启库选择。返回 'yes' 选择已有 / 'no' 新建空白 / 'cancel' 退出。"""
    script = ('display dialog "第一次使用需要设置文献库位置。\\n\\n'
              '选择已有文献库：其中已有“文献PDF”和“我的笔记”两个文件夹。\\n'
              '新建空白文献库：在一个空文件夹中创建。" '
              'buttons {"退出", "新建空白文献库", "选择已有文献库"} '
              'default button 3 with title "科研通 · 首次设置"')
    out = _osascript(script)
    if "选择已有文献库" in out:
        return "yes"
    if "新建空白文献库" in out:
        return "no"
    return "cancel"


# ------------------------------------------------ 窗口

def set_app_id(appid: str) -> None:
    """macOS 无 AppUserModelID，pywebview 的 .app bundle 天然独立分组。"""
    return None


def activate_window(title: str, pid: int | None = None) -> bool:
    """把已运行的主窗口带到前台（按应用名激活）。"""
    out = _osascript('tell application "System Events" to set frontmost of '
                     'process "' + _esc(title) + '" to true')
    return bool(out) or True


def allow_foreground(pid: int) -> bool:
    """Windows 专属的前台权限转授；macOS 无对应概念。"""
    return False


def focus_window(title: str, pid: int | None = None) -> bool:
    """macOS 上等同 activate_window（不涉及窗口大小状态）。"""
    return activate_window(title, pid)


def bring_float_to_front(title: str = "科研通待办", delay: float = 2.0) -> None:
    """延时激活悬浮窗；置顶由 pywebview on_top 承担。"""
    import threading
    import time

    def _run():
        time.sleep(delay)
        _osascript('tell application "System Events" to set frontmost of '
                   'process "' + _esc(title) + '" to true')
    threading.Thread(target=_run, daemon=True).start()


def make_window_topmost(window, top: bool = True) -> None:
    """pywebview 跨平台 on_top 属性。"""
    try:
        window.on_top = bool(top)
    except Exception:
        pass


def float_resize(window, w: int, h: int) -> None:
    """悬浮窗缩放；macOS 下 pywebview 自行处理显示器边界。"""
    try:
        if window is not None:
            window.resize(w, h)
    except Exception:
        pass


def open_browser_window(url: str) -> None:
    """浏览器应用窗口回退路径。"""
    import webbrowser
    webbrowser.open(url)


# ------------------------------------------------ 开机自启（launchd）

def _agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / _AGENT_NAME


def autostart_get(name: str = "float") -> dict:
    """查询悬浮窗自启 plist 是否存在且加载。"""
    p = _agent_path()
    enabled = p.is_file()
    cmd = ""
    if enabled:
        try:
            cmd = p.read_text(encoding="utf-8")
        except OSError:
            pass
    return {"enabled": enabled, "cmd": cmd}


def autostart_set(on: bool, cmd: str = "", name: str = "float") -> dict:
    """写/删 ~/Library/LaunchAgents plist（当前用户，无需管理员）。"""
    p = _agent_path()
    if on:
        if not cmd:
            cmd = " ".join(launcher_command("--float"))
        plist = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                 '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                 '<plist version="1.0"><dict>\n'
                 '  <key>Label</key><string>' + _LABEL + '</string>\n'
                 '  <key>ProgramArguments</key><array>\n'
                 + "".join("    <string>%s</string>\n" % _esc(a) for a in cmd.split()) +
                 '  </array>\n'
                 '  <key>RunAtLoad</key><true/>\n'
                 '</dict></plist>\n')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(plist, encoding="utf-8")
        # launchctl 可能因已加载/权限返回非零，或非 macOS 环境不存在；均不影响 plist 落盘
        try:
            subprocess.run(["launchctl", "load", str(p)], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
        return {"ok": True, "enabled": True, "cmd": cmd}
    if p.is_file():
        try:
            subprocess.run(["launchctl", "unload", str(p)], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
        p.unlink()
    return {"ok": True, "enabled": False, "cmd": ""}


# ------------------------------------------------ 配置目录

def user_config_dir() -> Path:
    override = os.environ.get("LITLIB_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / "Library" / "Application Support" / _APP_SUPPORT
