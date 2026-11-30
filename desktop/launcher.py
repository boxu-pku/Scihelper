"""launcher.py — 桌面启动器（P0）。

用法：
  python launcher.py               # 完整桌面：uvicorn 服务线程 + pywebview(WebView2) 窗口
  python launcher.py --headless    # 只起 HTTP 服务（开发/自动校验），浏览器访问 http://127.0.0.1:PORT
  python launcher.py --port N      # 覆盖端口（与老浏览器版 8765-8780 错开时无需覆盖）

与老浏览器版完全独立、可同时运行：端口错开、进程独立、共用数据由 P1 的
store 适配层做 mtime 热重载 + 原子写（本文件不碰数据）。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
import threading
import time

# 2026-11-30 用户需求：双击后鼠标要有"转圈等待"，别让人觉得没点上。
# 必须在 uvicorn / backend.main / pywebview 这些重导入之前就把提示窗挂出来——
# 本机从进程启动到主窗口可见要 3–6 s，这段空窗期就是用户说的"启动慢"。
_SPLASH = None
if "--headless" not in sys.argv and "--float" not in sys.argv:
    try:
        from backend import splash as _splash

        _SPLASH = _splash
        _splash.start()
    except Exception:
        _SPLASH = None


def _close_splash() -> None:
    """主窗口就绪（或启动失败/重复启动退场）时收掉提示窗；可重复调用。"""
    if _SPLASH is not None:
        try:
            _SPLASH.close()
        except Exception:
            pass


_T0 = time.time()


def _trace(msg: str) -> None:
    """启动耗时分段打点：LITLIB_STARTUP_TRACE=1 时写 %TEMP%\\litlib_startup.log。"""
    if not os.environ.get("LITLIB_STARTUP_TRACE"):
        return
    try:
        path = os.path.join(os.environ.get("TEMP", "."), "litlib_startup.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%6.2f s  %s\n" % (time.time() - _T0, msg))
    except Exception:
        pass


import uvicorn

from backend import config, platform

_trace("启动器模块导入完成（splash 已请求）")


def _log(message: str, *, error: bool = False) -> None:
    """GUI 子系统下 stdout/stderr 可能不存在或继承无效句柄，日志不得导致退出。"""
    try:
        stream = sys.stderr if error else sys.stdout
        if stream is not None:
            print(message, file=stream)
    except (AttributeError, OSError, ValueError):
        pass


def _create_server(host: str, port: int) -> uvicorn.Server:
    # Windows 快捷方式和 pythonw 启动时可能没有标准流，Uvicorn 的控制台
    # formatter 会在初始化时调用 stdout.isatty()。
    options = {}
    if any(stream is None or getattr(stream, "closed", False) for stream in (sys.stdout, sys.stderr)):
        options["log_config"] = None
    return uvicorn.Server(uvicorn.Config(
        "backend.main:app", host=host, port=port, timeout_keep_alive=65,
        log_level="warning", **options,
    ))


def _alert(msg: str) -> None:
    """无控制台场景（pythonw/.app）的可见错误提示（平台无关）。"""
    platform.alert(msg)


def _app_icon() -> str | None:
    """按平台返回应用图标路径；文件不存在时返回 None。"""
    name = "app.icns" if platform.IS_MAC else "app.ico"
    ico = config.resource_path("_build", name)
    if not ico.is_file() and not platform.IS_MAC:
        ico = config.resource_path("_build", "app.icns")
    return str(ico) if ico.is_file() else None


def _ensure_library(*, headless: bool = False) -> Path:
    """启动后端前确定库根；安装版未配置时显示原生首启引导。"""
    try:
        return config.library_root()
    except Exception as exc:
        if headless:
            raise RuntimeError(str(exc)) from exc
    while True:
        _close_splash()          # 首启引导是模态框，提示窗得先让位
        choice = platform.ask_library_choice()
        if choice == "cancel":
            raise SystemExit(0)
        create = choice == "no"
        while True:
            title = "选择空文件夹以新建文献库" if create else "选择已有研究文献库"
            selected = platform.pick_directory(title, allow_new=create)
            if not selected:
                raise SystemExit(0)
            try:
                return config.save_library_root(selected, create=create)
            except (ValueError, OSError) as exc:
                _alert(str(exc))


def _attach_main_window(host: str, port: int) -> None:
    """服务已在运行（宿主可能是悬浮窗进程）而主窗口不在：附加一个 pywebview 主窗口。

    窗口形态与首次启动一致（标题/尺寸/图标/AppID）；关窗仅退出本进程，
    不影响宿主服务（悬浮窗继续可用）。URL 不带 ?app=1——避免心跳看门狗在
    关窗后把宿主悬浮窗进程一并退出。"""
    import webview
    ui = config.ui_cfg()
    platform.set_app_id("ReKang.LitLib")
    window = webview.create_window(ui["title"], "http://%s:%d/" % (host, port),
                                   width=ui["width"], height=ui["height"],
                                   min_size=(ui["min_width"], ui["min_height"]),
                                   maximized=True)
    window.events.closed += lambda: os._exit(0)
    webview.start(icon=_app_icon())
    os._exit(0)


def _ask_running_to_show(host: str, port: int) -> bool:
    """让正在运行的那个实例自己把窗口恢复出来（进程内调用 pywebview）。

    比外部 ShowWindow 干净：窗口的 WinForms 状态由它自己改，任务栏按钮/WebView2
    内容都不会出问题。"""
    import http.client
    try:
        c = http.client.HTTPConnection(host, port, timeout=4)
        c.request("POST", "/api/desktop/show")
        resp = c.getresponse()
        return resp.status == 200
    except Exception:
        return False


def _activate_running(host: str, port: int) -> bool:
    """端口上是本软件（/health app=desktop）时，把已有窗口置顶并返回 True。"""
    import http.client
    import json
    import traceback
    log = []
    try:
        c = http.client.HTTPConnection(host, port, timeout=3)
        c.request("GET", "/health")
        d = json.loads(c.getresponse().read())
        log.append("health=" + str(d.get("app")))
        if d.get("app") != "desktop":
            Path(config.desktop_data_dir() / "activate.log").write_text("not-ours", encoding="utf-8")
            return False
        server_pid = int(d.get("pid") or 0)
    except Exception:
        Path(config.desktop_data_dir() / "activate.log").write_text(
            "probe-fail: " + traceback.format_exc(), encoding="utf-8")
        return False
    # 转授前台权限：本进程是用户点快捷方式拉起来的，有前台权；老实例在托盘里
    # 自己没有权限抢焦点，拿到这份授权后才能把窗口压到最前。
    try:
        platform.allow_foreground(server_pid)
    except Exception:
        pass
    if _ask_running_to_show(host, port):
        Path(config.desktop_data_dir() / "activate.log").write_text(
            "asked running instance to show window", encoding="utf-8")
        try:
            platform.focus_window(str(config.ui_cfg().get("title", "科研通")), server_pid)
        except Exception:
            pass
        return True
    try:
        # 主窗口标题（config [ui] title，默认「科研通」）。平台抽象以应用名/窗口标题
        # 精确激活；macOS 上按进程名，Windows 上按 HWND 精确标题，避免误命中悬浮窗。
        try:
            main_title = str(config.ui_cfg().get("title", "科研通"))
        except Exception:
            main_title = "科研通"

        if platform.activate_window(main_title, server_pid):
            Path(config.desktop_data_dir() / "activate.log").write_text(
                "activated window", encoding="utf-8")
            return True
        # 服务在但主窗口不在（常态：开机自启的悬浮窗会自起服务占住端口）：
        # 附加一个 pywebview 主窗口指向现有服务，而非开浏览器标签。
        try:
            _attach_main_window(host, port)   # 阻塞至关窗，内部 os._exit
        except Exception:
            import webbrowser
            webbrowser.open("http://%s:%d/" % (host, port))
        return True
    except Exception:
        Path(config.desktop_data_dir() / "activate.log").write_text(
            "gui-fail: " + traceback.format_exc(), encoding="utf-8")
        return False


def _probe_desktop(host: str, port: int) -> bool:
    """端口上是否本软件（/health app=desktop）。"""
    import http.client
    import json
    try:
        c = http.client.HTTPConnection(host, port, timeout=0.4)
        c.request("GET", "/health")
        d = json.loads(c.getresponse().read())
        return d.get("app") == "desktop"
    except Exception:
        return False


def _port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """端口上有没有人在 LISTEN（不关心是谁）。"""
    import socket
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _port_owner_pid(port: int) -> int:
    """用 netstat 反查监听该端口的 PID（比 psutil.net_connections 省权限）。"""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             text=True, timeout=8, errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return 0
    for line in out.splitlines():
        parts = line.split()
        # Proto  Local  Foreign  State  PID
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        if parts[1].rsplit(":", 1)[-1] == str(port):
            try:
                return int(parts[4])
            except ValueError:
                continue
    return 0


def _is_our_process(pid: int) -> bool:
    """该 PID 是不是本软件（安装版 文献库.exe / 打包 exe / 源码 python launcher）。"""
    if not pid:
        return False
    try:
        import psutil
        proc = psutil.Process(pid)
        name = proc.name() or ""
        cmd = " ".join(proc.cmdline() or [])
    except Exception:
        return False
    return "文献库" in name or "科研通" in name or "文献库" in cmd or "launcher.py" in cmd


def _reclaim_stale_port(port: int) -> bool:
    """端口被自家僵死实例占着（该实例健康检查不应答）→ 结束它，把端口让出来。

    2026-11-27 真实事故：上一版点 ✕ 常驻后进程处于"已退出但句柄未释放"的僵尸态，
    仍占着 8790；新启动探测 /health 超时 → 直接去 bind → 失败 → 弹"端口被占用"，
    用户看到的现象就是"软件打不开了"。这里在 bind 之前先把自家僵尸干掉。"""
    pid = _port_owner_pid(port)
    if not pid or not _is_our_process(pid):
        return False
    try:
        import psutil
        psutil.Process(pid).kill()
    except Exception:
        return False
    for _ in range(60):            # 最多等 15s 让 socket 释放
        if not _port_in_use(port):
            return True
        time.sleep(0.25)
    return not _port_in_use(port)


def _startup_note(text: str) -> None:
    """启动关键决策留痕（data/desktop/startup.log 滚动保留最近 20 条）。"""
    try:
        p = Path(config.desktop_data_dir() / "startup.log")
        lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        lines.append("%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
        p.write_text("\n".join(lines[-20:]) + "\n", encoding="utf-8")
    except Exception:
        pass


def _find_window_by_title(title: str, require_visible: bool = False) -> int:
    """按标题精确找窗口 HWND（默认不筛可见性：隐藏/最小化时也要能找回）。"""
    if platform.IS_MAC:
        return 0
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    hit = ctypes.c_void_p()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _):
        n = u32.GetWindowTextLengthW(hwnd)
        if n > 0 and (not require_visible or u32.IsWindowVisible(hwnd)):
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value == title:
                hit.value = hwnd
                return False
        return True

    u32.EnumWindows(_cb, 0)
    return int(hit.value or 0)


def _strip_taskbar(title: str, timeout: float = 4.0) -> bool:
    """把窗口从任务栏/Alt-Tab 摘掉（WS_EX_TOOLWINDOW），悬浮球只留托盘入口。

    2026-11-27 用户要求：悬浮球启动后不应占任务栏按钮。pywebview 不暴露
    ShowInTaskbar，所以直接改扩展样式再 SWP_FRAMECHANGED 刷新——只动 ex-style，
    不碰 WindowState/可见性，不会重演之前 minimize 那一串状态脱节。"""
    if platform.IS_MAC:
        return False
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    hwnd = 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = _find_window_by_title(title)
        if hwnd:
            break
        time.sleep(0.15)
    if not hwnd:
        return False
    try:
        get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
        set_long = getattr(u32, "SetWindowLongPtrW", None) or u32.SetWindowLongW
        ex = get_long(wintypes.HWND(hwnd), GWL_EXSTYLE)
        set_long(wintypes.HWND(hwnd), GWL_EXSTYLE, (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW)
        # SWP_NOSIZE|SWP_NOMOVE|SWP_NOZORDER|SWP_FRAMECHANGED
        u32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
        return True
    except Exception:
        return False


def _topmost_window(title_keyword: str, delay: float = 2.0) -> None:
    """延时后把悬浮小窗置顶（平台抽象）。"""
    platform.bring_float_to_front(title_keyword, delay)


class _FloatApi:
    """悬浮小窗 JS API（pywebview js_api）：收成球/展开/置顶切换/关闭。
    窗↔球切换 = resize + 前端 hash 路由（页面内跳转，无需 load_url 重载）。"""

    def __init__(self, base_url: str):
        self._base = base_url
        self._win = None
        self._top = True

    @staticmethod
    def _find_hwnd():
        """按精确标题找悬浮窗 HWND（仅 Windows；macOS 返回 None）。"""
        if platform.IS_MAC:
            return None
        return _find_window_by_title("科研通待办") or None

    def _set_top(self, top: bool) -> None:
        if platform.IS_MAC:
            platform.make_window_topmost(self._win, top)
            self._top = top
            return
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        hwnd = self._find_hwnd()
        if hwnd:
            u32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-1 if top else -2),
                             0, 0, 0, 0, 0x0003)
        self._top = top

    def _smart_resize(self, w: int, h: int) -> None:
        """缩放并把窗口夹回工作区。
        macOS：交给 pywebview resize（WKWebView 自行处理屏幕边界）。
        Windows：保留 Win32 多显示器工作区夹取（逻辑/物理像素与 DPI 一致性）。"""
        if platform.IS_MAC:
            platform.float_resize(self._win, w, h)
            return
        try:
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.windll.user32

            class _RECT(ctypes.Structure):
                _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                            ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

            class _MONINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                            ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

            hwnd = self._find_hwnd()
            if not hwnd or not self._win:
                raise OSError("悬浮窗不可见（找不到 HWND）")
            if u32.IsIconic(wintypes.HWND(hwnd)):
                u32.ShowWindow(wintypes.HWND(hwnd), 9)
            self._win.resize(w, h)
            wr = _RECT()
            if not u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(wr)):
                raise OSError("GetWindowRect 失败")
            hmon = u32.MonitorFromWindow(wintypes.HWND(hwnd), 1)
            mi = _MONINFO()
            mi.cbSize = ctypes.sizeof(_MONINFO)
            if not u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                raise OSError("GetMonitorInfoW 失败")
            wa = mi.rcWork
            ww, wh = wr.right - wr.left, wr.bottom - wr.top
            x = max(wa.left, min(wr.left, wa.right - ww))
            y = max(wa.top, min(wr.top, wa.bottom - wh))
            if (x, y) != (wr.left, wr.top):
                u32.SetWindowPos(wintypes.HWND(hwnd), None, x, y, 0, 0, 0x0005)
        except Exception:
            try:
                if self._win:
                    self._win.resize(w, h)
            except Exception:
                pass

    def shrink(self):
        """收成悬浮球。"""
        self._smart_resize(78, 78)

    def minimize(self):
        """隐藏到托盘（2026-11-27）：悬浮球不占任务栏，最小化没意义。"""
        try:
            if self._win:
                self._win.hide()
        except Exception:
            pass

    def expand(self):
        """展开为完整小窗（贴边时自动收回桌面工作区内）。"""
        self._smart_resize(400, 640)

    def set_top(self, on: bool = True):
        """置顶切换（球模式建议保持置顶）。"""
        try:
            self._set_top(bool(on))
        except Exception:
            pass

    def is_top(self):
        return self._top

    def close_app(self):
        """前端 ✕：隐藏到托盘（真正的退出在悬浮球自己的托盘菜单里）。"""
        try:
            if self._win:
                self._win.hide()
        except Exception:
            pass
        return True


def _run_float(host: str, port: int) -> None:
    """待办悬浮小窗（2026-10-27 / 2026-11-27 改）：无边框自绘标题栏，可收成 78×78
    悬浮球。**不占任务栏**（WS_EX_TOOLWINDOW），唯一入口是它自己的托盘菜单：
    显示待办 / 收成悬浮球 / 退出。前端 ✕ 只隐藏到托盘，真正退出走托盘「退出」。"""
    server = None
    if not _probe_desktop(host, port):
        server = _create_server(host, port)
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        while not server.started:
            if not t.is_alive():
                _alert("待办悬浮窗启动失败：端口 %d 被其他程序占用。\n\n请先启动科研通软件，再打开悬浮窗。" % port)
                raise SystemExit(1)
            time.sleep(0.05)
    url = "http://%s:%d/" % (host, port)
    title = "科研通待办"
    state = {"quitting": False, "tray": None, "hiding": False}
    try:
        import webview
        # 独立 AppUserModelID：与主窗口分开分组（仅 Windows 有意义）
        platform.set_app_id("ReKang.LitLib.Float")
        api = _FloatApi(url)
        window = webview.create_window(title, url + "#/todofloat", js_api=api,
                                       width=400, height=640, min_size=(78, 78),
                                       frameless=True, on_top=True)
        api._win = window

        def _quit_float() -> None:
            if state["quitting"]:
                return
            state["quitting"] = True
            tray = state.get("tray")
            if tray is not None:
                try:
                    tray.stop()          # 同步 NIM_DELETE，别留幽灵图标
                except Exception:
                    pass
            time.sleep(0.2)
            os._exit(0)

        def _show_float(kind: str = "expand") -> None:
            try:
                window.show()
            except Exception:
                pass
            try:
                (api.expand if kind == "expand" else api.shrink)()
            except Exception:
                pass
            try:
                platform.focus_window(title)
            except Exception:
                pass

        def _hide_float() -> bool:
            try:
                window.hide()
            except Exception:
                return False
            return True

        def _on_closing():
            """前端 ✕：只隐藏到托盘，不退出（与主窗口同一套语义）。"""
            if state["quitting"] or state["tray"] is None:
                return True
            if state.get("hiding"):
                return False
            state["hiding"] = True

            def _defer():
                try:
                    time.sleep(0.06)
                    _hide_float()
                finally:
                    state["hiding"] = False

            threading.Thread(target=_defer, name="litlib-float-hide", daemon=True).start()
            return False

        window.events.closing += _on_closing
        window.events.closed += lambda: os._exit(0)

        def _on_cmd(cid):
            if cid == 1:
                _show_float("expand")
            elif cid == 2:
                _show_float("ball")
            elif cid == 3:
                _quit_float()

        def _after_start():
            # 1) 摘掉任务栏/Alt-Tab 入口；2) 起托盘菜单；3) 置顶
            try:
                _strip_taskbar(title)
            except Exception:
                pass
            try:
                from backend import tray as tray_mod
                tray = tray_mod.Tray(title=title, icon_path=_app_icon(),
                                     tooltip="科研通待办 · 单击显示",
                                     items=[(1, "显示待办"), (2, "收成悬浮球"),
                                            (None, ""), (3, "退出")],
                                     on_command=_on_cmd, on_click=lambda: _show_float("expand"))
                if tray.start():
                    state["tray"] = tray
            except Exception:
                import traceback
                try:
                    Path(config.desktop_data_dir() / "tray.log").write_text(
                        "float: " + traceback.format_exc(), encoding="utf-8")
                except Exception:
                    pass

        _topmost_window(title)
        webview.start(icon=_app_icon(), func=_after_start)
    except Exception:
        import traceback
        try:
            Path(config.desktop_data_dir() / "launcher.log").write_text(
                "float: " + traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        _alert("待办悬浮窗打开失败，详见 文献库浏览器\\data\\desktop\\launcher.log")
        raise SystemExit(1)
    os._exit(0)


def main() -> None:
    ap = argparse.ArgumentParser(description="科研通桌面版启动器")
    ap.add_argument("--headless", action="store_true", help="不弹窗口，只起 HTTP 服务")
    ap.add_argument("--webview", action="store_true", help="用 pywebview 原生窗口（默认即此；点 ✕ 即时退出）")
    ap.add_argument("--browser", action="store_true", help="改用 Edge --app 应用窗口（关窗数秒后自动退出）")
    ap.add_argument("--bootstrap", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--float", action="store_true", help="待办悬浮小窗（置顶，连主服务或自起）")
    ap.add_argument("--port", type=int, default=0, help="覆盖端口（默认取 config.toml）")
    args = ap.parse_args()

    # 必须在 bootstrap 日志和 backend.main 导入前完成；安装目录本身不参与数据写入。
    try:
        lib = _ensure_library(headless=args.headless)
    except Exception as e:
        _log("[launcher] 错误: %s" % e, error=True)
        _close_splash()
        _alert("科研通启动失败：\n\n%s" % e)
        raise SystemExit(1)

    if args.bootstrap and not args.headless:
        # 自举：以 DETACHED_PROCESS 重启自身——python.exe 拥有隐形控制台（无任务栏、
        # 无窗口；pythonw 在本机各种启动方式下均不稳定）。GUI 窗口照常创建。
        # 2026-10-27：透传其余参数（--float 等），悬浮窗也能走隐形自举链。
        try:
            child = platform.popen_detached(
                platform.launcher_command(
                    *[a for a in sys.argv[1:] if a != "--bootstrap"]),
                cwd=str(platform.launcher_cwd()),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            Path(config.desktop_data_dir() / "bootstrap.log").write_text(
                time.strftime("%Y-%m-%d %H:%M:%S") + " spawned pid=" + str(child.pid)
                + " exe=" + sys.executable + "\n", encoding="utf-8")
        except Exception:
            import traceback
            Path(config.desktop_data_dir() / "bootstrap.log").write_text(
                traceback.format_exc(), encoding="utf-8")
        return

    sc = config.server_cfg()
    host, port = sc["host"], args.port or sc["port"]

    # 正常桌面重复启动先激活旧窗口，不再初始化一份后端和触发端口绑定错误。
    if not args.float and not args.headless:
        if _probe_desktop(host, port):
            _close_splash()
            if _activate_running(host, port):
                return
            _startup_note("service alive but window not attached; aborting duplicate start")
            _alert("科研通已经在后台运行，但主窗口找不回来。\n\n"
                   "可在右下角托盘图标上单击恢复窗口；要彻底重启请右键托盘选「退出」后再启动。")
            raise SystemExit(0)
        # 端口有人占、但健康检查不应答：要么是自家僵死实例，要么是别的程序
        if _port_in_use(port):
            pid = _port_owner_pid(port)
            if _reclaim_stale_port(port):
                _startup_note("reclaimed stale port %d (pid %s, our process, health dead)" % (port, pid))
            else:
                _startup_note("port %d busy, owner pid=%s ours=%s, not reclaimed"
                              % (port, pid, _is_our_process(pid)))

    _log("[launcher] 库根: %s" % lib)
    _trace("库根就绪，准备起服务")

    if args.float:   # 悬浮小窗：不走主窗口/二次启动置顶逻辑
        _run_float(host, port)
        return

    server = _create_server(host, port)
    _trace("backend.main 导入 + uvicorn 配置完成")
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    # bind 失败（端口被占/重复启动）时 uvicorn 线程会直接退出——给等待循环加失败出口，
    # 否则主线程静默挂起（pythonw 无控制台，用户毫无提示）。验收 P0-minor#1。
    # 2026-10-27 用户需求：二次启动不报错，而是把已运行的软件窗口置顶。
    while not server.started:
        if not t.is_alive():
            if _activate_running(host, port):
                raise SystemExit(0)   # 已把现有窗口带到前台，本次启动静默退场
            _close_splash()
            _alert("科研通启动失败：端口 %d 被其他程序占用。\n\n"
                   "可换端口启动：命令行加 --port 8791" % port)
            raise SystemExit("[launcher] 服务启动失败：端口 %d 被占用（试试 --port 换端口）" % port)
        time.sleep(0.05)

    url = "http://%s:%d/" % (host, port)
    _trace("uvicorn 已监听 " + url)
    if args.headless:
        _log("[launcher] headless 模式: %s" % url)
        try:
            while t.is_alive():
                time.sleep(3600)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    # 桌面窗口：pywebview 原生窗口，微信/QQ 语义——点 ✕ 只隐藏窗口、进程与
    # 服务保持常驻（托盘可恢复/退出），托盘不可用时退化为"关窗即退"。
    # --browser 走 Edge --app 应用窗口（带 ?app=1 心跳看门狗，关窗数秒后自动退出）作备选。
    use_webview = "--webview" in sys.argv or "--browser" not in sys.argv
    if use_webview:
        _trace("开始 import webview")
        import webview

        _trace("webview 导入完成，准备建窗")
        ui = config.ui_cfg()
        main_title = str(ui.get("title", "科研通"))
        state = {"tray": None, "quitting": False, "hiding": False, "hide_tip_shown": False}

        def _kill_floats() -> None:
            """退出时连带关掉 --float 子进程，避免留下连不上服务的空壳窗口。"""
            try:
                import psutil
                for proc in psutil.process_iter(["pid", "name", "cmdline"]):
                    try:
                        cmd = proc.info.get("cmdline") or []
                        if "--float" in cmd and "文献库" in (proc.info.get("name") or ""):
                            proc.terminate()
                    except Exception:
                        pass
            except Exception:
                pass

        def _quit_app() -> None:
            """真退出：先撤托盘图标（NIM_DELETE），再连坐关掉悬浮球，最后硬退。

            顺序不能反：os._exit 会跳过一切清理，托盘图标就变成"点了没反应"的幽灵
            （要等鼠标划过才消失）。"""
            if state["quitting"]:
                return
            state["quitting"] = True
            tray = state.get("tray")
            if tray is not None:
                try:
                    tray.stop()          # PostMessage(WM_CLOSE) → Shell_NotifyIcon(NIM_DELETE)
                except Exception:
                    pass
            _kill_floats()
            time.sleep(0.2)
            os._exit(0)

        def _open_main() -> None:
            """托盘单击/菜单、二次启动都走这里：把窗口从托盘里拉回来。

            微信/QQ 式：关窗只是隐藏（Form.Visible=False），所以先 window.show()
            让 WinForms 自己恢复可见性（最大化状态不丢）。随后 focus_window 负责
            "真的跳到最前"：被最小化时发 SC_RESTORE（WinForms 状态同步），再用
            AttachThreadInput 借前台队列抢焦点——后台进程直接 SetForegroundWindow
            是会被 Windows 拒绝的。"""
            try:
                window.show()
            except Exception:
                pass
            # 置前：别用 platform.activate_window（它走 SW_RESTORE，会把最大化的主窗口
            # 缩回还原尺寸）。focus_window 只发 SC_RESTORE + 借前台线程输入队列抢焦点。
            try:
                platform.focus_window(main_title)
            except Exception:
                pass

        def _open_float() -> None:
            try:
                platform.popen_detached(
                    platform.launcher_command("--float"),
                    cwd=str(platform.launcher_cwd()),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        try:
            class _MainApi:
                """前端「文件 → 退出软件」走这里：真退，不是变成收托盘。"""

                def exit_app(self):
                    _quit_app()
                    return True

                def hide_to_tray(self):
                    """前端「文件 → 收进托盘」：同点 ✕，隐藏窗口、进程继续跑。"""
                    _hide_main()
                    return True

            window = webview.create_window(ui["title"], url,
                                           width=ui["width"], height=ui["height"],
                                           min_size=(ui["min_width"], ui["min_height"]),
                                           maximized=True, js_api=_MainApi())   # 启动即最大化；width/height 保留为还原尺寸

            def _hide_main() -> bool:
                """把主窗口收进托盘：WinForms 原生 Hide（Visible=False）。

                隐藏后任务栏按钮消失、只剩托盘图标——这就是微信/QQ 的行为。
                注意不要在 FormClosing 里同步调用：那是在窗体关闭事件内部，
                再进去隐藏容易和取消关闭打架。所以 _on_closing 先取消关闭，
                隔 60ms 由后台线程再隐藏。"""
                try:
                    window.hide()
                except Exception:
                    return False
                tray = state.get("tray")
                if tray is not None and not state.get("hide_tip_shown"):
                    state["hide_tip_shown"] = True
                    try:
                        tray.notify("科研通已收进托盘；单击托盘图标恢复，右键选「退出」彻底关闭")
                    except Exception:
                        pass
                return True

            def _on_closing():
                """2026-11-27：点 ✕ = 关窗口，不退出软件（微信/QQ 语义）。

                pywebview 的 closing 事件是同步回调，返回 False 表示"取消关闭"。
                这里先取消，再异步隐藏，避免在 FormClosing 栈里动窗体。
                托盘起不来 / 正在退出时返回 True，保持"关窗即退"的老语义。"""
                if state["quitting"] or state["tray"] is None:
                    return True
                if state.get("hiding"):
                    return False
                state["hiding"] = True

                def _defer():
                    try:
                        time.sleep(0.06)
                        _hide_main()
                    finally:
                        state["hiding"] = False

                threading.Thread(target=_defer, name="litlib-hide", daemon=True).start()
                return False

            window.events.closing += _on_closing
            window.events.closed += lambda: setattr(server, "should_exit", True)
            # 页面 DOM 就绪 → 撤掉启动提示窗（用户看到的就是真界面，不是白框）
            try:
                def _on_loaded():
                    _trace("页面 loaded，撤 splash")
                    _close_splash()

                window.events.loaded += _on_loaded
            except Exception:
                pass
            # 任务栏/Dock 图标：独立 AppUserModelID（Windows）+ start(icon=) 窗口图标
            platform.set_app_id("ReKang.LitLib")

            # 让后端能反过来叫壳层：POST /api/desktop/show（第二次启动的快捷方式走这条路）
            try:
                from backend import main as backend_main
                backend_main.set_desktop_hooks(show=_open_main, quit=_quit_app)
            except Exception:
                pass

            def _after_start():
                _trace("webview.start 回调（窗口已创建）")
                # 兜底：loaded 事件万一不触发（页面异常/事件名变动），2.5 s 后也收窗，
                # 不让提示窗压在真界面上面。
                if _SPLASH is not None:
                    threading.Timer(2.5, _close_splash).start()
                try:
                    time.sleep(0.4)
                    from backend import tray as tray_mod

                    def _on_cmd(cid):
                        if cid == 1:
                            _open_main()
                        elif cid == 2:
                            _open_float()
                        elif cid == 3:
                            _quit_app()

                    tray = tray_mod.Tray(title=main_title, icon_path=_app_icon(),
                                         tooltip="科研通 · 单击恢复窗口",
                                         items=[(1, "显示主窗口"), (2, "待办悬浮球"),
                                                (None, ""), (3, "退出")],
                                         on_command=_on_cmd, on_click=_open_main)
                    if tray.start():
                        state["tray"] = tray
                    else:
                        Path(config.desktop_data_dir() / "tray.log").write_text(
                            "tray.start() returned False", encoding="utf-8")
                except Exception:
                    import traceback
                    try:
                        Path(config.desktop_data_dir() / "tray.log").write_text(
                            traceback.format_exc(), encoding="utf-8")
                    except Exception:
                        pass

            webview.start(icon=_app_icon(), func=_after_start)
            # webview.start() 返回 = 窗口真的关了（托盘不可用时的老路径）：整进程退出
            server.should_exit = True
            t.join(timeout=3)
            os._exit(0)
        except Exception:
            # pywebview 失败：记录后自动落到下方 Edge --app 备选路径
            import traceback
            try:
                Path(config.desktop_data_dir() / "launcher.log").write_text(
                    traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
            _log("[launcher] pywebview 失败，改用 Edge 应用窗口", error=True)

    # 软件窗口标记 ?app=1：前端据此启用心跳看门狗（点 ✕ 即完全退出）
    _log("[launcher] 应用窗口回退（平台抽象）")
    _close_splash()
    platform.open_browser_window(url + "/?app=1")
    try:
        while t.is_alive():
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    server.should_exit = True
    t.join(timeout=3)
    os._exit(0)
    server.should_exit = True
    t.join(timeout=3)
    os._exit(0)   # 桌面软件语义：关窗即退。防止窗口已关而残留线程（uvicorn/pywebview）
                   # 挂住进程——实测出现过无窗口僵尸占 8790（PID 5380 案例）。写操作即时落盘，强退无损。


if __name__ == "__main__":
    main()
