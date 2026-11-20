"""PDF 附件身份与阅读位置。只在用户首次打开 PDF 时建立记录。"""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import logging
from pathlib import Path
import sqlite3
import uuid

from backend import config
from backend.domain import scanner


class AttachmentUnavailable(Exception):
    """旧版本缺失或存在多个可能的文件。"""


def _database():
    return config.data_dir() / "reading.sqlite3"


def has_reading_data():
    return _database().is_file()


def text_layout(path, number):
    """用未旋转裁切页上的字形墨迹和字宽定位，字体替换不会改变这些坐标。"""
    import fitz

    with fitz.open(path) as pdf:
        if number < 1 or number > len(pdf):
            raise ValueError("找不到这页 PDF")
        page = pdf[number - 1]
        crop = page.cropbox
        lines = []
        for block in page.get_text("rawdict", flags=fitz.TEXT_ACCURATE_BBOXES)["blocks"]:
            for line in block.get("lines", []):
                glyphs = [[c["c"], *[round(n, 3) for n in c["bbox"]]]
                          for span in line["spans"] for c in span["chars"] if c["c"]]
                if glyphs:
                    lines.append(glyphs)
        return {"width": crop.width, "height": crop.height, "lines": lines}


@contextmanager
def connection():
    path = _database()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS attachments (
            id TEXT PRIMARY KEY, path TEXT NOT NULL, digest TEXT NOT NULL,
            size INTEGER NOT NULL, mtime INTEGER NOT NULL,
            page INTEGER NOT NULL DEFAULT 1, zoom TEXT NOT NULL DEFAULT 'page-width',
            x REAL, y REAL, saved_at INTEGER NOT NULL DEFAULT 0,
            UNIQUE (path, digest)
        )""")
        yield db


def _file(rel):
    root = config.library_root()
    candidate = (root / rel).resolve()
    if not candidate.is_relative_to(root) or candidate.suffix.lower() != ".pdf":
        raise ValueError("请选择文献库中的 PDF")
    return candidate


def _relative(path):
    return path.relative_to(config.library_root()).as_posix()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _matching_paths(row):
    matches = []
    for rel in scanner.iter_pdf_rels():
        try:
            path = _file(rel)
            if path.stat().st_size == row["size"] and _digest(path) == row["digest"]:
                matches.append(_relative(path))
                if len(matches) == 2:
                    break
        except (OSError, ValueError):
            continue
    return matches


def open_path(rel):
    path = _file(rel)
    stat = path.stat()
    if not path.is_file():
        raise FileNotFoundError(rel)
    rel = _relative(path)
    digest = _digest(path)
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM attachments WHERE path=? AND digest=?", (rel, digest)).fetchone()
        if row is None:
            same = db.execute("SELECT * FROM attachments WHERE digest=? LIMIT 2", (digest,)).fetchall()
            if len(same) == 1 and _matching_paths(same[0]) == [rel]:
                row = same[0]
            else:
                key = uuid.uuid4().hex
                db.execute("INSERT INTO attachments (id,path,digest,size,mtime) VALUES (?,?,?,?,?)",
                           (key, rel, digest, stat.st_size, stat.st_mtime_ns))
                return dict(db.execute("SELECT * FROM attachments WHERE id=?", (key,)).fetchone())
        db.execute("UPDATE attachments SET path=?,mtime=? WHERE id=?", (rel, stat.st_mtime_ns, row["id"]))
        return dict(row) | {"path": rel}


def resolve(key, *, verify=False):
    with connection() as db:
        row = db.execute("SELECT * FROM attachments WHERE id=?", (key,)).fetchone()
        if row is None:
            raise FileNotFoundError(key)
        path = _file(row["path"])
        if path.is_file():
            stat = path.stat()
            if stat.st_size == row["size"]:
                if not verify and stat.st_mtime_ns == row["mtime"]:
                    return dict(row), path
                if _digest(path) == row["digest"]:
                    db.execute("UPDATE attachments SET mtime=? WHERE id=?", (stat.st_mtime_ns, key))
                    return dict(row), path
        # 多份内容完全相同的附件有各自的阅读记录。仅凭指纹无法推断是哪份移动了。
        other = db.execute("SELECT 1 FROM attachments WHERE digest=? AND id<>? LIMIT 1", (row["digest"], key)).fetchone()
        matches = [] if other else _matching_paths(row)
        if len(matches) != 1:
            raise AttachmentUnavailable("原 PDF 已移动或被替换，无法唯一定位。请从文献库重新选择文件。")
        rel = matches[0]
        path = _file(rel)
        try:
            db.execute("UPDATE attachments SET path=?,mtime=? WHERE id=?",
                       (rel, path.stat().st_mtime_ns, key))
        except sqlite3.IntegrityError as err:
            raise AttachmentUnavailable("匹配文件已有独立阅读记录，请从文献库打开。") from err
        return dict(row) | {"path": rel}, path


def track_rename(old_path, new_path):
    try:
        if not _database().is_file():
            return
        old_rel = _relative(Path(old_path))
        new_path = Path(new_path)
        with connection() as db:
            if db.execute("SELECT 1 FROM attachments WHERE path=?", (old_rel,)).fetchone():
                db.execute("UPDATE OR IGNORE attachments SET path=?,mtime=? WHERE path=? AND digest=?",
                           (_relative(new_path), new_path.stat().st_mtime_ns, old_rel, _digest(new_path)))
    except (OSError, ValueError, sqlite3.Error):
        # 文件改名已经成功。下次按附件 ID 打开时仍可按内容找回。
        logging.getLogger(__name__).warning("阅读记录暂未跟随文件改名", exc_info=True)


def save_position(key, page, zoom, x, y, saved_at):
    with connection() as db:
        if not db.execute("SELECT 1 FROM attachments WHERE id=?", (key,)).fetchone():
            raise FileNotFoundError(key)
        # 多窗口或离开页面时的 keepalive 请求可能乱序到达。
        db.execute("""UPDATE attachments SET page=?,zoom=?,x=?,y=?,saved_at=?
                      WHERE id=? AND saved_at<=?""", (page, zoom, x, y, saved_at, key, saved_at))
