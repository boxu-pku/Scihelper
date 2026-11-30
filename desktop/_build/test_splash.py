"""启动提示窗回归测试（0.9.24）。

0.9.24 的用户诉求：双击后鼠标要有"转圈等待"，别让人觉得没点上。
这里只验证机制本身——窗能建、能撤、光标类资源是 IDC_APPSTARTING（箭头+转圈）、
重复 start/close 不出异常、非 Windows 平台安静跳过。真实观感靠装机实测。
"""
from __future__ import annotations

import ctypes
import sys
import time
import unittest

from backend import splash


def _wait(cond, timeout: float = 4.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.02)
    return False


class SplashTests(unittest.TestCase):
    def setUp(self):
        splash._state.update({"hwnd": 0, "closed": False, "thread": None})
        splash._state.pop("error", None)

    def test_start_close_cycle(self):
        if sys.platform != "win32":
            splash.start()
            splash.close()
            return
        splash.start(delay=0.0)
        self.assertTrue(_wait(lambda: splash._state["hwnd"]), "提示窗没有建出来")
        hwnd = splash._state["hwnd"]
        u = ctypes.WinDLL("user32")
        self.assertEqual(u.IsWindowVisible(ctypes.c_void_p(hwnd)), 1, "提示窗不可见")

        splash.close()
        self.assertTrue(_wait(lambda: splash._state["hwnd"] == 0, 3.0), "close() 之后窗口还活着")
        self.assertFalse(splash._state.get("error"), "绘制/消息处理抛过异常：%r" % splash._state.get("error"))

    def test_class_cursor_is_appstarting(self):
        """窗口类光标必须是 IDC_APPSTARTING——这就是用户说的"鼠标转圈"。"""
        if sys.platform != "win32":
            self.skipTest("仅 Windows")
        u = ctypes.WinDLL("user32")
        splash.start(delay=0.0)
        try:
            self.assertTrue(_wait(lambda: splash._state["hwnd"]), "提示窗没有建出来")
            hwnd = splash._state["hwnd"]
            GCLP_HCURSOR = -12
            got = u.GetClassLongPtrW(ctypes.c_void_p(hwnd), GCLP_HCURSOR)
            expect = u.LoadCursorW(None, 32650)          # IDC_APPSTARTING
            self.assertEqual(got, expect, "窗口类光标不是箭头+转圈")
        finally:
            splash.close()

    def test_close_before_window_and_double_close(self):
        if sys.platform != "win32":
            return
        splash.close()                                   # 还没 start 就 close：不许抛
        splash.start(delay=0.15)
        splash.close()                                   # 建窗前就 close：线程里要自检并退场
        time.sleep(0.2)
        splash.close()                                   # 重复 close 幂等
        time.sleep(0.4)
        self.assertEqual(splash._state["hwnd"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
