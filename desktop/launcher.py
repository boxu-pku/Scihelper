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

import uvicorn

from backend import config, platform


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
        c = http.client.HTTPConnection(host, port, timeout=2)
        c.request("GET", "/health")
        d = json.loads(c.getresponse().read())
        return d.get("app") == "desktop"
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
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        hit = ctypes.c_void_p()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _):
            n = u32.GetWindowTextLengthW(hwnd)
            if n > 0 and u32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == "科研通待办":
                    hit.value = hwnd
                    return False
            return True

        u32.EnumWindows(_cb, 0)
        return hit.value or None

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
        """最小化到任务栏（2026-11-01；点任务栏图标恢复）。"""
        try:
            if self._win:
                self._win.minimize()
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
        os._exit(0)


def _run_float(host: str, port: int) -> None:
    """待办悬浮小窗（2026-10-27）：优先连接已运行的本软件服务，否则自起服务。
    无边框自绘标题栏；可收成 78×78 悬浮球；置顶可切换；关窗即整进程退出。"""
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
    try:
        import webview
        # 独立 AppUserModelID：与主窗口分开分组（仅 Windows 有意义）
        platform.set_app_id("ReKang.LitLib.Float")
        api = _FloatApi(url)
        window = webview.create_window("科研通待办", url + "#/todofloat", js_api=api,
                                       width=400, height=640, min_size=(78, 78),
                                       frameless=True, on_top=True)
        api._win = window
        window.events.closed += lambda: os._exit(0)
        _topmost_window("科研通待办")
        webview.start(icon=_app_icon())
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
    if not args.float and not args.headless and _probe_desktop(host, port):
        if _activate_running(host, port):
            return

    _log("[launcher] 库根: %s" % lib)

    if args.float:   # 悬浮小窗：不走主窗口/二次启动置顶逻辑
        _run_float(host, port)
        return

    server = _create_server(host, port)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    # bind 失败（端口被占/重复启动）时 uvicorn 线程会直接退出——给等待循环加失败出口，
    # 否则主线程静默挂起（pythonw 无控制台，用户毫无提示）。验收 P0-minor#1。
    # 2026-10-27 用户需求：二次启动不报错，而是把已运行的软件窗口置顶。
    while not server.started:
        if not t.is_alive():
            if _activate_running(host, port):
                raise SystemExit(0)   # 已把现有窗口带到前台，本次启动静默退场
            _alert("科研通启动失败：端口 %d 被其他程序占用。\n\n"
                   "可换端口启动：命令行加 --port 8791" % port)
            raise SystemExit("[launcher] 服务启动失败：端口 %d 被占用（试试 --port 换端口）" % port)
        time.sleep(0.05)

    url = "http://%s:%d/" % (host, port)
    if args.headless:
        _log("[launcher] headless 模式: %s" % url)
        try:
            while t.is_alive():
                time.sleep(3600)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    # 桌面窗口（2026-10-26 定稿）：默认 pywebview 原生窗口——窗口即本进程窗口，
    # 点 ✕ 即整进程退出（closed → os._exit，正牌桌面语义）。--browser 走
    # Edge --app 应用窗口（带 ?app=1 心跳看门狗，关窗数秒后自动退出）作备选。
    use_webview = "--webview" in sys.argv or "--browser" not in sys.argv
    if use_webview:
        import webview
        ui = config.ui_cfg()
        main_title = str(ui.get("title", "科研通"))
        state = {"tray": None, "quitting": False}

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
            state["quitting"] = True
            _kill_floats()
            os._exit(0)

        def _open_main() -> None:
            try:
                platform.activate_window(main_title)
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

        def _main_hwnd() -> int:
            """主窗口 HWND（按标题精确匹配）。最小化时 IsWindowVisible 仍为 1，照样命中。"""
            if platform.IS_MAC:
                return 0
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.windll.user32
            hit = ctypes.c_void_p()

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _):
                n = u32.GetWindowTextLengthW(hwnd)
                if n > 0 and u32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u32.GetWindowTextW(hwnd, buf, n + 1)
                    if buf.value == main_title:
                        hit.value = hwnd
                        return False
                return True

            u32.EnumWindows(_cb, 0)
            return hit.value or 0

        def _minimize_main() -> bool:
            """收进任务栏，用 Win32 SW_MINIMIZE 而不是 pywebview 的 minimize()。

            2026-11-25 实测（pid 15112 / hwnd 1120854）：window.minimize() 走的是
            WinForms WindowState，SW_RESTORE 回来之后 WebView2 内容区整片白屏；
            改成 ShowWindow(SW_MINIMIZE=6) 后，最小化→恢复，页面内容完整保留。
            两者 GetWindowRect 都会短暂变成 (-16000,-16000)，那是 Windows 对最小化
            窗口的标准占位坐标，不是被挪走。"""
            if not platform.IS_MAC:
                hwnd = _main_hwnd()
                if hwnd:
                    import ctypes
                    from ctypes import wintypes
                    ctypes.windll.user32.ShowWindow(wintypes.HWND(hwnd), 6)  # SW_MINIMIZE
                    return True
            try:
                window.minimize()
                return True
            except Exception:
                return False

        try:
            class _MainApi:
                """前端「文件 → 退出软件」走这里：真退，不是变成收托盘。"""

                def exit_app(self):
                    _quit_app()
                    return True

                def hide_to_tray(self):
                    return _minimize_main()

            window = webview.create_window(ui["title"], url,
                                           width=ui["width"], height=ui["height"],
                                           min_size=(ui["min_width"], ui["min_height"]),
                                           maximized=True, js_api=_MainApi())   # 启动即最大化；width/height 保留为还原尺寸

            def _on_closing():
                """2026-11-25：点 ✕ 不再杀进程——收进任务栏常驻，服务继续给悬浮球/待办供数。

                必须用 Win32 SW_MINIMIZE（_minimize_main），不能用 window.minimize()：
                后者恢复后 WebView2 白屏。托盘起不来时保持老语义（关窗即退），
                不做半吊子常驻。"""
                if state["quitting"] or state["tray"] is None:
                    return True
                if not _minimize_main():
                    return True
                try:
                    state["tray"].notify("科研通已收进任务栏常驻；托盘图标或任务栏可恢复窗口")
                except Exception:
                    pass
                return False

            window.events.closing += _on_closing
            window.events.closed += lambda: setattr(server, "should_exit", True)
            # 任务栏/Dock 图标：独立 AppUserModelID（Windows）+ start(icon=) 窗口图标
            platform.set_app_id("ReKang.LitLib")

            def _after_start():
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
                                         tooltip="科研通 · 双击恢复窗口",
                                         items=[(1, "打开科研通"), (2, "待办悬浮球"),
                                                (None, ""), (3, "退出")],
                                         on_command=_on_cmd, on_double=_open_main)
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
