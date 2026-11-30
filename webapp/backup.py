# -*- coding: utf-8 -*-
"""backup.py — userdata.json 轮换备份（2026-10-24 P5）。

不动 data.py 的写入路径：由 app.py 定时器调用——文件 mtime 变化即轮换一份副本，
保留最近 5 代（userdata.bak.1 最新 … .5 最旧）。防误写/损坏/不可逆误操作。
"""
import os
import threading

APP_DIR = os.path.dirname(os.path.abspath(__file__))   # webapp/
REPO_ROOT = os.path.dirname(APP_DIR)                 # 仓库根（文献库浏览器/）
DATA_DIR = os.path.join(REPO_ROOT, "data")
USERDATA = os.path.join(DATA_DIR, "userdata.json")
KEEP = 5

_last_mtime = None
_lock = threading.Lock()


def _confine(path, root):
    full = os.path.realpath(os.path.abspath(path))
    rootr = os.path.realpath(os.path.abspath(root))
    if full != rootr and not full.startswith(rootr + os.sep):
        raise ValueError("path escapes allowed dir: " + full)
    return full


def backup_if_changed(force=False):
    """userdata.json mtime 变化时轮换备份。返回本次是否写了新备份。
    启动 force=True 时若 .bak.1 内容与当前一致则不轮换（防每日重启稀释历史窗口）。"""
    global _last_mtime
    with _lock:
        if not os.path.isfile(USERDATA):
            return False
        mtime = os.path.getmtime(USERDATA)
        if not force and mtime == _last_mtime:
            return False
        from pathlib import Path
        import shutil
        bak1 = _confine(os.path.join(DATA_DIR, "userdata.bak.1"), DATA_DIR)
        if force and os.path.isfile(bak1) and os.path.getsize(bak1) == os.path.getsize(USERDATA):
            import filecmp
            if filecmp.cmp(bak1, USERDATA, shallow=False):
                _last_mtime = mtime
                return False   # 内容未变：不动备份代际
        # 轮换：.4→.5 … .1→.2，当前→.1
        for i in range(KEEP - 1, 0, -1):
            src = _confine(os.path.join(DATA_DIR, "userdata.bak.%d" % i), DATA_DIR)
            dst = os.path.join(DATA_DIR, "userdata.bak.%d" % (i + 1))
            if os.path.isfile(src):
                try:
                    os.replace(src, _confine(dst, DATA_DIR))
                except OSError:
                    pass
        try:
            shutil.copyfile(USERDATA, bak1)
        except OSError:
            return False
        _last_mtime = mtime
        return True


def start_timer(interval=600):
    """app.py 启动时挂后台定时器（10 分钟检查一次）。"""
    def loop():
        import time
        while True:
            time.sleep(interval)
            try:
                backup_if_changed()
            except Exception:
                pass
    threading.Thread(target=loop, daemon=True).start()
    backup_if_changed(force=True)   # 启动即留一份


if __name__ == "__main__":
    print("backup written:", backup_if_changed(force=True))
    for i in range(1, KEEP + 1):
        fp = os.path.join(DATA_DIR, "userdata.bak.%d" % i)
        print(fp, os.path.getsize(fp) if os.path.isfile(fp) else "-")
