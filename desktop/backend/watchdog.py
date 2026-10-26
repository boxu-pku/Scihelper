"""backend/watchdog.py — 软件窗口心跳看门狗（2026-10-26 用户需求：点窗口 ✕ 即完全退出）。

原理：Edge --app 独立窗口（display-mode: standalone）的前端每 2s POST /api/watchdog；
窗口被关闭后心跳停止，本线程检测超时（12s，刷新 F5 的心跳间隙远小于此）即整进程退出。
普通浏览器标签页访问（开发/headless）不发送心跳，且 standalone 标志未置位时永不退出。
"""
from __future__ import annotations

import os
import threading
import time

_lock = threading.Lock()
_last_seen: float | None = None     # 首次收到 standalone 心跳后置位
_started = False

TIMEOUT = 12.0


def status() -> dict:
    with _lock:
        last = _last_seen
    return {
        "ever_beat": last is not None,
        "age": round(time.time() - last, 1) if last is not None else None,
        "timeout": TIMEOUT,
    }


def beat() -> None:
    """软件窗口心跳。"""
    global _last_seen
    with _lock:
        _last_seen = time.time()
        _ensure_thread()


def _ensure_thread() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_watch, daemon=True).start()


def _watch() -> None:
    while True:
        time.sleep(2.0)
        with _lock:
            last = _last_seen
        if last is not None and time.time() - last > TIMEOUT:
            # 软件窗口已关闭（心跳消失且非刷新间隙）：完全退出。
            # 写操作均为即时原子落盘，直接退出无数据风险。
            os._exit(0)
