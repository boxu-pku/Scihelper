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
import sys
import threading
import time

import uvicorn

from backend import config


def _alert(msg: str) -> None:
    """无控制台场景（pythonw/双击 bat）的可见错误提示。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "文献库", 0x10)
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="文献库桌面版启动器")
    ap.add_argument("--headless", action="store_true", help="不弹窗口，只起 HTTP 服务")
    ap.add_argument("--port", type=int, default=0, help="覆盖端口（默认取 config.toml）")
    args = ap.parse_args()

    sc = config.server_cfg()
    host, port = sc["host"], args.port or sc["port"]

    # 库根探测在起服务前完成（失败即早退，带明确指引；无控制台场景弹窗提示——P4-minor#3）
    try:
        lib = config.library_root()
    except Exception as e:
        print("[launcher] 错误:", e, file=sys.stderr)
        _alert("文献库启动失败：\n\n%s\n\n请把软件文件夹放到「研究文献库」内/旁，"
               "或按提示编辑 config.toml 填写库根路径。" % e)
        raise SystemExit(1)
    print("[launcher] 库根:", lib)

    uconf = uvicorn.Config("backend.main:app", host=host, port=port, log_level="warning")
    server = uvicorn.Server(uconf)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    # bind 失败（端口被占/重复启动）时 uvicorn 线程会直接退出——给等待循环加失败出口，
    # 否则主线程静默挂起（pythonw 无控制台，用户毫无提示）。验收 P0-minor#1。
    while not server.started:
        if not t.is_alive():
            _alert("文献库启动失败：端口 %d 可能被占用。\n\n若软件已在运行，请直接使用已有窗口；"
                   "否则换端口启动：命令行加 --port 8791" % port)
            raise SystemExit("[launcher] 服务启动失败：端口 %d 可能被占用（试试 --port 换端口）" % port)
        time.sleep(0.05)

    url = "http://%s:%d/" % (host, port)
    if args.headless:
        print("[launcher] headless 模式:", url)
        try:
            while t.is_alive():
                time.sleep(3600)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    import webview                     # 延迟导入：headless/打包环境不需要 GUI 栈
    ui = config.ui_cfg()
    print("[launcher] 打开窗口:", url)
    window = webview.create_window(
        ui["title"], url,
        width=ui["width"], height=ui["height"],
        min_size=(ui["min_width"], ui["min_height"]),
    )

    def _on_closed():
        server.should_exit = True

    window.events.closed += _on_closed
    webview.start()
    server.should_exit = True
    t.join(timeout=5)


if __name__ == "__main__":
    main()
