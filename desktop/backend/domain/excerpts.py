"""单页摘录以 PDF 版本和原始页面坐标定位，笔记只需保存普通 Markdown 链接。"""
from contextlib import contextmanager
import html
import json
from pathlib import Path
import re

from backend.domain import data, journal, reader, refs


@contextmanager
def _connection():
    with reader.connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS excerpts (
            id TEXT PRIMARY KEY, attachment_id TEXT NOT NULL REFERENCES attachments(id),
            page INTEGER NOT NULL, kind TEXT NOT NULL, rects TEXT NOT NULL,
            quote TEXT NOT NULL, comment TEXT NOT NULL, citation TEXT NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS excerpt_pages ON excerpts(attachment_id, page)")
        db.execute("""CREATE TABLE IF NOT EXISTS matrix_sources (
            excerpt_id TEXT NOT NULL REFERENCES excerpts(id), field TEXT NOT NULL,
            PRIMARY KEY (excerpt_id, field)
        )""")
        yield db


def _citation(filename):
    metadata = refs.load()["files"].get(filename) or {}
    authors = metadata.get("authors") or []
    first = (authors[0].get("family") or authors[0].get("literal") or "") if authors else ""
    author = first + (" 等" if first and len(authors) > 1 else "")
    return " · ".join(str(s) for s in (author, metadata.get("year"), metadata.get("title") or Path(filename).stem) if s)


def _public(row):
    item = dict(row)
    item["rects"] = json.loads(item["rects"])
    fields = item.pop("field_names") or ""
    item["fields"] = fields.split(",") if fields else []
    item["href"] = f"#/reader/{item['attachment_id']}?excerpt={item['id']}"
    return item


_SELECT = """SELECT e.*, (SELECT group_concat(field) FROM matrix_sources
                            WHERE excerpt_id=e.id) AS field_names FROM excerpts e"""


def list_for(key):
    with _connection() as db:
        rows = db.execute(_SELECT + " WHERE attachment_id=? ORDER BY page, rowid", (key,))
        return [_public(row) for row in rows]


def search(query):
    terms = list(dict.fromkeys(query.casefold().split()))
    if not terms or not reader.has_reading_data():
        return []
    pattern = re.compile("|".join(map(re.escape, terms)), re.IGNORECASE)
    # 一行对应一处原始选区，不受插入笔记或矩阵的次数影响。
    def matches(quote, comment):
        content = (quote + "\n" + comment).casefold()
        return all(term in content for term in terms)

    with _connection() as db:
        db.create_function("matches_excerpt", 2, matches, deterministic=True)
        rows = db.execute("""SELECT e.id, e.attachment_id, e.page, e.kind, e.quote, e.comment,
                                    e.citation, a.path FROM excerpts e JOIN attachments a ON a.id=e.attachment_id
                             WHERE matches_excerpt(e.quote, e.comment)
                             ORDER BY a.path, e.page, e.rowid""")
        hits = []
        for row in rows:
            hit = dict(row)
            for field in ("quote", "comment"):
                value = hit[field]
                if len(value) > 220:
                    match = pattern.search(value)
                    start = max(0, min((match.start() if match else 0) - 50, len(value) - 220))
                    hit[field] = ("…" if start else "") + value[start:start + 220] + ("…" if start + 220 < len(value) else "")
            hit["href"] = f"#/reader/{hit['attachment_id']}?excerpt={hit['id']}"
            hits.append(hit)
        return hits


def get(key, excerpt_id):
    with _connection() as db:
        row = db.execute(_SELECT + " WHERE attachment_id=? AND id=?", (key, excerpt_id)).fetchone()
        if row is None:
            raise KeyError("这条摘录不存在")
        return _public(row)


def create(key, path, item):
    import fitz

    with fitz.open(path) as pdf:
        if item["page"] > len(pdf):
            raise ValueError("页码超过这份 PDF 的页数")
    rects = json.dumps(item["rects"], separators=(",", ":"))
    values = (key, item["page"], item["kind"], rects, item["quote"], item["comment"])
    citation = _citation(path.name)
    with _connection() as db:
        db.execute("""INSERT INTO excerpts (id,attachment_id,page,kind,rects,quote,comment,citation)
                      VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                   (item["id"], *values, citation))
        row = db.execute("SELECT attachment_id,page,kind,rects,quote,comment FROM excerpts WHERE id=?",
                         (item["id"],)).fetchone()
        if tuple(row) != values:
            raise ValueError("摘录编号已用于另一条选区，请重新选择")
    return get(key, item["id"])


def _plain(text):
    # 用户选中的符号、链接和 HTML 在笔记里保留为普通文字。
    text = html.escape(text, quote=False)
    return re.sub(r"([\\`*_\[\]~#|])", r"\\\1", text)


def citation_text(item):
    return _plain(" ".join(item["citation"].splitlines()))


def markdown(item):
    if item["kind"] == "text":
        lines = [f"> {_plain(line)}" for line in item["quote"].splitlines()]
    else:
        lines = ["图表选区　" + _plain(" ".join(item["quote"].splitlines()) or "矩形标记")]
    if item["comment"]:
        lines += ["", "我的批注　" + _plain(" ".join(item["comment"].splitlines()))]
    lines += ["", f"{citation_text(item)} · [回到原文 · PDF 第 {item['page']} 页]({item['href']})"]
    return "\n".join(lines)


def insert(key, excerpt_id, filename, target, field="", topic_file="", topic=""):
    item = get(key, excerpt_id)
    if target == "matrix":
        if field not in data.MATRIX_FIELDS:
            raise ValueError("请选择阅读矩阵字段")
        with _connection() as db:
            db.execute("INSERT OR IGNORE INTO matrix_sources (excerpt_id, field) VALUES (?,?)",
                       (excerpt_id, field))
    elif target == "paper":
        data.append_note(filename, markdown(item), item["href"])
    else:
        if not topic_file and not topic.strip():
            raise ValueError("请选择或新建一篇探索笔记")
        topic = " ".join(topic.strip().splitlines())
        journal.append_entry(topic, f"文献摘录 · PDF 第 {item['page']} 页",
                             markdown(item), source="reader", fn=topic_file, unique_link=item["href"])
        item["topic_file"] = topic_file or journal.topic_file(topic)
    return get(key, excerpt_id) if target == "matrix" else item
