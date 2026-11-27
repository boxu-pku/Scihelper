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


def popen_detached(cmd, *, cwd=None, env=None, stdin=None, stdout=None, stderr=None):
    """脱离控制台启动子进程（Windows 用 creationflags）。"""
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=stdin, stdout=stdout,
                            stderr=stderr, creationflags=detached_flags())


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


# ------------------------------------------------ 以下为跨平台门面新增接口（Windows 实现）

def open_path(path: str) -> tuple[bool, str]:
    """系统默认程序打开文件。"""
    try:
        os.startfile(path)
        return True, ""
    except OSError as e:
        return False, str(e)


def pick_files(description: str = "选择文件", *, multi: bool = False,
               pdf_first: bool = False) -> list[str]:
    """PowerShell OpenFileDialog；返回路径列表（兼容 tasks.py 的多选）。"""
    dpi = ("Add-Type -MemberDefinition '[DllImport(\"user32.dll\")]"
           " public static extern bool SetProcessDPIAware();' -Name Native -Namespace Win;"
           " [Win.Native]::SetProcessDPIAware() | Out-Null; ")
    mult = "$d.Multiselect = $true;" if multi else ""
    filt = ("所有文件|*.*|PDF 文献|*.pdf" if not pdf_first
            else "PDF 文献|*.pdf|所有文件|*.*")
    ps = (dpi
          + "Add-Type -AssemblyName System.Windows.Forms | Out-Null;"
          "$d = New-Object System.Windows.Forms.OpenFileDialog;"
          "$d.Title = '" + description.replace("'", "''") + "'; $d.CheckFileExists = $true;" + mult +
          "$d.Filter = '" + filt + "';"
          "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK)"
          "{ $d.FileNames | ForEach-Object { Write-Output $_ } }")
    return _run_dialog(ps)


def alert(msg: str) -> None:
    """无控制台场景的可见提示。"""
    import ctypes
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, "科研通", 0x10)
    except Exception:
        pass


def ask_library_choice() -> str:
    """首启库选择。返回 'yes' 选择已有 / 'no' 新建 / 'cancel' 退出。"""
    import ctypes
    try:
        choice = ctypes.windll.user32.MessageBoxW(
            0,
            "第一次使用需要设置文献库位置。\n\n"
            "【是】选择已有文献库（其中已有“文献PDF”和“我的笔记”）\n"
            "【否】在一个空文件夹中新建空白文献库\n"
            "【取消】退出软件",
            "科研通 · 首次设置", 0x03 | 0x40,
        )
    except Exception:
        return "cancel"
    return {6: "yes", 7: "no"}.get(choice, "cancel")


def set_app_id(appid: str) -> None:
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(appid)
    except Exception:
        pass


def activate_window(title: str, pid: int | None = None) -> bool:
    """保留原实现的置顶逻辑由 launcher 使用；门面仅提供基础激活。"""
    import ctypes
    from ctypes import wintypes
    try:
        u32 = ctypes.windll.user32
        hit = ctypes.c_void_p()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _):
            if pid:
                owner = wintypes.DWORD()
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                if owner.value != pid:
                    return True
            n = u32.GetWindowTextLengthW(hwnd)
            # 2026-11-25：主窗口可被收进托盘（IsWindowVisible=False），激活时要能找回
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == title:
                    hit.value = hwnd
                    return False
            return True

        u32.EnumWindows(_cb, 0)
        if not hit.value:
            return False
        u32.ShowWindow(wintypes.HWND(hit.value), 9)
        u32.SetForegroundWindow(wintypes.HWND(hit.value))
        return True
    except Exception:
        return False


def allow_foreground(pid: int) -> bool:
    """把"允许置前"的权限授予另一个进程（ASFW_ANY 之外的正规做法）。

    第二次启动的实例是用户点快捷方式拉起来的，本身有前台权限；它可以把这份权限
    转授给正在托盘里的老实例，让老实例自己 SetForegroundWindow 成功。"""
    if not pid:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.AllowSetForegroundWindow(int(pid)))
    except Exception:
        return False


def focus_window(title: str, pid: int | None = None) -> bool:
    """把已存在的窗口提到前台，且**不改窗口大小状态**。

    和 activate_window 的区别：不用 SW_RESTORE——主窗口是最大化的，SW_RESTORE 会
    把它缩回还原尺寸。这里只在最小化时发 SC_RESTORE（等同点任务栏按钮），
    再用 AttachThreadInput 借前台线程的输入队列强行置前（Windows 不允许后台进程
    直接抢前台，这是通行解法）。"""
    import ctypes
    from ctypes import wintypes
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        hit = ctypes.c_void_p()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _):
            if pid:
                owner = wintypes.DWORD()
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                if owner.value != pid:
                    return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == title:
                    hit.value = hwnd
                    return False
            return True

        u32.EnumWindows(_cb, 0)
        if not hit.value:
            return False
        hwnd = wintypes.HWND(hit.value)
        if u32.IsIconic(hwnd):
            u32.SendMessageW(hwnd, 0x0112, 0xF120, 0)       # WM_SYSCOMMAND / SC_RESTORE
        u32.ShowWindow(hwnd, 5)                              # SW_SHOW（不改最大化状态）
        u32.BringWindowToTop(hwnd)
        u32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002)  # HWND_TOPMOST, 不移动不缩放
        u32.SetWindowPos(hwnd, wintypes.HWND(-2), 0, 0, 0, 0, 0x0001 | 0x0002)  # HWND_NOTOPMOST
        fg = u32.GetForegroundWindow()
        if not u32.SetForegroundWindow(hwnd) and fg:
            tid_fg = u32.GetWindowThreadProcessId(fg, None)
            tid_me = k32.GetCurrentThreadId()
            if tid_fg and tid_fg != tid_me:
                u32.AttachThreadInput(tid_me, tid_fg, True)
                u32.BringWindowToTop(hwnd)
                u32.SetForegroundWindow(hwnd)
                u32.AttachThreadInput(tid_me, tid_fg, False)
        return True
    except Exception:
        return False


def bring_float_to_front(title: str = "科研通待办", delay: float = 2.0) -> None:
    """Win32 延时置顶悬浮窗（沿用原 launcher._topmost_window 逻辑）。"""
    import ctypes
    import threading
    import time
    from ctypes import wintypes

    def _run():
        time.sleep(delay)
        try:
            u32 = ctypes.windll.user32
            hit = ctypes.c_void_p()

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _):
                n = u32.GetWindowTextLengthW(hwnd)
                if n > 0 and u32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u32.GetWindowTextW(hwnd, buf, n + 1)
                    if title_keyword in buf.value:
                        hit.value = hwnd
                        return False
                return True

            title_keyword = title
            u32.EnumWindows(_cb, 0)
            if hit.value:
                u32.SetWindowPos(wintypes.HWND(hit.value), wintypes.HWND(-1),
                                 0, 0, 0, 0, 0x0003)
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()


def make_window_topmost(window, top: bool = True) -> None:
    """Windows 下悬浮窗置顶通过 HWND 处理，pywebview 同步兜底。"""
    try:
        window.on_top = bool(top)
    except Exception:
        pass


def float_resize(window, w: int, h: int) -> None:
    try:
        if window is not None:
            window.resize(w, h)
    except Exception:
        pass


def open_browser_window(url: str) -> None:
    """Edge/Chrome --app 应用窗口；找不到时用默认浏览器。"""
    import shutil
    for exe in ("msedge", "chrome"):
        w = shutil.which(exe)
        if w:
            import ctypes
            ctypes.windll.shell32.ShellExecuteW(
                0, "open", w, '--app="' + url + '" --window-size=1440,900', None, 1)
            return
    import webbrowser
    webbrowser.open(url)


def autostart_get(name: str = "float") -> dict:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
            cmd, _ = winreg.QueryValueEx(k, "LitTodoFloat")
        return {"enabled": True, "cmd": cmd}
    except FileNotFoundError:
        return {"enabled": False, "cmd": ""}
    except OSError:
        return {"enabled": False, "cmd": ""}


def autostart_set(on: bool, cmd: str = "", name: str = "float") -> dict:
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    if on:
        if not cmd:
            cmd = subprocess.list2cmdline(launcher_command("--float"))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "LitTodoFloat", 0, winreg.REG_SZ, cmd)
        return {"ok": True, "enabled": True, "cmd": cmd}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "LitTodoFloat")
    except FileNotFoundError:
        pass
    return {"ok": True, "enabled": False, "cmd": ""}


def user_config_dir() -> Path:
    override = os.environ.get("LITLIB_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "ReKang" / "LitLib"
