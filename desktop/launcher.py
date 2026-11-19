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

from backend import config, platform_win


def _log(message: str, *, error: bool = False) -> None:
    """GUI 子系统下 stdout/stderr 可能不存在或继承无效句柄，日志不得导致退出。"""
    try:
        stream = sys.stderr if error else sys.stdout
        if stream is not None:
            print(message, file=stream)
    except (AttributeError, OSError, ValueError):
        pass


def _alert(msg: str) -> None:
    """无控制台场景（pythonw/双击 bat）的可见错误提示。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "文献库", 0x10)
    except Exception:
        pass


def _ensure_library(*, headless: bool = False) -> Path:
    """启动后端前确定库根；安装版未配置时显示原生首启引导。"""
    try:
        return config.library_root()
    except Exception as exc:
        if headless:
            raise RuntimeError(str(exc)) from exc
    import ctypes
    while True:
        choice = ctypes.windll.user32.MessageBoxW(
            0,
            "第一次使用需要设置文献库位置。\n\n"
            "【是】选择已有文献库（其中已有“文献PDF”和“我的笔记”）\n"
            "【否】在一个空文件夹中新建空白文献库\n"
            "【取消】退出软件",
            "文献库 · 首次设置", 0x03 | 0x40,   # MB_YESNOCANCEL | MB_ICONINFORMATION
        )
        if choice == 2:   # IDCANCEL
            raise SystemExit(0)
        create = choice == 7   # IDNO；IDYES=6 表示选择已有库
        while True:
            title = "选择空文件夹以新建文献库" if create else "选择已有研究文献库"
            selected = platform_win.pick_directory(title, allow_new=create)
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
    import ctypes
    ui = config.ui_cfg()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ReKang.LitLib")
    window = webview.create_window(ui["title"], "http://%s:%d/" % (host, port),
                                   width=ui["width"], height=ui["height"],
                                   min_size=(ui["min_width"], ui["min_height"]),
                                   maximized=True)
    window.events.closed += lambda: os._exit(0)
    ico = config.resource_path("_build", "app.ico")
    webview.start(icon=str(ico) if ico.is_file() else None)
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
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        hit = ctypes.c_void_p()
        # 主窗口标题（config [ui] title，默认「文献库」）。必须**完全相等**匹配：
        # 子串匹配会误命中悬浮窗「文献库待办」，以及任何标题含「文献库」的窗口
        # （实测用户开着的「研究文献库 - 文件资源管理器」被置顶，主界面反而弹不出，
        # 2026-11-04 两连踩）。前端从不改 document.title，主窗标题恒等于 config 值。
        try:
            main_title = str(config.ui_cfg().get("title", "文献库"))
        except Exception:
            main_title = "文献库"

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _):
            # 只读取服务进程的窗口：对其他无响应进程调用 GetWindowTextW 可能永久阻塞。
            if server_pid:
                owner = wintypes.DWORD()
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                if owner.value != server_pid:
                    return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n > 0 and u32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == main_title:
                    hit.value = hwnd
                    return False
            return True

        u32.EnumWindows(_cb, 0)
        if not hit.value:
            # 服务在但主窗口不在（常态而非异常态：开机自启的悬浮窗会自起服务占住端口）：
            # 附加一个 pywebview 主窗口指向现有服务，而非开浏览器标签。
            try:
                _attach_main_window(host, port)   # 阻塞至关窗，内部 os._exit
            except Exception:
                import webbrowser
                webbrowser.open("http://%s:%d/" % (host, port))
            return True
        u32.ShowWindow(wintypes.HWND(hit.value), 9)      # SW_RESTORE（最小化则还原）
        try:
            u32.SetForegroundWindow(wintypes.HWND(hit.value))
        except Exception:
            pass
        Path(config.desktop_data_dir() / "activate.log").write_text("activated hwnd", encoding="utf-8")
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
    """延时后把标题含关键字的可见窗口置顶（HWND_TOPMOST，悬浮小窗用）。"""
    def _run():
        time.sleep(delay)
        try:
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
                    if title_keyword in buf.value:
                        hit.value = hwnd
                        return False
                return True

            u32.EnumWindows(_cb, 0)
            if hit.value:
                u32.SetWindowPos(wintypes.HWND(hit.value), wintypes.HWND(-1),
                                 0, 0, 0, 0, 0x0003)   # HWND_TOPMOST | SWP_NOMOVE | SWP_NOSIZE
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()


class _FloatApi:
    """悬浮小窗 JS API（pywebview js_api）：收成球/展开/置顶切换/关闭。
    窗↔球切换 = resize + 前端 hash 路由（页面内跳转，无需 load_url 重载）。"""

    def __init__(self, base_url: str):
        self._base = base_url
        self._win = None
        self._top = True

    @staticmethod
    def _find_hwnd():
        """按精确标题找悬浮窗 HWND（置顶/智能缩放共用）。"""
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
                if buf.value == "文献库待办":
                    hit.value = hwnd
                    return False
            return True

        u32.EnumWindows(_cb, 0)
        return hit.value or None

    def _set_top(self, top: bool) -> None:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        hwnd = self._find_hwnd()
        if hwnd:
            u32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-1 if top else -2),
                             0, 0, 0, 0, 0x0003)
        self._top = top

    def _smart_resize(self, w: int, h: int) -> None:
        """缩放并把窗口夹回所在显示器的工作区内（2026-11-01 用户需求：
        球贴桌面右/下边缘展开不得越界）。
        尺寸必须交给 pywebview resize——其入参是逻辑像素，内部乘 _scale 转
        物理（裸 SetWindowPos 传物理像素，高 DPI 屏上卡片会缩小，当日回归
        即此因）；Win32 只做 move-only 的"夹回工作区"（物理像素、同进程
        DPI 感知一致）。取 MonitorFromWindow→GetMonitorInfoW 的 rcWork
        （多显示器各自正确）。异常时退回裸 resize。"""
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
                u32.ShowWindow(wintypes.HWND(hwnd), 9)   # SW_RESTORE：最小化态先恢复再定位
            # 1) 尺寸：pywebview 语义（逻辑像素 → 物理，与 create_window 同源）
            self._win.resize(w, h)
            # 2) 位置：贴边时夹回工作区（move-only，不动尺寸）
            wr = _RECT()
            if not u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(wr)):
                raise OSError("GetWindowRect 失败")
            hmon = u32.MonitorFromWindow(wintypes.HWND(hwnd), 1)   # MONITOR_DEFAULTTONEAREST
            mi = _MONINFO()
            mi.cbSize = ctypes.sizeof(_MONINFO)
            if not u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                raise OSError("GetMonitorInfoW 失败")
            wa = mi.rcWork
            ww, wh = wr.right - wr.left, wr.bottom - wr.top
            x = max(wa.left, min(wr.left, wa.right - ww))
            y = max(wa.top, min(wr.top, wa.bottom - wh))
            if (x, y) != (wr.left, wr.top):
                u32.SetWindowPos(wintypes.HWND(hwnd), None, x, y, 0, 0,
                                 0x0005)   # SWP_NOSIZE | SWP_NOZORDER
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
        uconf = uvicorn.Config("backend.main:app", host=host, port=port,
                               timeout_keep_alive=65, log_level="warning")
        server = uvicorn.Server(uconf)
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        while not server.started:
            if not t.is_alive():
                _alert("待办悬浮窗启动失败：端口 %d 被其他程序占用。\n\n请先启动文献库软件，再打开悬浮窗。" % port)
                raise SystemExit(1)
            time.sleep(0.05)
    url = "http://%s:%d/" % (host, port)
    try:
        import webview
        import ctypes
        # 独立 AppUserModelID：与主窗口分开分组，任务栏独立小图标
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ReKang.LitLib.Float")
        api = _FloatApi(url)
        window = webview.create_window("文献库待办", url + "#/todofloat", js_api=api,
                                       width=400, height=640, min_size=(78, 78),
                                       frameless=True)
        api._win = window
        window.events.closed += lambda: os._exit(0)
        ico = config.resource_path("_build", "app.ico")
        _topmost_window("文献库待办")
        webview.start(icon=str(ico) if ico.is_file() else None)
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
    ap = argparse.ArgumentParser(description="文献库桌面版启动器")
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
        _alert("文献库启动失败：\n\n%s" % e)
        raise SystemExit(1)

    if args.bootstrap and not args.headless:
        # 自举：以 DETACHED_PROCESS 重启自身——python.exe 拥有隐形控制台（无任务栏、
        # 无窗口；pythonw 在本机各种启动方式下均不稳定）。GUI 窗口照常创建。
        # 2026-10-27：透传其余参数（--float 等），悬浮窗也能走隐形自举链。
        try:
            child = subprocess.Popen(
                platform_win.launcher_command(
                    *[a for a in sys.argv[1:] if a != "--bootstrap"]),
                creationflags=platform_win.detached_flags(),
                cwd=str(platform_win.launcher_cwd()),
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

    uconf = uvicorn.Config("backend.main:app", host=host, port=port,
                           timeout_keep_alive=65, log_level="warning")
    server = uvicorn.Server(uconf)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    # bind 失败（端口被占/重复启动）时 uvicorn 线程会直接退出——给等待循环加失败出口，
    # 否则主线程静默挂起（pythonw 无控制台，用户毫无提示）。验收 P0-minor#1。
    # 2026-10-27 用户需求：二次启动不报错，而是把已运行的软件窗口置顶。
    while not server.started:
        if not t.is_alive():
            if _activate_running(host, port):
                raise SystemExit(0)   # 已把现有窗口带到前台，本次启动静默退场
            _alert("文献库启动失败：端口 %d 被其他程序占用。\n\n"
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
        try:
            window = webview.create_window(ui["title"], url,
                                           width=ui["width"], height=ui["height"],
                                           min_size=(ui["min_width"], ui["min_height"]),
                                           maximized=True)   # 启动即最大化；width/height 保留为还原尺寸
            window.events.closed += lambda: setattr(server, "should_exit", True)
            # 任务栏图标：声明独立 AppUserModelID（否则与 python.exe 分组、显示进程
            # exe 图标），配合 start(icon=) 的窗口大/小图标 → 任务栏显示我们的图标
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ReKang.LitLib")
            # 应用图标（窗口左上角 + 任务栏；否则继承 python.exe 的图标）
            ico = config.resource_path("_build", "app.ico")
            webview.start(icon=str(ico) if ico.is_file() else None)
            # webview.start() 返回 = 窗口已关闭：整进程退出（正牌桌面语义，即时）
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

    def _find_browser() -> str | None:
        for exe in ("msedge", "chrome"):
            import shutil
            w = shutil.which(exe)
            if w:
                return w
        for c in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
            if os.path.isfile(c):
                return c
        return None

    browser = _find_browser()
    if browser:
        _log("[launcher] 应用窗口: %s" % browser)
        # 软件窗口标记 ?app=1：前端据此启用心跳看门狗（点 ✕ 即完全退出）
        target = url + "/?app=1"
        params = '--app="' + target + '" --window-size=1440,900'
        import ctypes
        # ShellExecuteW 系统原生启动（url 为本进程自建 127.0.0.1 地址，非外部输入）
        ctypes.windll.shell32.ShellExecuteW(0, "open", browser, params, None, 1)
    else:
        _log("[launcher] 未找到 Edge/Chrome，用默认浏览器", error=True)
        import webbrowser
        webbrowser.open(url)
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
