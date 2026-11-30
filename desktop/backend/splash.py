"""backend/splash.py — 启动等待提示窗（2026-11-30）。

用户反馈（2026-11-30）：「双击之后要让鼠标有转圈等待，这样才知道是在启动」。

Windows 双击 exe 后，资源管理器只给一瞬间的忙状态，PyInstaller + Python 导入 +
uvicorn 起服务 + WebView2 建窗这段（本机 3–6 s）窗口一个都不在，用户面对的是
"点了没反应"。这里在**导入任何重库之前**用纯 ctypes 建一个原生小窗：

- 位置贴着鼠标（双击处），窗口类光标 = IDC_APPSTARTING（箭头 + 转圈），
  指针落在窗上就自动显示"正在启动"的转圈，不改系统光标、不碰注册表；
- 文案「科研通 / 正在启动…」带跳动的省略号，明确表示"在动，不是卡死"；
- 主窗口一成（或启动失败）就 close()；另设 30 s 兜底自动关，绝不留幽灵窗。

只依赖 ctypes，毫秒级可用；非 Windows 平台 start() 直接空转。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

_IS_WIN = sys.platform == "win32"

# ---- Win32 常量 ----
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
CS_DROPSHADOW = 0x00020000
IDC_APPSTARTING = 32650
IDC_ARROW = 32512
SW_SHOWNOACTIVATE = 4
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
DT_CENTER = 0x00000001
DT_SINGLELINE = 0x00000020
DT_VCENTER = 0x00000004
TRANSPARENT = 1
DEFAULT_CHARSET = 1
CLEARTYPE_QUALITY = 5
FW_SEMIBOLD = 600
FW_NORMAL = 400
SM_CXSCREEN, SM_CYSCREEN = 0, 1

_BG = 0x00FFFFFF        # #FFFFFF 卡片白（COLORREF 是 BGR）
_FG = 0x0033221A        # #1A2233
_SUB = 0x0091786E      # #6E7891
_LINE = 0x00ECE1DB      # #DBE1EC
_TRACK = 0x00F4EBE7      # #E7EBF4
_ACC = 0x00D9632B      # #2B63D9

_state = {"hwnd": 0, "closed": False, "thread": None}
_lock = threading.Lock()
_wndproc_ref = None      # 必须保住引用，否则回调被回收 → 崩溃
_procs = []              # 所有 WNDPROC 常驻：类注册后系统仍会回调旧指针
_cls_seq = [0]


def _win():
    from ctypes import wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    return u, g, k, wt


def _dpi_scale(u) -> float:
    try:
        dpi = u.GetDpiForSystem()
        return max(1.0, dpi / 96.0)
    except Exception:
        return 1.0


def _cursor_monitor_rect(u, wt) -> tuple:
    """鼠标所在显示器的可用区（去掉任务栏），多屏也对。"""
    pt = wt.POINT()
    u.GetCursorPos(ctypes.byref(pt))

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                    ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    MONITOR_DEFAULTTONEAREST = 2
    hmon = u.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    if hmon and u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
    else:
        r = wt.RECT(0, 0, u.GetSystemMetrics(SM_CXSCREEN),
                    u.GetSystemMetrics(SM_CYSCREEN))
    return (pt.x, pt.y, r.left, r.top, r.right, r.bottom)


def _run(delay: float) -> None:
    u, g, k, wt = _win()
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSEX(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                    ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                    ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                    ("hIconSm", wt.HICON)]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [("hdc", wt.HDC), ("fErase", wt.BOOL), ("rcPaint", wt.RECT),
                    ("fRestore", wt.BOOL), ("fIncUpdate", wt.BOOL),
                    ("rgbReserved", ctypes.c_byte * 32)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", wt.HWND), ("message", wt.UINT), ("wParam", wt.WPARAM),
                    ("lParam", wt.LPARAM), ("time", wt.DWORD), ("pt", wt.POINT)]

    scale = _dpi_scale(u)
    W, H = int(400 * scale), int(142 * scale)
    cx, cy, ml, mt, mr, mb = _cursor_monitor_rect(u, wt)
    # 以鼠标为中心（双击就落在窗里 → 直接看到转圈），再夹进可用区
    x = min(max(cx - W // 2, ml + 8), max(ml + 8, mr - W - 8))
    y = min(max(cy - H // 2, mt + 8), max(mt + 8, mb - H - 8))

    hinst = k.GetModuleHandleW(None)
    hcursor = u.LoadCursorW(None, IDC_APPSTARTING) or u.LoadCursorW(None, IDC_ARROW)
    _cls_seq[0] += 1
    cls = "LitLibSplashWnd_%d" % _cls_seq[0]
    wc = WNDCLASSEX()
    wc.cbSize = ctypes.sizeof(WNDCLASSEX)
    wc.style = CS_DROPSHADOW
    wc.hInstance = hinst
    wc.hCursor = hcursor
    wc.hbrBackground = g.CreateSolidBrush(_BG)
    wc.lpszClassName = cls

    u.DefWindowProcW.restype = LRESULT
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.BeginPaint.restype = wt.HDC
    u.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    u.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    u.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
    u.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
    g.CreateFontW.restype = wt.HFONT
    g.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
    g.SelectObject.restype = wt.HGDIOBJ
    g.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    g.CreateSolidBrush.restype = wt.HBRUSH
    g.CreateSolidBrush.argtypes = [wt.DWORD]
    g.CreatePen.restype = wt.HPEN if hasattr(wt, "HPEN") else wt.HANDLE
    g.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wt.DWORD]
    g.DeleteObject.argtypes = [wt.HGDIOBJ]
    g.SetTextColor.restype = wt.DWORD
    g.SetTextColor.argtypes = [wt.HDC, wt.DWORD]
    g.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
    g.IntersectClipRect.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    g.SelectClipRgn.argtypes = [wt.HDC, wt.HRGN]
    u.FrameRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
    g.LineTo.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    u.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.InvalidateRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT), wt.BOOL]

    f_title = g.CreateFontW(int(-25 * scale), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0,
                            DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, "Microsoft YaHei UI")
    f_sub = g.CreateFontW(int(-14 * scale), 0, 0, 0, FW_NORMAL, 0, 0, 0,
                          DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, "Microsoft YaHei UI")
    brush_bg = g.CreateSolidBrush(_BG)
    brush_track = g.CreateSolidBrush(_TRACK)
    brush_acc = g.CreateSolidBrush(_ACC)
    brush_line = g.CreateSolidBrush(_LINE)

    frame = {"t": 0.0, "shown": time.time()}

    # 版式（按 96 dpi 设计，再乘 scale）
    BAR_L, BAR_R = 28, W - 28
    BAR_Y = int(110 * scale)
    BAR_H = max(3, int(3 * scale))

    def paint(hwnd):
        ps = PAINTSTRUCT()
        hdc = u.BeginPaint(hwnd, ctypes.byref(ps))
        rect = wt.RECT()
        u.GetClientRect(hwnd, ctypes.byref(rect))
        u.FillRect(hdc, ctypes.byref(rect), brush_bg)
        g.SetBkMode(hdc, TRANSPARENT)

        # 标题
        r1 = wt.RECT(0, int(34 * scale), W, int(78 * scale))
        g.SelectObject(hdc, f_title)
        g.SetTextColor(hdc, _FG)
        u.DrawTextW(hdc, "科研通", -1, ctypes.byref(r1),
                    DT_CENTER | DT_SINGLELINE | DT_VCENTER)

        # 副标题
        r2 = wt.RECT(0, int(78 * scale), W, int(102 * scale))
        g.SelectObject(hdc, f_sub)
        g.SetTextColor(hdc, _SUB)
        u.DrawTextW(hdc, "正在启动…", -1, ctypes.byref(r2),
                    DT_CENTER | DT_SINGLELINE | DT_VCENTER)

        # 不定进度条：滑块在轨道里来回跑（一眼看出"在动"）
        track = wt.RECT(BAR_L, BAR_Y, BAR_R, BAR_Y + BAR_H)
        u.FillRect(hdc, ctypes.byref(track), brush_track)
        span = BAR_R - BAR_L
        seg_w = int(span * 0.32)
        pos = frame["t"] % 1.0
        x0 = BAR_L + int(pos * (span + seg_w)) - seg_w
        seg = wt.RECT(max(BAR_L, x0), BAR_Y, min(BAR_R, x0 + seg_w), BAR_Y + BAR_H)
        if seg.right > seg.left:
            g.IntersectClipRect(hdc, BAR_L, BAR_Y, BAR_R, BAR_Y + BAR_H)
            u.FillRect(hdc, ctypes.byref(seg), brush_acc)
            g.SelectClipRgn(hdc, None)

        # 1px 边框
        u.FrameRect(hdc, ctypes.byref(rect), brush_line)

        u.EndPaint(hwnd, ctypes.byref(ps))

    def proc(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_PAINT:
                paint(hwnd)
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_TIMER:
                frame["t"] += 0.033
                u.InvalidateRect(hwnd, None, False)
                if time.time() - frame["shown"] > 30:     # 兜底：绝不长期留窗
                    u.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                return 0
            if msg == WM_CLOSE:
                u.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                u.KillTimer(hwnd, 1)
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception as exc:              # 提示窗只负责好看，不许影响启动
            _state['error'] = repr(exc)
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

    global _wndproc_ref
    _wndproc_ref = WNDPROC(proc)
    _procs.append(_wndproc_ref)
    wc.lpfnWndProc = _wndproc_ref
    if not u.RegisterClassExW(ctypes.byref(wc)):
        return
    hwnd = u.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                             cls, "科研通 正在启动", WS_POPUP,
                             x, y, W, H, None, None, hinst, None)
    if not hwnd:
        return
    with _lock:
        _state["hwnd"] = hwnd
        if _state["closed"]:                       # 建窗前就被要求关掉
            u.DestroyWindow(hwnd)
            return
    # Win11 圆角（失败就算了，方正也不难看）
    try:
        dwm = ctypes.WinDLL("dwmapi")
        pref = ctypes.c_int(2)                     # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass

    u.SetWindowPos(hwnd, ctypes.c_void_p(-1 & 0xFFFFFFFFFFFFFFFF), x, y, W, H,
                   0x0010 | 0x0040)   # HWND_TOPMOST, SWP_SHOWWINDOW
    u.SetTimer(hwnd, 1, 33, None)
    frame["shown"] = time.time()

    msg = MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))
    with _lock:
        _state["hwnd"] = 0
    try:
        u.UnregisterClassW(cls, hinst)
    except Exception:
        pass


def start(delay: float = 0.12) -> None:
    """起一个线程，稍等 delay 秒后弹提示窗（快启动时不闪）。"""
    if not _IS_WIN:
        return
    with _lock:
        if _state["thread"] is not None:
            return
        _state["closed"] = False
        _state["thread"] = threading.Thread(target=_delayed, args=(delay,),
                                            name="litlib-splash", daemon=True)
        _state["thread"].start()


def _delayed(delay: float) -> None:
    time.sleep(delay)
    with _lock:
        if _state["closed"]:
            return
    try:
        _run(delay)
    except Exception:
        pass                                   # 提示窗出问题也绝不能拦住启动


def close() -> None:
    """主窗口就绪 / 启动失败时调用；线程安全，可重复调。"""
    if not _IS_WIN:
        return
    with _lock:
        _state["closed"] = True
        hwnd = _state["hwnd"]
    if hwnd:
        try:
            u, _g, _k, _wt = _win()
            u.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
