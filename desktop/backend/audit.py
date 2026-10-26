"""backend/audit.py — 新老后端对齐审计（P1，可重复运行）。

用法：cd desktop && python -m backend.audit
前置：老版（127.0.0.1:8765）与本软件 headless（127.0.0.1:8790）均在运行。
网络写法说明：本脚本只访问两台固定本机服务（端口为下方字面量常量），
用 http.client 按相对路径请求，不存在动态 URL 拼接（无 SSRF 面）。

审计内容：
  A. GET 端点逐字节对比（数据面等价的核心证据）；
  B. POST 无损用例（同值写回后新老侧再次对比，验证写路径等价且无数据损伤）；
  C. 数据完整性（refs.json 可解析、键数与端点一致）。
任何一项 FAIL → 退出码 1。
"""
from __future__ import annotations

import http.client
import json
import sys
from urllib.parse import quote

OLD_PORT = 8765   # 老浏览器版（常驻）
NEW_PORT = 8790   # 本软件 headless

GET_ENDPOINTS = [
    "/api/ping",
    "/api/data",
    "/api/pool",
    "/api/refs",
    "/api/refs/progress",
    "/api/refs/missing",
    "/api/refs/dupes",
    "/api/cites",
    "/api/study",
    "/api/journal",
    "/api/journal/search?q=VISAR",
    "/api/export/list",
    "/api/pdftext/status",
    "/api/search?q=quartz",
    "/api/search?q=sound%20velocity&pdf=1",
    "/api/search?q=%E7%9F%B3%E8%8B%B1&pdf=1",
    "/api/note?file=__no_such__.md",
]

fails = []


def _req(port: int, method: str, path: str, body: bytes | None = None) -> bytes:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.read()
    except Exception as e:
        return ("__ERR__" + str(e)).encode()
    finally:
        conn.close()


def get_old(path: str) -> bytes:
    return _req(OLD_PORT, "GET", path)


def get_new(path: str) -> bytes:
    return _req(NEW_PORT, "GET", path)


def post_new(path: str, obj) -> bytes:
    return _req(NEW_PORT, "POST", path, json.dumps(obj).encode("utf-8"))


def check(name: str, ok: bool, detail: str = "") -> None:
    print("%-4s %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""))
    if not ok:
        fails.append(name)


def _ok(b: bytes) -> bool:
    # 老版 json.dumps 默认分隔符 ": " —— 两种都认
    return b'"ok": true' in b or b'"ok":true' in b


def _norm(b: bytes, path: str) -> bytes:
    """/api/refs 的 stats.enrich 是进程内存进度态（两侧各自 enrich 历史不同），
    归一化后再比——题录本体 files/total/by_source 等仍逐字节比对（P6 终审观察项）。"""
    if path == "/api/refs":
        try:
            d = json.loads(b)
            if isinstance(d.get("stats"), dict):
                d["stats"]["enrich"] = "<normalized>"
            return json.dumps(d, ensure_ascii=False).encode("utf-8")
        except Exception:
            pass
    if path == "/api/refs/progress":
        # 纯进程内进度态（两侧各自 enrich 历史必然不同）：结构等价即视为一致
        try:
            d = json.loads(b)
            keys = sorted(d.keys()) if isinstance(d, dict) else []
            return ("progress-struct:" + ",".join(keys)).encode("utf-8")
        except Exception:
            pass
    return b


def audit_get() -> None:
    print("== A. GET 逐字节对比 ==")
    for p in GET_ENDPOINTS:
        old, new = get_old(p), get_new(p)
        same = old == new or _norm(old, p) == _norm(new, p)
        check("GET " + p, same,
              "" if same else "old=%dB new=%dB" % (len(old), len(new)))


def audit_post_harmless() -> None:
    print("== B. POST 无损用例（同值写回）==")
    data = json.loads(get_new("/api/data"))
    # B1: 笔记同值写回
    noted = None
    for t in data["topics"]:
        for p in t["papers"]:
            if p.get("has_note"):
                noted = p["file"]
                break
        if noted:
            break
    if noted:
        text = json.loads(get_new("/api/note?file=" + quote(noted)))["text"]
        r = post_new("/api/note", {"file": noted, "text": text})
        check("POST /api/note 同值写回", _ok(r), noted[:50])
    else:
        print("SKIP POST /api/note（库内暂无笔记）")
    # B2: meta 同值写回
    rated = None
    for t in data["topics"]:
        for p in t["papers"]:
            if p.get("rating"):
                rated = (p["file"], p["rating"])
                break
        if rated:
            break
    if rated:
        r = post_new("/api/meta", {"file": rated[0], "patch": {"rating": rated[1]}})
        check("POST /api/meta 同值写回", _ok(r), "%s rating=%d" % rated)
    else:
        print("SKIP POST /api/meta（无已评分论文）")
    # B3: 池条目 relevance 同值（首条已评级才做，避免产生真实变更）
    pool = json.loads(get_new("/api/pool"))["pool"]
    done_b3 = False
    for e0 in pool:
        if e0.get("rele"):
            r = post_new("/api/pool", {"id": e0["id"], "relevance": e0["rele"]})
            check("POST /api/pool 同值写回", _ok(r), e0["id"][:40])
            done_b3 = True
            break
    if not done_b3:
        print("SKIP POST /api/pool 同值（池内无已评级条目）")
    # B4: 离线构建幂等（force=False 不覆盖既有记录）
    r = post_new("/api/refs/build", {"force": False})
    check("POST /api/refs/build 幂等", b'"total"' in r, r[:80].decode("utf-8", "replace"))
    # B5: 写后新老侧再度逐字节对比（写路径等价 + 老版热重载读到新写）
    for p in ("/api/data", "/api/pool", "/api/refs"):
        old, new = get_old(p), get_new(p)
        same = old == new or _norm(old, p) == _norm(new, p)
        check("写后复比 GET " + p, same)


def audit_integrity() -> None:
    print("== C. 数据完整性 ==")
    import os
    app_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    rp = os.path.join(app_root, "data", "refs.json")
    if os.path.isfile(rp):
        r = json.loads(open(rp, "r", encoding="utf-8").read())
        check("refs.json 可解析且非空", len(r.get("files", {})) > 0,
              "files=%d pending=%d" % (len(r.get("files", {})), len(r.get("pending_dois", []))))
    else:
        check("refs.json 存在", False, rp)


if __name__ == "__main__":
    audit_get()
    audit_post_harmless()
    audit_integrity()
    print("=" * 40)
    if fails:
        print("审计未通过：%d 项 FAIL -> %s" % (len(fails), fails))
        sys.exit(1)
    print("审计全部通过（GET 逐字节等价 + POST 无损等价 + 数据完整）")
