"""desktop/_build/catalog_tool.py — 文献库目录库运维（2026-11-28）。

用法（在 desktop 目录下，PYTHONPATH=desktop）：

    python -X utf8 _build/catalog_tool.py scan
    python -X utf8 _build/catalog_tool.py ingest
    python -X utf8 _build/catalog_tool.py infer
    python -X utf8 _build/catalog_tool.py render --dry
    python -X utf8 _build/catalog_tool.py render --apply
    python -X utf8 _build/catalog_tool.py stats
    python -X utf8 _build/catalog_tool.py dups
    python -X utf8 _build/catalog_tool.py dedupe --dry | --apply
    python -X utf8 _build/catalog_tool.py store --dry | --apply
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.domain import catalog  # noqa: E402


def cmd_scan(args):
    t0 = time.time()
    st = catalog.scan(rehash=args.rehash)
    st["seconds"] = round(time.time() - t0, 1)
    print(st)
    print(catalog.stats())


def cmd_ingest(args):
    total = {"matched": 0, "unmatched": []}
    for topic in catalog.topic_dirs():
        r = catalog.ingest_topic(topic)
        total["matched"] += r["matched"]
        if r["unmatched"]:
            total["unmatched"].append((topic, r["unmatched"][:3]))
    print("matched sections:", total["matched"])
    for t, names in total["unmatched"]:
        print("  未匹配", t, names)


def cmd_infer(args):
    print(catalog.infer_crossrefs())
    print(catalog.stats())


def cmd_render(args):
    out = catalog.render_all(apply=not args.dry)
    for r in out:
        if r.get("changed") or args.verbose:
            print(("%-24s" % r["topic"]), "changed" if r["changed"] else "same",
                  "crossref=%d" % r["items"], r.get("bytes") or "")


def cmd_stats(args):
    print(catalog.stats())
    with catalog.connection() as db:
        for row in db.execute(
                "SELECT t.name, COUNT(l.paper_id) n FROM topics t JOIN links l ON l.topic=t.name "
                "AND l.role='primary' GROUP BY t.name ORDER BY t.name"):
            print("  %-26s %3d" % (row["name"], row["n"]))


def cmd_dups(args):
    groups = catalog.duplicates()
    print("重复组 %d，涉及文件 %d" % (len(groups), sum(g["count"] for g in groups)))
    total = 0
    for g in groups:
        print("- sha %s ×%d" % (g["sha"], g["count"]))
        for f in g["files"]:
            print("    [%s] %s (%.1f MB)" % (f["role"], f["rel"], f["size"] / 1e6))
            total += f["size"]
    print("按「保留 primary、其余移入回收站」可释放 %.0f MB" % (
        sum(f["size"] for g in groups for f in g["files"] if f["role"] != "primary") / 1e6))


def cmd_dedupe(args):
    groups = catalog.duplicates()
    trash = catalog.pdf_root() / "_主题回收站" / ("dedupe_" + time.strftime("%Y%m%d_%H%M%S"))
    moved, freed = [], 0
    for g in groups:
        keep = next((f for f in g["files"] if f["role"] == "primary"), None)
        if keep is None:
            # 没有 primary（全部被标注 copy）：保留路径最短的一条
            keep = min(g["files"], key=lambda f: len(f["rel"]))
        for f in g["files"]:
            if f["rel"] == keep["rel"]:
                continue
            src = catalog.root() / f["rel"]
            dst = trash / Path(f["rel"]).name
            if not src.is_file():
                continue
            freed += src.stat().st_size
            if args.apply:
                dst.parent.mkdir(parents=True, exist_ok=True)
                i = 1
                while dst.exists():
                    i += 1
                    dst = dst.with_name("%s (%d)%s" % (Path(f["rel"]).stem, i, Path(f["rel"]).suffix))
                shutil.move(str(src), str(dst))
                # 副本上若挂着阅读记录，改指保留的那份（内容相同，笔记跟人走）
                _repoint_attachment(f["rel"], keep["rel"])
                with catalog.connection() as db:
                    db.execute("DELETE FROM files WHERE rel=?", (f["rel"],))
                    db.commit()
            moved.append((f["rel"], str(dst.relative_to(catalog.root())))
                         if args.apply else (f["rel"], "→ 回收站"))
    for rel, dst in moved:
        print(("MOVED " if args.apply else "DRY   ") + rel + "  =>  " + dst)
    print("共 %d 个副本，可释放 %.0f MB%s" % (
        len(moved), freed / 1e6, "" if args.apply else "（dry run，未执行）"))
    if args.apply:
        catalog.scan()
        print(catalog.stats())


def cmd_store(args):
    """正本集中：primary 文件 → 文献PDF/_正本/，原主题目录建硬链接镜像。"""
    store = catalog.pdf_root() / catalog.STORE_DIR
    plan = []
    with catalog.connection() as db:
        rows = db.execute(
            "SELECT rel, paper_id FROM files WHERE role='primary' AND paper_id NOT IN "
            "(SELECT paper_id FROM files WHERE role='store')").fetchall()
    for r in rows:
        rel = r["rel"]
        parts = rel.split("/")
        if len(parts) < 3 or parts[1] == catalog.STORE_DIR:
            continue
        plan.append((rel, r["paper_id"]))
    print("待搬正本 %d 个" % len(plan))
    moved, failed = 0, 0
    for rel, paper in plan:
        src = catalog.root() / rel
        dst = store / Path(rel).name
        if not src.is_file():
            print("SKIP 缺文件", rel)
            continue
        if not args.apply:
            continue
        store.mkdir(parents=True, exist_ok=True)
        i = 1
        while dst.exists():
            i += 1
            dst = dst.with_name("%s (%d)%s" % (Path(rel).stem, i, Path(rel).suffix))
        # 同卷 os.replace = 原子改名（不复制，不占空间）
        try:
            os.replace(src, dst)
        except OSError as err:
            print("MOVEFAIL", rel, err)
            failed += 1
            continue
        linked = True
        try:
            os.link(dst, src)   # 原位置留硬链接镜像
        except OSError as err:
            linked = False
            print("LINKFAIL", rel, err)
        new_rel = dst.relative_to(catalog.root()).as_posix()
        with catalog.connection() as db:
            st = dst.stat()
            # 原主题路径仍是 primary（现在它是硬链接镜像，路径不变 → 阅读记录/前端链接都不用改）；
            # `_正本` 那份单独记 role='store'，不参与去重判定也不进扫描。
            db.execute("INSERT OR REPLACE INTO files(rel,paper_id,size,mtime,role) VALUES (?,?,?,?, 'store')",
                       (new_rel, paper, st.st_size, st.st_mtime))
            db.execute("UPDATE files SET size=?, mtime=? WHERE rel=?", (st.st_size, st.st_mtime, rel))
            db.commit()
        # 阅读记录跟随：镜像还在原路径 → attachments.path 不用改（改到 _正本 反而会
        # 掉出文献索引，因为扫描剪枝跳过 _正本）。只有建链接失败才改指正本。
        if not linked:
            _repoint_attachment(rel, new_rel)
        moved += 1
    print("已搬 %d 个（镜像保留在原主题目录）" % moved)


def _repoint_attachment(old_rel: str, new_rel: str) -> int:
    """阅读记录（reading.sqlite3）以 path 记位置：搬动后同步改写，笔记/摘录不丢。

    目标路径已有同 digest 记录时（UNIQUE(path, digest) 冲突），把摘录挂到既有
    attachment 上再删重复行，避免报 IntegrityError 丢笔记。
    """
    dbf = catalog.config.data_dir() / "reading.sqlite3"
    if not dbf.is_file():
        return 0
    import sqlite3
    try:
        with sqlite3.connect(dbf) as db:
            rows = db.execute("SELECT id, digest FROM attachments WHERE path=?", (old_rel,)).fetchall()
            touched = 0
            for aid, digest in rows:
                keep = db.execute("SELECT id FROM attachments WHERE path=? AND digest=? AND id<>?",
                                  (new_rel, digest, aid)).fetchone()
                if keep:
                    db.execute("UPDATE excerpts SET attachment_id=? WHERE attachment_id=?", (keep[0], aid))
                    db.execute("DELETE FROM attachments WHERE id=?", (aid,))
                else:
                    db.execute("UPDATE attachments SET path=? WHERE id=?", (new_rel, aid))
                touched += 1
            db.commit()
            return touched
    except sqlite3.Error as err:
        print("REPOINTFAIL", old_rel, err)
        return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("--rehash", action="store_true"); s.set_defaults(fn=cmd_scan)
    s = sub.add_parser("ingest"); s.set_defaults(fn=cmd_ingest)
    s = sub.add_parser("infer"); s.set_defaults(fn=cmd_infer)
    s = sub.add_parser("render")
    s.add_argument("--dry", action="store_true")
    s.add_argument("--apply", action="store_true")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_render)
    s = sub.add_parser("stats"); s.set_defaults(fn=cmd_stats)
    s = sub.add_parser("dups"); s.set_defaults(fn=cmd_dups)
    s = sub.add_parser("dedupe")
    s.add_argument("--apply", action="store_true"); s.add_argument("--dry", action="store_true")
    s.set_defaults(fn=cmd_dedupe)
    s = sub.add_parser("store")
    s.add_argument("--apply", action="store_true"); s.add_argument("--dry", action="store_true")
    s.set_defaults(fn=cmd_store)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
