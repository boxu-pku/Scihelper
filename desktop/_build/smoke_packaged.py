"""对 PyInstaller/安装后的 exe 做隔离冒烟测试。

用法：python _build/smoke_packaged.py "path/to/文献库.exe"
只使用临时文献库和临时配置，不读取真实用户数据。
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.parse import quote


def request(port: int, route: str, *, payload: dict | None = None) -> tuple[int, dict | str]:
    """固定环回 HTTP 客户端；route 只能是本服务的相对路径。"""
    if not route.startswith("/") or route.startswith("//"):
        raise ValueError("invalid local test route")
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST" if payload is not None else "GET", route, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = raw
        return response.status, parsed
    finally:
        conn.close()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    exe = args.exe.resolve()
    if not exe.is_file():
        raise SystemExit("exe 不存在：%s" % exe)

    root = Path(tempfile.mkdtemp(prefix="litlib packaged 测试 "))
    library = root / "临时 文献库"
    for marker in ("文献PDF", "我的笔记"):
        (library / marker).mkdir(parents=True)
    config_dir = root / "独立配置"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(
        "[paths]\nlibrary_root = " + json.dumps(str(library), ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    work = root / "非源码工作目录"
    work.mkdir()
    log_path = root / "packaged.log"
    port = free_port()
    env = os.environ.copy()
    env["LITLIB_CONFIG_DIR"] = str(config_dir)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PATH"] = os.pathsep.join([
        os.environ.get("SystemRoot", r"C:\Windows") + r"\System32",
        os.environ.get("SystemRoot", r"C:\Windows"),
    ])

    process = None
    try:
        with log_path.open("ab") as log:
            process = subprocess.Popen(
                [str(exe), "--headless", "--port", str(port)],
                cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            deadline = time.time() + 60
            while True:
                if process.poll() is not None:
                    raise RuntimeError("exe 提前退出，代码 %s" % process.returncode)
                try:
                    status, health = request(port, "/health")
                    if status == 200:
                        break
                except Exception:
                    if time.time() >= deadline:
                        raise RuntimeError("等待 /health 超时")
                    time.sleep(0.25)

        assert health.get("app") == "desktop", health
        assert health.get("library_root_ok") is True, health
        status, home = request(port, "/")
        assert status == 200 and "<html" in str(home).lower(), "前端首页不可用"
        status, manual = request(port, "/manual/index.html")
        assert status == 200 and "<title>科研通用户手册</title>" in manual, "离线手册不可用"
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            for name in ("科研通用户手册.pdf", "练习-温度采样.pdf"):
                conn.request("GET", "/manual/" + quote(name))
                response = conn.getresponse()
                assert response.status == 200 and response.read().startswith(b"%PDF-"), name
        finally:
            conn.close()
        status, _ = request(port, "/api/data")
        assert status == 200, "/api/data 不可用"
        status, _ = request(port, "/api/refs")
        assert status == 200, "/api/refs 不可用"
        marker = "安装版隔离测试待办"
        status, added = request(port, "/api/tasks", payload={"action": "add", "text": marker})
        assert status == 200 and added.get("ok") is True, added
        userdata = library / "文献库浏览器" / "data" / "userdata.json"
        refs = library / "文献库浏览器" / "data" / "refs.json"
        assert marker in userdata.read_text(encoding="utf-8"), "待办未写入所选库"
        assert refs.is_file(), "refs.json 未写入所选库"
        stop(process)
        process = None

        # Windows 快捷方式没有控制台或重定向的日志句柄。NUL 也是有效句柄，
        # 不能覆盖 PyInstaller 此时把 sys.stdout 和 sys.stderr 设为 None 的情形。
        with log_path.open("ab") as log:
            stdio = {"stdout": log, "stderr": subprocess.STDOUT}
            if os.name == "nt":
                startup = subprocess.STARTUPINFO()
                startup.dwFlags = subprocess.STARTF_USESTDHANDLES
                startup.hStdInput = startup.hStdOutput = startup.hStdError = 0
                stdio = {"startupinfo": startup, "creationflags": subprocess.DETACHED_PROCESS}
            process = subprocess.Popen(
                [str(exe), "--headless", "--port", str(port)],
                cwd=work, env=env, **stdio,
            )
            deadline = time.time() + 60
            while True:
                try:
                    _, tasks = request(port, "/api/tasks")
                    if marker in json.dumps(tasks, ensure_ascii=False):
                        break
                except Exception:
                    pass
                if process.poll() is not None or time.time() >= deadline:
                    raise RuntimeError("重启后待办未保留")
                time.sleep(0.25)

        print(json.dumps({
            "ok": True,
            "exe": str(exe),
            "health": health,
            "frontend": True,
            "metadata_write": True,
            "restart_persistence": True,
            "restart_without_console_handles": os.name == "nt",
            "isolated_test_dir": str(root),
        }, ensure_ascii=False, indent=2))
    except Exception:
        if log_path.is_file():
            print("--- packaged.log ---")
            print(log_path.read_text(encoding="utf-8", errors="replace"))
        print("隔离测试目录保留供检查：%s" % root)
        raise
    finally:
        if process is not None:
            stop(process)


if __name__ == "__main__":
    main()
