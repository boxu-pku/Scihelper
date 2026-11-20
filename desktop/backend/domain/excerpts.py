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
        db.execute("""CREATE TABLE IF NOT EXISTS excerpt_annotations (
            excerpt_id TEXT PRIMARY KEY REFERENCES excerpts(id),
            color TEXT NOT NULL, style TEXT NOT NULL, translation TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS excerpt_note_versions (
            excerpt_id TEXT NOT NULL REFERENCES excerpts(id), revision INTEGER NOT NULL, block TEXT NOT NULL,
            PRIMARY KEY(excerpt_id, revision)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS excerpt_text_anchors (
            excerpt_id TEXT PRIMARY KEY REFERENCES excerpts(id), page_offset INTEGER NOT NULL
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
    item["archived"] = bool(item["archived"])
    fields = item.pop("field_names") or ""
    item["fields"] = fields.split(",") if fields else []
    item["href"] = f"#/reader/{item['attachment_id']}?excerpt={item['id']}"
    return item


_FROM = " FROM excerpts e LEFT JOIN excerpt_annotations n ON n.excerpt_id=e.id"
_SELECT = """SELECT e.*, coalesce(n.color,'yellow') AS color, coalesce(n.style,'highlight') AS style,
             coalesce(n.translation,'') AS translation, coalesce(n.archived,0) AS archived,
             coalesce(n.revision,0) AS revision,
             (SELECT group_concat(field) FROM matrix_sources WHERE excerpt_id=e.id) AS field_names,
             (SELECT page_offset FROM excerpt_text_anchors WHERE excerpt_id=e.id) AS text_offset""" + _FROM


def list_for(key, *, matrix=False):
    condition = "EXISTS (SELECT 1 FROM matrix_sources WHERE excerpt_id=e.id)" if matrix else "coalesce(n.archived,0)=0"
    with _connection() as db:
        rows = db.execute(_SELECT + f" WHERE e.attachment_id=? AND {condition} ORDER BY e.page, e.rowid", (key,))
        return [_public(row) for row in rows]


def search(query):
    terms = list(dict.fromkeys(query.casefold().split()))
    if not terms or not reader.has_reading_data():
        return []
    pattern = re.compile("|".join(map(re.escape, terms)), re.IGNORECASE)
    # 一行对应一处原始选区，不受插入笔记或矩阵的次数影响。
    def matches(quote, comment, translation):
        content = "\n".join((quote, comment, translation or "")).casefold()
        return all(term in content for term in terms)

    with _connection() as db:
        db.create_function("matches_excerpt", 3, matches, deterministic=True)
        rows = db.execute("""SELECT e.id, e.attachment_id, e.page, e.kind, e.quote, e.comment,
                                    e.citation, a.path, coalesce(n.translation,'') AS translation""" + _FROM + """
                             JOIN attachments a ON a.id=e.attachment_id
                             WHERE coalesce(n.archived,0)=0 AND matches_excerpt(e.quote, e.comment, n.translation)
                             ORDER BY a.path, e.page, e.rowid""")
        hits = []
        for row in rows:
            hit = dict(row)
            for field in ("quote", "comment", "translation"):
                value = hit[field]
                if len(value) > 220:
                    match = pattern.search(value)
                    start = max(0, min((match.start() if match else 0) - 50, len(value) - 220))
                    hit[field] = ("…" if start else "") + value[start:start + 220] + ("…" if start + 220 < len(value) else "")
            hit["href"] = f"#/reader/{hit['attachment_id']}?excerpt={hit['id']}"
            hits.append(hit)
        return hits


def _item(db, key, excerpt_id):
    row = db.execute(_SELECT + " WHERE e.attachment_id=? AND e.id=?", (key, excerpt_id)).fetchone()
    if row is None:
        raise KeyError("这条摘录不存在")
    return _public(row)


def get(key, excerpt_id):
    with _connection() as db:
        return _item(db, key, excerpt_id)


def _check_page(path, page):
    import fitz

    with fitz.open(path) as pdf:
        if page > len(pdf):
            raise ValueError("页码超过这份 PDF 的页数")


def create(key, path, item):
    _check_page(path, item["page"])
    rects = json.dumps(item["rects"], separators=(",", ":"))
    values = (key, item["page"], item["kind"], rects, item["quote"], item["comment"])
    citation = _citation(path.name)
    with _connection() as db:
        added = db.execute("""INSERT INTO excerpts (id,attachment_id,page,kind,rects,quote,comment,citation)
                      VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                   (item["id"], *values, citation))
        if added.rowcount:
            db.execute("INSERT INTO excerpt_annotations (excerpt_id,color,style,translation) VALUES (?,?,?,?)",
                       (item["id"], item["color"], item["style"], item["translation"]))
            if item["kind"] == "text" and item.get("text_offset") is not None:
                db.execute("INSERT INTO excerpt_text_anchors (excerpt_id,page_offset) VALUES (?,?)", (item["id"], item["text_offset"]))
        row = db.execute("SELECT attachment_id,page,kind,rects,quote,comment FROM excerpts WHERE id=?",
                         (item["id"],)).fetchone()
        if tuple(row) != values:
            raise ValueError("摘录编号已用于另一条选区，请重新选择")
        saved = _item(db, key, item["id"])
        if item.get("text_offset") is not None and saved["text_offset"] != item["text_offset"]:
            raise ValueError("摘录编号已用于另一处文字，请重新选择")
        if any(saved[k] != item[k] for k in ("color", "style", "translation")) or saved["archived"]:
            raise ValueError("这条摘录已经更新，请重新打开")
        return saved


class AnnotationChanged(ValueError):
    pass


def update(key, excerpt_id, revision, patch, path):
    if "page" in patch:
        _check_page(path, patch["page"])
    with _connection() as db:
        db.execute("BEGIN IMMEDIATE")
        item = _item(db, key, excerpt_id)
        if "quote" in patch:
            if item["kind"] != "text":
                raise ValueError("只有文字批注可以重新选取原文")
            if patch["quote"] != item["quote"]:
                patch.setdefault("translation", "")
        if all(item[k] == value for k, value in patch.items()):
            return item
        if item["revision"] != revision:
            raise AnnotationChanged("这条摘录已在另一处修改。请重新打开后再编辑。")
        if item["archived"] and patch.keys() != {"archived"}:
            raise AnnotationChanged("请先恢复这条摘录，再编辑内容")
        if any(k in patch and patch[k] != item[k] for k in ("comment", "translation", "quote", "page")):
            db.execute("INSERT INTO excerpt_note_versions VALUES (?,?,?)", (excerpt_id, revision, markdown(item)))
        item.update(patch)
        db.execute("UPDATE excerpts SET comment=? WHERE id=?", (item["comment"], excerpt_id))
        if "page" in patch:
            db.execute("UPDATE excerpts SET page=?,rects=?,quote=? WHERE id=?",
                       (item["page"], json.dumps(item["rects"], separators=(",", ":")), item["quote"], excerpt_id))
            if item["text_offset"] is None:
                db.execute("DELETE FROM excerpt_text_anchors WHERE excerpt_id=?", (excerpt_id,))
            else:
                db.execute("""INSERT INTO excerpt_text_anchors (excerpt_id,page_offset) VALUES (?,?)
                              ON CONFLICT(excerpt_id) DO UPDATE SET page_offset=excluded.page_offset""", (excerpt_id, item["text_offset"]))
        db.execute("""INSERT INTO excerpt_annotations (excerpt_id,color,style,translation,archived,revision)
                      VALUES (?,?,?,?,?,?) ON CONFLICT(excerpt_id) DO UPDATE SET color=excluded.color,
                      style=excluded.style, translation=excluded.translation, archived=excluded.archived, revision=excluded.revision""",
                   (excerpt_id, item["color"], item["style"], item["translation"], item["archived"], revision + 1))
        return _item(db, key, excerpt_id)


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
    if item.get("translation"):
        lines += ["", "选段译文", "", *[_plain(line) for line in item["translation"].splitlines()]]
    if item["comment"]:
        lines += ["", "我的批注　" + _plain(" ".join(item["comment"].splitlines()))]
    lines += ["", f"{citation_text(item)} · [回到原文 · PDF 第 {item['page']} 页]({item['href']})"]
    return "\n".join(lines)


def insert(key, excerpt_id, filename, target, field="", topic_file="", topic=""):
    with _connection() as db:
        item = _item(db, key, excerpt_id)
        earlier = [row[0] for row in db.execute("SELECT block FROM excerpt_note_versions WHERE excerpt_id=? ORDER BY revision DESC", (excerpt_id,))]
    if item["archived"]:
        raise ValueError("请先恢复这条摘录")
    if target == "matrix":
        if field not in data.MATRIX_FIELDS:
            raise ValueError("请选择阅读矩阵字段")
        with _connection() as db:
            db.execute("INSERT OR IGNORE INTO matrix_sources (excerpt_id, field) VALUES (?,?)",
                       (excerpt_id, field))
    elif target == "paper":
        data.append_note(filename, markdown(item), item["href"], earlier)
    else:
        if not topic_file and not topic.strip():
            raise ValueError("请选择或新建一篇探索笔记")
        topic = " ".join(topic.strip().splitlines())
        journal.append_entry(topic, f"文献摘录 · PDF 第 {item['page']} 页",
                             markdown(item), source="reader", fn=topic_file, unique_link=item["href"], earlier=earlier)
        item["topic_file"] = topic_file or journal.topic_file(topic)
    return get(key, excerpt_id) if target == "matrix" else item
