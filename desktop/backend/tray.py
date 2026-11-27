"""backend/tray.py — Windows 系统托盘图标（ctypes 实现，零第三方依赖）。

只做三件事：放一个图标到通知区、右键弹菜单、左键单击回调。消息循环跑在独立
线程里，不碰 pywebview 的 GUI 线程（托盘线程只调 Win32，不直接摸 Window 对象）。

所有失败都静默：托盘起不来最多是「关窗后找不到恢复入口」，不能连带主程序崩溃。
非 Windows 平台 start() 直接返回 False，调用方按无托盘处理。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import traceback
from ctypes import wintypes

IS_WIN = sys.platform == "win32"

WM_TRAY = 0x0401          # WM_USER + 1，托盘回调消息
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
IDI_APPLICATION = 32512

LRESULT = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class Tray:
    """一个通知区图标。

    items: [(command_id, label), ...]，command_id 传 None 表示分隔线；
    on_command(cid) 在托盘线程里被调用，回调要做的事请保持轻量（起进程/退出）。
    """

    def __init__(self, *, title: str, icon_path: str | None = None,
                 items: list[tuple[int | None, str]] | None = None,
                 on_command=None, on_click=None, tooltip: str | None = None):
        self.title = title
        self.icon_path = icon_path
        self.items = items or []
        self.on_command = on_command
        self.on_click = on_click
        self.tooltip = (tooltip or title)[:127]
        self._hwnd = None
        self._hicon = None
        self._user32 = None
        self._shell32 = None
        self._proc_ref = None
        self._thread = None
        self._ready = threading.Event()
        self._class = "LitLibTrayWindow"

    # ---------------------------------------------------------------- public
    def start(self, timeout: float = 3.0) -> bool:
        if not IS_WIN:
            return False
        self._thread = threading.Thread(target=self._run, name="litlib-tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self._hwnd is not None

    def notify(self, text: str, title: str = "科研通") -> None:
        """弹一个气泡提示（托盘线程里执行，跨线程安全）。"""
        if not (self._hwnd and self._shell32):
            return
        try:
            nid = self._nid()
            nid.uFlags = NIF_INFO
            nid.szInfo = text[:255]
            nid.szInfoTitle = title[:63]
            nid.dwInfoFlags = NIIF_INFO
            self._shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def stop(self) -> None:
        """撤托盘图标：NIM_DELETE 直接在调用者线程执行，不依赖托盘线程再泵消息。

        2026-11-27：退出时托盘线程正阻塞在 TrackPopupMenu→on_command 里，此时
        PostMessage(WM_CLOSE) 只有等它回到消息循环才会被处理；而 launcher 紧接着
        就 os._exit（0.2s），于是 NIM_DELETE 常常没执行——图标变成"幽灵"，要等鼠标
        划过才消失。所以先把图标同步删掉，再顺手关消息窗（能关就关）。"""
        if self._hwnd and self._shell32:
            try:
                self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
            except Exception:
                pass
        if self._hwnd and self._user32:
            try:
                self._user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    # ---------------------------------------------------------------- internal
    def _nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self.tooltip
        return nid

    def _run(self) -> None:
        try:
            self._user32 = ctypes.windll.user32
            self._shell32 = ctypes.windll.shell32
            # 不声明 argtypes 时 ctypes 把 LPARAM 当 c_int，64 位消息值直接 OverflowError
            self._user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                                    wintypes.WPARAM, wintypes.LPARAM]
            self._user32.DefWindowProcW.restype = LRESULT
            kernel32 = ctypes.windll.kernel32
            hinst = kernel32.GetModuleHandleW(None)

            self._proc_ref = WNDPROC(self._wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._proc_ref
            wc.hInstance = hinst
            wc.lpszClassName = self._class
            self._user32.RegisterClassExW(ctypes.byref(wc))

            # HWND_MESSAGE(-3)：只收消息、不进任务栏/Alt-Tab
            self._hwnd = self._user32.CreateWindowExW(
                0, self._class, self.title, 0, 0, 0, 0, 0,
                ctypes.c_void_p(-3), None, hinst, None)
            if not self._hwnd:
                self._ready.set()
                return

            self._hicon = self._load_icon(hinst)
            self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid()))
            self._ready.set()

            msg = wintypes.MSG()
            while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self._user32.TranslateMessage(ctypes.byref(msg))
                self._user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            try:
                from backend import config
                (config.desktop_data_dir() / "tray.log").write_text(
                    traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
        finally:
            self._ready.set()

    def _load_icon(self, hinst):
        if self.icon_path:
            try:
                hicon = self._user32.LoadImageW(hinst, self.icon_path, IMAGE_ICON,
                                                0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
                if hicon:
                    return hicon
            except Exception:
                pass
        try:
            return self._user32.LoadIconW(None, IDI_APPLICATION)
        except Exception:
            return None

    def _show_menu(self, hwnd) -> None:
        u32 = self._user32
        hmenu = u32.CreatePopupMenu()
        try:
            for cid, label in self.items:
                if cid is None:
                    u32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                else:
                    u32.AppendMenuW(hmenu, MF_STRING, int(cid), label)
            pt = wintypes.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            u32.SetForegroundWindow(hwnd)   # 不设前台，菜单点外面不消失
            cmd = u32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_NONOTIFY,
                                     pt.x, pt.y, 0, hwnd, None)
            u32.PostMessageW(hwnd, 0, 0, 0)  # 关掉菜单残留状态
        finally:
            u32.DestroyMenu(hmenu)
        if cmd and self.on_command:
            try:
                self.on_command(int(cmd))
            except Exception:
                pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                # 2026-11-27：微信/QQ 都是单击图标就把窗口叫出来，这里跟 WM_LBUTTONUP
                # （双击的第一下也会先到 UP，所以单击/双击都能唤起，不必再等 DBLCLK）。
                if lparam in (WM_LBUTTONUP, WM_LBUTTONDBLCLK) and self.on_click:
                    self.on_click()
                elif lparam == WM_RBUTTONUP:
                    self._show_menu(hwnd)
                return 0
            if msg == WM_COMMAND:
                if self.on_command:
                    self.on_command(int(wparam) & 0xFFFF)
                return 0
            if msg == WM_CLOSE:
                try:
                    self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
                except Exception:
                    pass
                self._hwnd = None
                self._user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)
