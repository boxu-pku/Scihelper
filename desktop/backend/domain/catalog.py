"""backend/domain/catalog.py — 文献库目录数据库（2026-11-28 三步改造·步骤 1）。

问题背景：旧管理方式把「文件放在哪个文件夹」当成「文献属于哪个主题」，一篇文献
只能落在一个主题里；跨主题只能复制副本（`(重复副本)`）或手写一条假路径。

这里的拆法：
    papers  一篇文献一行，主键 = PDF 内容 SHA-256 —— 内容寻址，改名/搬目录不换身份
    files   每个物理文件一行（rel 相对库根），同一 sha 的多份副本都记在这里
    topics  主题（`文献PDF/` 下的文件夹）
    links   文献↔主题 多对多，role = primary | secondary

数据库落在 `文献库浏览器/data/library.db`，与 refs.json / userdata.json 同级。

内容简介.md 的人工正文保持逐字不动，只在文末维护一段：

    <!-- auto:crossref:begin -->
    ## 交叉引用（其它主题，同一文件不重复存放）
    - `文件名.pdf` · [来源主题](../<主题>/<文件名.pdf>) —— 说明
    <!-- auto:crossref:end -->

由 links 表渲染，保证「在哪个主题里都能看到这篇文献」，且只有一份文件。
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from backend import config

BRIEF_NAME = "内容简介.md"
PDF_DIR = "文献PDF"
STORE_DIR = "_正本"
CROSS_BEGIN = "<!-- auto:crossref:begin -->"
CROSS_END = "<!-- auto:crossref:end -->"
CROSS_TITLE = "## 交叉引用（其它主题，同一文件不重复存放）"
SKIP_DIRS = {"_待分类", "_主题回收站", STORE_DIR}
ROOT_INDEX_NAME = "已下载文献总索引.md"
INDEX_BEGIN = "<!-- auto:index:begin -->"
INDEX_END = "<!-- auto:index:end -->"

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


# ================================================================ 基础

def root() -> Path:
    return Path(str(config.library_root()))


def pdf_root() -> Path:
    return root() / PDF_DIR


def db_path() -> Path:
    return config.data_dir() / "library.db"


def topic_dirs() -> list[str]:
    """文献PDF/ 下的主题文件夹名（排除 _待分类/_主题回收站/_正本 与隐藏目录）。"""
    d = pdf_root()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.iterdir()):
        if not p.is_dir() or p.name.startswith(".") or p.name in SKIP_DIRS:
            continue
        out.append(p.name)
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def connection():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=15) as db:
        db.row_factory = sqlite3.Row
        _init(db)
        yield db


def _init(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS topics(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL DEFAULT 'topic',   -- topic | special
            ord INTEGER NOT NULL DEFAULT 0,
            brief_md TEXT NOT NULL DEFAULT '',    -- 最近一次读到的 内容简介.md 正文
            brief_hash TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS papers(
            id TEXT PRIMARY KEY,                  -- sha256
            sha256 TEXT NOT NULL UNIQUE,
            size INTEGER NOT NULL DEFAULT 0,
            filename TEXT NOT NULL DEFAULT '',    -- 规范显示名
            title TEXT, authors TEXT, year TEXT, venue TEXT,
            doi TEXT, arxiv TEXT, lang TEXT,
            digest_rel TEXT,                      -- 配套详解 md（相对库根）
            status TEXT NOT NULL DEFAULT 'ok',    -- ok | missing
            added_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS files(
            rel TEXT PRIMARY KEY,                 -- 相对库根，posix 风格
            paper_id TEXT NOT NULL,
            size INTEGER NOT NULL DEFAULT 0,
            mtime REAL NOT NULL DEFAULT 0,
            role TEXT NOT NULL DEFAULT 'primary'  -- primary | copy
        );
        CREATE TABLE IF NOT EXISTS links(
            paper_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'secondary',  -- primary | secondary
            section_md TEXT NOT NULL DEFAULT '',    -- primary 的内容简介节正文
            note TEXT NOT NULL DEFAULT '',          -- secondary 的一句话说明
            ord INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (paper_id, topic)
        );
        CREATE INDEX IF NOT EXISTS idx_files_paper ON files(paper_id);
        CREATE INDEX IF NOT EXISTS idx_links_topic ON links(topic, role);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
        """
    )


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _rel(path: Path) -> str:
    return path.relative_to(root()).as_posix()


# ================================================================ 扫描

def scan(progress=None, rehash: bool = False) -> dict:
    """把 `文献PDF/<主题>/**/*.pdf` 全部登记进 papers/files。

    sha256 有 (size, mtime) 缓存，重复扫描只算新文件。返回统计。
    """
    stats = {"seen": 0, "hashed": 0, "new": 0, "copies": 0, "skipped": 0}
    d = pdf_root()
    if not d.is_dir():
        return stats
    with connection() as db:
        for name in topic_dirs():
            db.execute(
                "INSERT INTO topics(name, kind, ord) VALUES (?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET ord=excluded.ord, kind=excluded.kind",
                (name, "special" if not re.match(r"^\d{2}_", name) else "topic",
                 _topic_ord(name)),
            )
        known = {r["rel"]: r for r in db.execute("SELECT rel, paper_id, size, mtime FROM files")}
        for topic in topic_dirs():
            tdir = d / topic
            for p in sorted(tdir.rglob("*.pdf")):
                if not p.is_file():
                    continue
                stats["seen"] += 1
                try:
                    rel = _rel(p)
                except ValueError:
                    stats["skipped"] += 1
                    continue
                st = p.stat()
                row = known.get(rel)
                if row and not rehash and row["size"] == st.st_size and abs(row["mtime"] - st.st_mtime) < 1:
                    _link_file(db, rel, row["paper_id"], st,
                               primary=False)   # 已登记的文件不改 role（由 pair 判定决定）
                    continue
                sha = sha256_file(p)
                stats["hashed"] += 1
                is_new = db.execute("SELECT 1 FROM papers WHERE id=?", (sha,)).fetchone() is None
                if is_new:
                    db.execute(
                        "INSERT INTO papers(id, sha256, size, filename, status, added_at, updated_at) "
                        "VALUES (?,?,?,?, 'ok', ?, ?)",
                        (sha, sha, st.st_size, p.name, _now(), _now()),
                    )
                    stats["new"] += 1
                elif db.execute("SELECT 1 FROM files WHERE paper_id=? AND rel<>?", (sha, rel)).fetchone():
                    stats["copies"] += 1
                _link_file(db, rel, sha, st, primary=db.execute(
                    "SELECT 1 FROM files WHERE paper_id=? AND role='primary' AND rel<>?", (sha, rel)).fetchone() is None)
        db.commit()
        _assign_roles(db)
        db.commit()
    return stats


_COPY_MARKERS = ("重复副本", "补充材料", "副本", "拷贝", "copy", "(1)", "(2)", "(3)", "（1）", "（2）")


def _copy_penalty(name: str) -> tuple:
    """副本命名惩罚：带「重复副本/补充材料」的排在正本后面；同名时取路径短的。"""
    low = name.lower()
    pen = sum(1 for m in _COPY_MARKERS if m in low)
    return (pen, len(name))


def _assign_roles(db) -> None:
    """每个 sha 组里挑一个「正本」：命名最干净的 primary，其余标 copy（步骤 2/3 依据）。

    `_正本/` 里的 store 行是集中存放点，不参与 primary/copy 判定。
    """
    for g in db.execute("SELECT paper_id FROM files WHERE role IN ('primary','copy') "
                        "GROUP BY paper_id").fetchall():
        rows = db.execute("SELECT rel FROM files WHERE paper_id=? AND role IN ('primary','copy')",
                          (g["paper_id"],)).fetchall()
        if not rows:
            continue
        best = rows[0]["rel"] if len(rows) == 1 else min(
            rows, key=lambda r: _copy_penalty(os.path.basename(r["rel"])) + (r["rel"],))["rel"]
        for r in rows:
            db.execute("UPDATE files SET role=? WHERE rel=?",
                       ("primary" if r["rel"] == best else "copy", r["rel"]))
        # 去重后 papers.filename 可能还挂着已进回收站的副本名 → 换成存活正本的文件名
        names = {os.path.basename(r["rel"]) for r in rows}
        fn = db.execute("SELECT filename FROM papers WHERE id=?", (g["paper_id"],)).fetchone()
        if fn and fn["filename"] not in names:
            db.execute("UPDATE papers SET filename=? WHERE id=?", (os.path.basename(best), g["paper_id"]))


def _papers_with_other_file(db, paper_id: str, rel: str) -> bool:
    return db.execute("SELECT 1 FROM files WHERE paper_id=? AND rel<>?", (paper_id, rel)).fetchone() is not None


def _link_file(db, rel: str, paper_id: str, st, *, primary: bool) -> None:
    db.execute(
        "INSERT INTO files(rel, paper_id, size, mtime, role) VALUES (?,?,?,?,?) "
        "ON CONFLICT(rel) DO UPDATE SET paper_id=excluded.paper_id, size=excluded.size, "
        "mtime=excluded.mtime, role=excluded.role",
        (rel, paper_id, st.st_size, st.st_mtime, "primary" if primary else "copy"),
    )


def _topic_ord(name: str) -> int:
    m = re.match(r"^(\d{2})_", name)
    return int(m.group(1)) if m else 900


# ================================================================ 内容简介 解析

_SECTION_RE = re.compile(r"^##\s+([^\n]+)\s*$", re.M)
_FIELD_RE = re.compile(r"^\*\*(引用|简介|关联|备注|出处|DOI)\*\*\s*[:：]", re.M)


def _split_brief(text: str) -> tuple[str, list[tuple[str, str]]]:
    """拆成 (头部, [(heading, body), ...])；heading 是 `## ` 后的原文。"""
    text = _strip_crossref(text)
    matches = list(_SECTION_RE.finditer(text))
    if not matches:
        return text, []
    head = text[: matches[0].start()]
    blocks = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        blocks.append((m.group(1).strip(), text[m.end():end]))
    return head, blocks


def _strip_crossref(text: str) -> str:
    """去掉已有的自动交叉引用块（含前后空行），保证幂等。"""
    if CROSS_BEGIN not in text:
        return text
    start = text.index(CROSS_BEGIN)
    end = text.find(CROSS_END, start)
    if end < 0:
        return text[:start]
    tail = text[end + len(CROSS_END):]
    return text[:start].rstrip() + "\n" + tail.lstrip("\n")


def parse_fields(body: str) -> dict:
    """从内容简介节正文里抠 引用/简介/关联 —— 只做索引，不改写正文。"""
    out = {}
    cur = None
    buf: list[str] = []
    for line in body.splitlines():
        m = re.match(r"^\*\*(引用|简介|关联|备注|出处|DOI)\*\*\s*[:：]\s*(.*)$", line)
        if m:
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur, buf = m.group(1), [m.group(2)]
        elif cur is not None and line.strip():
            buf.append(line.strip())
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


def _pdf_names(blocks: list[tuple[str, str]]) -> dict[str, str]:
    """heading → 对应的 PDF 文件名（heading 形如 `## 〔已迁出 → 00〕Foo.pdf`）。"""
    out = {}
    for head, _ in blocks:
        name = _clean_heading(head)
        if name.lower().endswith(".pdf"):
            out[os.path.basename(name)] = head
    return out


_BRACKET_PREFIX = re.compile(r"^\s*(?:[〔\[（(][^〕\]）)]*[〕\]）)]\s*)+")


def _clean_heading(head: str) -> str:
    """去掉 `〔已迁出 → 00〕` 这类前缀，剩下的才是文件名。"""
    return _BRACKET_PREFIX.sub("", str(head or "").strip()).strip()


# ================================================================ 读取/写入 内容简介

def brief_path(topic: str) -> Path:
    return pdf_root() / topic / BRIEF_NAME


def read_brief(topic: str) -> str:
    fp = brief_path(topic)
    if not fp.is_file():
        return ""
    return fp.read_text(encoding="utf-8", errors="replace")


def ingest_topic(topic: str) -> dict:
    """读 内容简介.md → 建 primary 链接（按文件名找 paper），存正文快照。"""
    text = read_brief(topic)
    out = {"topic": topic, "sections": 0, "matched": 0, "unmatched": []}
    if not text:
        return out
    head, blocks = _split_brief(text)
    names = _pdf_names(blocks)
    _ensure_topic(topic)
    with connection() as db:
        sig = hashlib.sha256(text.encode("utf-8")).hexdigest()
        db.execute("UPDATE topics SET brief_md=?, brief_hash=? WHERE name=?", (text, sig, topic))
        db.execute("DELETE FROM links WHERE topic=? AND role='primary'", (topic,))
        for idx, (heading, body) in enumerate(blocks):
            fn = os.path.basename(_clean_heading(heading)) if heading.lower().endswith(".pdf") else None
            if not fn:
                continue
            out["sections"] += 1
            paper, owner = _resolve(db, topic, fn)
            if not paper:
                out["unmatched"].append(fn)
                continue
            if owner != topic:
                # 内容简介里还留着「已迁出」条目：不占 primary，登记成指向真实主题的交叉引用
                db.execute(
                    "INSERT INTO links(paper_id, topic, role, note, ord) VALUES (?,?, 'secondary', ?, ?) "
                    "ON CONFLICT(paper_id, topic) DO UPDATE SET role=excluded.role, note=excluded.note, ord=excluded.ord",
                    (paper["id"], topic, "见 " + owner, idx),
                )
                out.setdefault("moved", []).append((fn, owner))
                continue
            fields = parse_fields(body)
            db.execute(
                "INSERT INTO links(paper_id, topic, role, section_md, ord, note) VALUES (?,?, 'primary', ?, ?, '') "
                "ON CONFLICT(paper_id, topic) DO UPDATE SET section_md=excluded.section_md, "
                "role='primary', ord=excluded.ord",
                (paper["id"], topic, body, idx),
            )
            db.execute(
                "UPDATE papers SET title=COALESCE(NULLIF(title,''), ?), doi=COALESCE(NULLIF(doi,''), ?), "
                "updated_at=? WHERE id=?",
                (_short_title(heading), _doi_of(fields.get("引用") or ""), _now(), paper["id"]),
            )
            year = _year_of(fields.get("引用") or "", _short_title(heading))
            db.execute("UPDATE papers SET year=? WHERE id=?", (year, paper["id"]))
            out["matched"] += 1
        db.commit()
        out["unlisted"] = _backfill_unlisted(db, topic)
        db.commit()
    return out


def _backfill_unlisted(db, topic: str) -> int:
    """物理文件在、内容简介没登记（如直接拷进文件夹的）→ 补一条空节 primary 链接。

    只补「该主题自己有这份文件、且还没有任何 primary 链接」的情况，避免把别处搬来的
    副本也算成 primary。
    """
    rows = db.execute(
        "SELECT f.rel, f.paper_id FROM files f WHERE f.rel LIKE ? AND f.role IN ('primary','mirror')",
        (f"{PDF_DIR}/{topic}/%",),
    ).fetchall()
    added = 0
    for r in rows:
        has = db.execute("SELECT role FROM links WHERE paper_id=? AND topic=?", (r["paper_id"], topic)).fetchone()
        if has:
            continue
        db.execute(
            "INSERT INTO links(paper_id, topic, role, section_md, ord) VALUES (?,?, 'primary', '', 9000)",
            (r["paper_id"], topic),
        )
        added += 1
    return added


def _short_title(heading: str) -> str:
    return os.path.splitext(os.path.basename(heading))[0]


_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s)\]】,;]+")


def _doi_of(text: str) -> str:
    m = _DOI_RE.search(text or "")
    return m.group(0).rstrip(".") if m else ""


_YEAR_PAREN = re.compile(r"\((19[6-9]\d|20[0-5]\d)\)")
_YEAR_HEAD = re.compile(r"\b(19[6-9]\d|20[0-3]\d)\b")


def _year_of(text: str, heading: str = "") -> str:
    """优先取引用行末尾的 `(2025)`；没有就退回文件名里的四位年份。"""
    m = _YEAR_PAREN.search(text or "")
    if m:
        return m.group(1)
    m = _YEAR_HEAD.search(heading or "")
    return m.group(1) if m else ""


def _ensure_topic(topic: str) -> None:
    with connection() as db:
        db.execute(
            "INSERT INTO topics(name, kind, ord) VALUES (?,?,?) ON CONFLICT(name) DO NOTHING",
            (topic, "special" if not re.match(r"^\d{2}_", topic) else "topic", _topic_ord(topic)),
        )
        db.commit()


def _resolve(db, topic: str, filename: str) -> tuple[sqlite3.Row | None, str]:
    """内容简介里的文件名 → (paper, 文件实际所在主题)。

    先在本主题找（按 basename 相等，容忍 `(重复副本)` 后缀），找不到再全库找
    —— 后者说明这条已迁走，应登记成交叉引用而不是 primary。
    """
    local = _find_in_topic(db, topic, filename)
    if local:
        return db.execute("SELECT * FROM papers WHERE id=?", (local["paper_id"],)).fetchone(), topic
    row = db.execute("SELECT rel, paper_id FROM files WHERE rel LIKE ?", (f"%/{filename}",)).fetchone()
    if not row:
        stem = os.path.splitext(filename)[0]
        for r in db.execute("SELECT rel, paper_id FROM files"):
            base = os.path.basename(r["rel"])
            if os.path.splitext(base)[0] == stem or base.startswith(stem + "(") or base.startswith(stem + " ("):
                row = r
                break
    if not row:
        return None, ""
    owner = row["rel"].split("/")[1] if len(row["rel"].split("/")) > 2 else ""
    return db.execute("SELECT * FROM papers WHERE id=?", (row["paper_id"],)).fetchone(), owner


def _find_in_topic(db, topic: str, filename: str) -> sqlite3.Row | None:
    rows = db.execute("SELECT rel, paper_id FROM files WHERE rel LIKE ?", (f"{PDF_DIR}/{topic}/%",)).fetchall()
    stem = os.path.splitext(filename)[0]
    for r in rows:
        if os.path.basename(r["rel"]) == filename:
            return r
    for r in rows:
        base = os.path.splitext(os.path.basename(r["rel"]))[0]
        if base == stem or base.startswith(stem + "(") or base.startswith(stem + " ("):
            return r
    return None


# ================================================================ 交叉引用

def infer_crossrefs() -> dict:
    """主题 A 的内容简介里点到了主题 B 的 PDF 文件名（带 .pdf，或 md 链接指向它）
    → 建 secondary 链接。只用整名匹配，不用词干，避免「VISAR」这类通用词误命中。
    """
    out = {"added": 0, "topics": 0}
    with connection() as db:
        db.execute("DELETE FROM links WHERE role='secondary' AND note LIKE '%（正文提及）'")
        files = db.execute("SELECT rel, paper_id FROM files WHERE role IN ('primary','mirror')").fetchall()
        by_name: dict[str, list[sqlite3.Row]] = {}
        for f in files:
            by_name.setdefault(os.path.basename(f["rel"]), []).append(f)
        briefs = {r["name"]: r["brief_md"] for r in db.execute("SELECT name, brief_md FROM topics")}
        for topic, text in briefs.items():
            if not text:
                continue
            head, blocks = _split_brief(text)
            body_all = head + "\n" + "\n".join(b for _, b in blocks)
            for fname, rows in by_name.items():
                if fname not in body_all:
                    continue
                for r in rows:
                    src_topic = r["rel"].split("/")[1] if len(r["rel"].split("/")) > 2 else ""
                    if src_topic == topic:
                        continue
                    exists = db.execute("SELECT role FROM links WHERE paper_id=? AND topic=?",
                                        (r["paper_id"], topic)).fetchone()
                    if exists:
                        continue
                    cur = db.execute(
                        "INSERT INTO links(paper_id, topic, role, note) VALUES (?,?, 'secondary', ?) "
                        "ON CONFLICT(paper_id, topic) DO NOTHING",
                        (r["paper_id"], topic, f"见 {src_topic}（正文提及）"),
                    )
                    if cur.rowcount:
                        out["added"] += 1
            out["topics"] += 1
        db.commit()
    return out


def crossrefs(topic: str) -> list[dict]:
    """某主题的交叉引用列表（去重后的文献，附来源主题与真实相对路径）。"""
    with connection() as db:
        rows = db.execute(
            "SELECT l.paper_id, l.note, p.filename, p.title, p.year, p.venue, p.doi, "
            "       (SELECT f.rel FROM files f WHERE f.paper_id=p.id AND f.role='primary' LIMIT 1) AS rel, "
            "       (SELECT f.rel FROM files f WHERE f.paper_id=p.id LIMIT 1) AS any_rel "
            "FROM links l JOIN papers p ON p.id=l.paper_id "
            "WHERE l.topic=? AND l.role='secondary' ORDER BY p.year DESC, p.filename",
            (topic,),
        ).fetchall()
    out = []
    for r in rows:
        rel = r["rel"] or r["any_rel"]
        if not rel:
            continue
        out.append({
            "id": r["paper_id"][:16],
            "file": os.path.basename(rel),
            "rel": rel,
            "title": r["title"] or os.path.splitext(os.path.basename(rel))[0],
            "year": r["year"] or "",
            "venue": r["venue"] or "",
            "doi": r["doi"] or "",
            "from_topic": (rel.split("/")[1] if len(rel.split("/")) > 2 else ""),
            "note": r["note"] or "",
        })
    return out


# ================================================================ 渲染 auto 块

def render_crossref_block(topic: str) -> str:
    items = crossrefs(topic)
    if not items:
        return ""
    lines = [CROSS_BEGIN, CROSS_TITLE, ""]
    for it in items:
        rel = "/".join(["..", it["rel"].split("/", 1)[1]]) if "/" in it["rel"] else it["rel"]
        target = rel if not any(ch in rel for ch in " ()<>[]") else "<" + rel + ">"
        suffix = f" —— {it['note']}" if it["note"] else ""
        lines.append(f"- [`{it['file']}`]({target}){suffix}")
    lines.append(CROSS_END)
    return "\n".join(lines)


def _write_brief(res: dict, fp: Path, text: str, original: str, apply: bool) -> dict:
    res["changed"] = True
    res["bytes"] = [len(original), len(text)]
    if apply:
        tmp = fp.with_name(fp.stem + ".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, fp)
    return res


def render_topic(topic: str, *, apply: bool = True) -> dict:
    """内容简介.md：人工正文逐字保留，只重写文末 auto 交叉引用块。"""
    fp = brief_path(topic)
    res = {"topic": topic, "changed": False, "items": len(crossrefs(topic)), "path": str(fp)}
    if not fp.is_file():
        res["skipped"] = "无内容简介"
        return res
    original = fp.read_text(encoding="utf-8", errors="replace")
    base = _strip_crossref(original).rstrip()
    block = render_crossref_block(topic)
    if not block:
        # 没有交叉引用：只在正文被 auto 块污染过（即 base != 原文去尾空行）时才重写
        return res if base == original.rstrip() else _write_brief(res, fp, base + "\n", original, apply)
    text = base + "\n\n" + block + "\n"
    if text == original:
        return res
    res["changed"] = True
    if apply:
        tmp = fp.with_name(fp.stem + ".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, fp)
        res["bytes"] = [len(original), len(text)]
    return res


def render_all(*, apply: bool = True) -> list[dict]:
    return [render_topic(t, apply=apply) for t in topic_dirs()]


INDEX_TITLE = "## 跨主题交叉引用（同一文件只存一份）"


def _strip_index(text: str) -> str:
    """去掉库根索引里上一轮生成的 auto 块（块外的全部人工正文原样保留）。"""
    i = text.find(INDEX_BEGIN)
    if i < 0:
        return text
    j = text.find(INDEX_END, i)
    if j < 0:
        return text[:i]
    return (text[:i] + text[j + len(INDEX_END):])


def render_root_index(*, apply: bool = True) -> dict:
    """`已下载文献总索引.md` 末尾追加自动交叉引用总表（人工正文逐字不动）。"""
    fp = root() / ROOT_INDEX_NAME
    res = {"path": str(fp), "changed": False, "topics": 0, "rows": 0}
    if not fp.is_file():
        res["skipped"] = "无库根索引"
        return res
    original = fp.read_text(encoding="utf-8", errors="replace")
    items = []
    for t in topic_dirs():
        xs = crossrefs(t)
        if not xs:
            continue
        n_primary = topic_papers(t)["count"]["primary"]
        items.append((t, n_primary, xs))
    res["topics"] = len(items)
    res["rows"] = sum(len(x) for _, _, x in items)
    if not items:
        res["skipped"] = "无交叉引用"
        return res
    lines = [INDEX_BEGIN, INDEX_TITLE, "",
             "> 本节由目录库自动生成，勿手改（`catalog_tool.py index --apply`）。"
             "正本集中在 `文献PDF\\_正本\\`，各主题目录里是硬链接镜像；"
             "主题内 `内容简介.md` 文末也有同样的清单。", ""]
    for t, n_primary, xs in items:
        lines.append(f"### {t}（正本 {n_primary} 篇，跨主题引用 {len(xs)} 篇）")
        lines.append("")
        for it in xs:
            target = it["rel"] if not any(ch in it["rel"] for ch in " ()<>[]") else "<" + it["rel"] + ">"
            suffix = f" —— {it['note']}" if it["note"] else ""
            lines.append(f"- [`{it['file']}`]({target}){suffix}")
        lines.append("")
    lines.append(INDEX_END)
    block = "\n".join(lines)
    base = _strip_index(original).rstrip()
    text = base + "\n\n" + block + "\n"
    if text == original:
        return res
    res["changed"] = True
    res["bytes"] = [len(original), len(text)]
    if apply:
        tmp = fp.with_name(fp.stem + ".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, fp)
    return res


# ================================================================ 查询（给 API / UI）

def topic_papers(topic: str) -> dict:
    with connection() as db:
        prim = db.execute(
            "SELECT f.rel, p.id, p.filename, p.title, p.year, p.venue, p.doi, p.digest_rel "
            "FROM links l JOIN papers p ON p.id=l.paper_id JOIN files f ON f.paper_id=p.id "
            "WHERE l.topic=? AND l.role='primary' AND f.role='primary' ORDER BY p.filename",
            (topic,),
        ).fetchall()
        return {
            "topic": topic,
            "primary": [dict(r) for r in prim],
            "crossref": crossrefs(topic),
            "count": {"primary": len(prim), "crossref": len(crossrefs(topic))},
        }


def paper_id_of_rel(rel: str) -> str:
    with connection() as db:
        row = db.execute("SELECT paper_id FROM files WHERE rel=?", (rel,)).fetchone()
        return row["paper_id"] if row else ""


def add_secondary(paper_id: str, topic: str, note: str = "") -> bool:
    """给某篇文献追加一条主题归属（secondary）；同一文件不复制。"""
    if not paper_id:
        return False
    _ensure_topic(topic)
    with connection() as db:
        has = db.execute("SELECT role FROM links WHERE paper_id=? AND topic=?", (paper_id, topic)).fetchone()
        if has:
            return False
        db.execute("INSERT INTO links(paper_id, topic, role, note) VALUES (?,?, 'secondary', ?)",
                   (paper_id, topic, note))
        db.commit()
    return True


def _store_rel(rel: str, paper_id: str) -> tuple[bool, str]:
    """把一个 primary 搬到 `_正本/` 并在原路径留硬链接；返回 (成功, 说明)。"""
    store = pdf_root() / STORE_DIR
    src = root() / rel
    if not src.is_file():
        return False, "missing"
    store.mkdir(parents=True, exist_ok=True)
    dst = store / Path(rel).name
    i = 1
    while dst.exists():
        i += 1
        dst = dst.with_name("%s (%d)%s" % (Path(rel).stem, i, Path(rel).suffix))
    try:
        os.replace(src, dst)              # 同卷原子改名，不复制
    except OSError as err:
        return False, str(err)
    try:
        os.link(dst, src)                 # 原位置硬链接镜像
    except OSError as err:
        return False, "link: " + str(err)
    new_rel = _rel(dst)
    st = dst.stat()
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO files(rel,paper_id,size,mtime,role) "
                   "VALUES (?,?,?,?, 'store')", (new_rel, paper_id, st.st_size, st.st_mtime))
        db.execute("UPDATE files SET size=?, mtime=? WHERE rel=?", (st.st_size, st.st_mtime, rel))
        db.commit()
    return True, new_rel


def store_one(rel: str) -> bool:
    """新归位的一篇立刻进 `_正本`（AI 梳理/单篇归档后调用，不必等下次启动）。"""
    try:
        paper_id = paper_id_of_rel(rel)
        if not paper_id:
            return False
        with connection() as db:
            if db.execute("SELECT 1 FROM files WHERE paper_id=? AND role='store'",
                          (paper_id,)).fetchone():
                return True   # 已经集中过了
        ok, _ = _store_rel(rel, paper_id)
        return ok
    except Exception:
        return False


def store_pending(apply: bool = True) -> dict:
    """步骤 3：把还没进 `_正本/` 的 primary 搬过去，原主题路径留同 inode 硬链接镜像。

    路径不变 → 前端链接、`reading.sqlite3` 的 attachments.path 都不用改。
    返回 {"planned", "moved", "failed": [(rel, err)]}；软件启动时跑一次补齐（被占用
    的文件会留在 failed 里，下次启动再试）。
    """
    plan = []
    with connection() as db:
        for r in db.execute(
                "SELECT rel, paper_id FROM files WHERE role='primary' AND paper_id NOT IN "
                "(SELECT paper_id FROM files WHERE role='store')").fetchall():
            parts = r["rel"].split("/")
            if len(parts) < 3 or parts[1] == STORE_DIR:
                continue
            plan.append((r["rel"], r["paper_id"]))
    out = {"planned": len(plan), "moved": 0, "failed": []}
    if not apply:
        return out
    for rel, paper in plan:
        ok, note = _store_rel(rel, paper)
        if ok:
            out["moved"] += 1
        else:
            out["failed"].append((rel, note))
    return out


def resync_topic(topic: str) -> None:
    """内容简介被程序追加过 → 重读建链接 + 重写交叉引用块。"""
    ingest_topic(topic)
    render_topic(topic)


def stats() -> dict:
    with connection() as db:
        papers = db.execute("SELECT COUNT(*) c FROM papers").fetchone()["c"]
        files = db.execute("SELECT COUNT(*) c FROM files WHERE role IN ('primary','copy')").fetchone()["c"]
        stored = db.execute("SELECT COUNT(*) c FROM files WHERE role='store'").fetchone()["c"]
        dup_groups = db.execute(
            "SELECT COUNT(*) c FROM (SELECT paper_id FROM files WHERE role IN ('primary','copy') "
            "GROUP BY paper_id HAVING COUNT(*)>1)").fetchone()["c"]
        topics = db.execute("SELECT COUNT(*) c FROM topics").fetchone()["c"]
        links = db.execute("SELECT COUNT(*) c FROM links WHERE role='secondary'").fetchone()["c"]
        primary = db.execute("SELECT COUNT(*) c FROM links WHERE role='primary'").fetchone()["c"]
    return {"papers": papers, "files": files, "stored": stored, "dup_groups": dup_groups,
            "topics": topics, "primary_links": primary, "secondary_links": links,
            "db": str(db_path())}


def duplicates() -> list[dict]:
    """同 sha 多份物理文件的分组清单（步骤 2 去重用；_正本 的 store 行不算）。"""
    with connection() as db:
        groups = db.execute(
            "SELECT paper_id, COUNT(*) n FROM files WHERE role IN ('primary','copy') "
            "GROUP BY paper_id HAVING n>1 ORDER BY n DESC").fetchall()
        out = []
        for g in groups:
            rows = db.execute(
                "SELECT rel, role, size FROM files WHERE paper_id=? AND role IN ('primary','copy') "
                "ORDER BY role='primary' DESC, rel",
                (g["paper_id"],)).fetchall()
            out.append({"sha": g["paper_id"][:16], "count": g["n"], "files": [dict(r) for r in rows]})
    return out
