"""真模型端到端实测（手动脚本，不进 CI）：在临时假库里用真实 LLM 跑一遍内置「整理收件箱」。

打桩测试只能验证机制，验证不了真模型是否照新协议把活干完。这里镜像真实库的主题判据与
总索引（只读拷贝），收件箱放四类典型内容的**副本**：带文本层的论文、扫描版节选、子文件夹
里的整本书、压缩包与系统垃圾。全程不写真实文献库（启动即断言库根在临时目录下）。

前提：本机已配置 AI（%LOCALAPPDATA%\\ReKang\\LitLib\\config.toml 的 [ai] 节），Key 不会打印。
运行（desktop/ 目录下）：
    $env:PYTHONPATH = <desktop>; .venv-build\\Scripts\\python.exe -X utf8 _build\\e2e_ai_real.py [--keep] [--model 名]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

_ap = argparse.ArgumentParser()
_ap.add_argument("--keep", action="store_true", help="结束后保留临时库（便于查看产物）")
_ap.add_argument("--model", default="", help="临时覆盖模型名")
_ap.add_argument("--timeout", type=int, default=1500, help="总时限（秒）")
_ap.add_argument("--history", type=Path, default=None,
                 help="把一份真实的 ai_chat.json 只读拷进假库当历史（复现「凭旧历史断言现状」那类问题）")
_ARGS = _ap.parse_args()

from backend import config  # 先读真实激活 profile；随后才切到临时配置目录

REAL_LIB = config.library_root()
_AI = config.ai_cfg()
if not (_AI.get("base_url") and (_AI.get("model") or _ARGS.model)
        and (_AI.get("api_key") or _AI.get("allow_local"))):
    sys.exit("本机还没有配置 AI（Base URL / Key / 模型），无法做真模型实测")

_TMP = Path(tempfile.mkdtemp(prefix="litlib e2e 真模型 "))
_LIB = _TMP / "库"
_CFG = _TMP / "用户配置"
(_LIB / "文献PDF").mkdir(parents=True)
(_LIB / "我的笔记").mkdir()
_CFG.mkdir()
_model = _ARGS.model or _AI["model"]
(_CFG / "config.toml").write_text(
    "[paths]\nlibrary_root = %s\n[server]\nport = 8791\n[ai]\nbase_url = %s\napi_key = %s\nmodel = %s\n"
    "timeout_s = %d\nallow_local = %s\n" % (
        json.dumps(str(_LIB), ensure_ascii=False), json.dumps(_AI["base_url"]),
        json.dumps(_AI["api_key"]), json.dumps(_model), int(_AI.get("timeout_s", 300)),
        "true" if _AI.get("allow_local") else "false"),
    encoding="utf-8")
os.environ["LITLIB_CONFIG_DIR"] = str(_CFG)
config._config_cache = None
if _ARGS.history:                                  # aichat 在导入时读 ai_chat.json——拷贝必须先于导入
    _hist_dst = _LIB / "文献库浏览器" / "data" / "desktop" / "ai_chat.json"
    _hist_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_ARGS.history, _hist_dst)

from backend.domain import ai, aichat  # noqa: E402

assert Path(str(config.library_root())).resolve() != REAL_LIB.resolve() and _TMP in config.library_root().parents, \
    "库根没有落在临时目录，拒绝继续"


def _build():
    """镜像真实库：主题文件夹＋内容简介（归类判据来源）＋总索引；收件箱放四类典型内容的副本。"""
    n = 0
    for t in sorted((REAL_LIB / "文献PDF").iterdir()):
        if t.is_dir() and not t.name.startswith(("_", ".")):
            d = _LIB / "文献PDF" / t.name
            d.mkdir()
            if (t / "内容简介.md").is_file():
                shutil.copy2(t / "内容简介.md", d / "内容简介.md")
                n += 1
    shutil.copy2(REAL_LIB / "已下载文献总索引.md", _LIB / "已下载文献总索引.md")
    ri, ib = REAL_LIB / "_文献收件箱", _LIB / "_文献收件箱"
    ib.mkdir()
    shutil.copy2(ri / "081101_1_5.0251119.pdf", ib / "081101_1_5.0251119.pdf")          # 带文本层的论文
    shutil.copy2(ri / "Zeldovich Raizer1.pdf", ib / "Zeldovich Raizer1.pdf")            # 扫描版节选（无文本层）
    (ib / "Zeldovich" / "英文版").mkdir(parents=True)
    book = ri / "Zeldovich" / "英文版" / "Volume-1-en.pdf"
    if not book.is_file():                         # 真实收件箱内容会变化；根目录副本只读拷入假库子目录
        book = ri / "Volume-1-en.pdf"
    shutil.copy2(book, ib / "Zeldovich" / "英文版" / "Volume-1-en.pdf")             # 子文件夹里的整本书
    (ib / "Zeldovich.zip").write_bytes(b"PK\x03\x04fake")                               # 压缩包
    (ib / "__MACOSX").mkdir()
    (ib / "__MACOSX" / ".DS_Store").write_bytes(b"\x00")                                # 系统垃圾
    print("假库：%s（镜像 %d 个主题的内容简介）｜模型：%s%s" % (
        _TMP, n, _model, "｜带历史会话（--history）" if _ARGS.history else ""))


def _run():
    aichat.set_full_access(True)
    macro = next(m for m in aichat.snapshot_state()["macros"] if m["id"] == "m-sort-inbox")
    t0 = time.time()
    seen, idle_since = 0, None
    aichat.send(macro["prompt"])
    while time.time() - t0 < _ARGS.timeout:
        snap = aichat.snapshot_state()
        for m in snap["messages"][seen:]:
            role = m.get("role")
            if role == "tool":
                body = str(m.get("result") or "")
                print("  [%s] 🔧%s %s %s｜%s\n        → %s" % (
                    m.get("ts"), "" if m.get("ok") else "✗", m.get("name"), json.dumps(m.get("args") or {},
                                                                                    ensure_ascii=False)[:300],
                    m.get("say") or "", body[:260].replace("\n", " / ")))
            else:
                print("  [%s] %s %s" % (m.get("ts"), "🧑" if role == "user" else "🤖",
                                       str(m.get("content") or "")[:700].replace("\n", " / ")))
        seen = len(snap["messages"])
        busy = snap["running"] or ai.sort_status()["running"]
        idle_since = None if busy else (idle_since or time.time())
        if idle_since and time.time() - idle_since > 20:      # 连续 20s 无回合、无批次、无唤醒 → 收工
            break
        time.sleep(1)
    else:
        print("！！超时：%ds" % _ARGS.timeout)
    print("\n用时 %.0fs｜工具调用 %d 次｜LLM 出错：%s" % (
        time.time() - t0, sum(1 for m in aichat.snapshot_state()["messages"] if m.get("role") == "tool"),
        aichat.snapshot_state()["turn_error"] or "无"))


def _report():
    lib = Path(str(config.library_root()))
    print("\n==== 收件箱剩余 ====")
    for root, dirs, names in os.walk(lib / "_文献收件箱"):
        dirs[:] = [d for d in dirs]
        for n in sorted(names):
            print("  ", os.path.relpath(os.path.join(root, n), lib))
    print("==== 本轮新落进主题的文件 ====")
    t0 = time.mktime(time.strptime(_START, "%Y-%m-%d %H:%M")) - 120
    for p in sorted((lib / "文献PDF").rglob("*")):
        if p.is_file() and p.name != "内容简介.md" and p.stat().st_mtime >= t0:
            print("  ", p.relative_to(lib), "(%.0f KB)" % (p.stat().st_size / 1024))
    print("==== 回收站 AI移入 ====")
    for p in sorted((lib / "_文献回收站").rglob("*")):
        if p.is_file():
            print("  ", p.relative_to(lib))
    print("==== 移动日志 ====")
    log = config.data_dir() / "ai_backup" / "_moves.jsonl"
    if log.is_file():
        print(log.read_text(encoding="utf-8").rstrip())
    else:
        print("  （无）")


_START = time.strftime("%Y-%m-%d %H:%M")
_build()
try:
    _run()
    _report()
finally:
    if _ARGS.keep:
        print("\n临时库保留在：%s" % _TMP)
    else:
        shutil.rmtree(_TMP, ignore_errors=True)
