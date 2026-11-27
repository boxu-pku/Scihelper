"""backend/platform.py — 跨平台能力门面（Windows / macOS）。

所有平台相关能力从这里取，业务代码不再直接 import platform_win 或 ctypes。
Windows 行为完全委托给 platform_win（原逻辑零改动），macOS 走 platform_mac。

用法：
    from backend import platform
    ok, err = platform.open_folder(path)
    platform.popen_detached(platform.launcher_command("--float"))
"""
from __future__ import annotations

import sys

from backend import platform_mac as _mac
from backend import platform_win as _win

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
_impl = _mac if IS_MAC else _win

# --- 文件/链接打开 ---
find_wps = _impl.find_wps
open_with_wps = _impl.open_with_wps
open_folder = _impl.open_folder
open_path = _impl.open_path

# --- 子进程 ---
launcher_cwd = _impl.launcher_cwd
launcher_command = _impl.launcher_command
detached_flags = _impl.detached_flags
popen_detached = _impl.popen_detached

# --- 原生对话框 ---
pick_directory = _impl.pick_directory
pick_files = _impl.pick_files
alert = _impl.alert
ask_library_choice = _impl.ask_library_choice

# --- 窗口 ---
set_app_id = _impl.set_app_id
activate_window = _impl.activate_window
allow_foreground = _impl.allow_foreground
focus_window = _impl.focus_window
bring_float_to_front = _impl.bring_float_to_front
make_window_topmost = _impl.make_window_topmost
float_resize = _impl.float_resize
open_browser_window = _impl.open_browser_window

# --- 开机自启 ---
autostart_get = _impl.autostart_get
autostart_set = _impl.autostart_set

# --- 配置目录 ---
user_config_dir = _impl.user_config_dir
