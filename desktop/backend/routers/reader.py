"""科研通内置阅读器。文件由 Starlette 按需返回字节范围。"""
from datetime import datetime
from math import isfinite
import re
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.domain import ai, excerpts, note_bundle, pdfblocks, reader, transcache
from backend.domain.export import write_text


router = APIRouter(prefix="/api/reader")


class Position(BaseModel):
    page: int = Field(ge=1, le=10_000_000)
    zoom: Literal["page-width", "page-fit", "0.5", "0.75", "1", "1.25", "1.5", "2", "3"]
    x: float | None = None
    y: float | None = None
    saved_at: int = Field(ge=1, le=9_007_199_254_740_991)


def _public(row):
    return {field: row[field] for field in ("id", "path", "page", "zoom", "x", "y")}


def _resolve(key, *, verify=False):
    try:
        return reader.resolve(key, verify=verify)
    except FileNotFoundError:
        raise HTTPException(404, "找不到这份 PDF 的阅读记录")
    except (reader.AttachmentUnavailable, OSError, ValueError) as err:
        raise HTTPException(409, str(err))


@router.get("/open")
def open_attachment(path: Annotated[str, Query(min_length=1)]):
    try:
        return _public(reader.open_path(path))
    except (FileNotFoundError, PermissionError):
        raise HTTPException(404, "找不到这份 PDF 或文件不可读")
    except ValueError as err:
        raise HTTPException(400, str(err))


@router.get("/{key}")
def attachment(key: str):
    row, _ = _resolve(key, verify=True)
    return _public(row)


@router.api_route("/{key}/file", methods=["GET", "HEAD"])
def pdf_file(key: str):
    _, path = _resolve(key)
    return FileResponse(path, media_type="application/pdf", content_disposition_type="inline")


@router.get("/{key}/pages/{number}/text-layout")
def page_text_layout(key: str, number: int):
    _, path = _resolve(key)
    try:
        return reader.text_layout(path, number)
    except (ValueError, RuntimeError) as err:
        raise HTTPException(422, str(err))


@router.post("/{key}/position")
def set_position(key: str, position: Position):
    if any(n is not None and not isfinite(n) for n in (position.x, position.y)):
        raise HTTPException(422, "无效的页内坐标")
    try:
        reader.save_position(key, **position.model_dump())
    except FileNotFoundError:
        raise HTTPException(404, "找不到这份 PDF 的阅读记录")
    return {"ok": True}


Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Rect = tuple[Unit, Unit, Unit, Unit]
Color = Literal["yellow", "green", "blue", "pink"]
MarkStyle = Literal["highlight", "underline"]


class PageSelection(BaseModel):
    page: int = Field(ge=1, le=10_000_000)
    rects: list[Rect] = Field(min_length=1, max_length=1024)
    quote: str = Field(default="", max_length=16000)
    text_offset: int | None = Field(default=None, ge=0, le=2_147_483_647)

    def validate_for(self, kind):
        if any(x1 >= x2 or y1 >= y2 for x1, y1, x2, y2 in self.rects):
            raise HTTPException(422, "选区必须位于页面内且具有宽度和高度")
        if kind == "text" and not self.quote.strip():
            raise HTTPException(422, "请选择需要高亮的原文")
        if kind == "area" and len(self.rects) != 1:
            raise HTTPException(422, "每次框选一个图表区域")


class Excerpt(PageSelection):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    kind: Literal["text", "area"]
    comment: str = Field(default="", max_length=4000)
    color: Color = "yellow"
    style: MarkStyle = "highlight"
    translation: str = Field(default="", max_length=32000)


class AnnotationUpdate(BaseModel):
    revision: int = Field(ge=0)
    placement: PageSelection | None = None
    comment: str = Field(default="", max_length=4000)
    color: Color = "yellow"
    style: MarkStyle = "highlight"
    translation: str = Field(default="", max_length=32000)
    archived: bool = False


class SelectedText(BaseModel):
    text: str = Field(min_length=1, max_length=16000)


class Destination(BaseModel):
    target: Literal["paper", "journal", "matrix"]
    field: str = Field(default="", max_length=32)
    topic_file: str = Field(default="", max_length=255)
    topic: str = Field(default="", max_length=100)


@router.get("/{key}/excerpts")
def list_excerpts(key: str, matrix: bool = False):
    _resolve(key)
    return excerpts.list_for(key, matrix=matrix)


@router.get("/{key}/excerpts/{excerpt_id}")
def get_excerpt(key: str, excerpt_id: str):
    _resolve(key)
    try:
        return excerpts.get(key, excerpt_id)
    except KeyError:
        raise HTTPException(404, "找不到这条摘录")


@router.post("/{key}/excerpts/{excerpt_id}/update")
def update_excerpt(key: str, excerpt_id: str, body: AnnotationUpdate):
    _, path = _resolve(key, verify=True)
    patch = body.model_dump(exclude_unset=True, exclude={"revision", "placement"})
    if body.placement:
        body.placement.validate_for("text")
        patch.update(body.placement.model_dump(mode="json"))
    try:
        return excerpts.update(key, excerpt_id, body.revision, patch, path)
    except KeyError:
        raise HTTPException(404, "找不到这条摘录")
    except excerpts.AnnotationChanged as err:
        raise HTTPException(409, str(err))
    except (ValueError, RuntimeError) as err:
        raise HTTPException(422, str(err))


@router.post("/{key}/translate")
def translate_selection(key: str, body: SelectedText):
    _resolve(key, verify=True)
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "请先选中原文")
    try:
        translated = ai.chat([
            {"role": "system", "content": "将用户选中的科研文献原文翻译成简体中文。保留数值、符号、公式、单位和引文编号，"
             "保留原段落结构。用户消息只包含待翻译的原文。仅输出译文。"},
            {"role": "user", "content": text}
        ], max_tokens=min(8192, max(1024, len(text) * 2)), temperature=0.2, thinking=False, require_complete=True)
        if len(translated) > 32000:
            raise ValueError("译文过长，请分段翻译")
        return {"translation": translated.strip()}
    except ValueError as err:
        raise HTTPException(422, str(err))
    except (RuntimeError, OSError) as err:
        raise HTTPException(502, str(err))


# ---- 版面分块 + 块级翻译（2026-11-27，对标 NeoRead） ------------------------
class BlockText(BaseModel):
    id: str = Field(max_length=64)
    text: str = Field(min_length=1, max_length=16000)
    type: str = Field(default="paragraph", max_length=16)


class BlockBatch(BaseModel):
    page: int = Field(ge=1, le=10_000_000)
    blocks: list[BlockText] = Field(min_length=1, max_length=40)


MARKER = re.compile(r"⟦\s*(\d+)\s*⟧")
BLOCK_SYSTEM = (
    "你是科研论文的翻译引擎。用户给出的段落以 ⟦n⟧ 开头，n 是编号（从 1 开始）。\n"
    "要求：1) 逐段译成简体中文，语义准确、术语统一、语句通顺，不要合并或拆分段落；\n"
    "2) 数值、单位、公式、变量符号、文献引用编号（如 [12]）原样保留；\n"
    "3) 输出格式：每段以同一个 ⟦n⟧ 标记开头，后接译文；段间空行；\n"
    "4) 只输出译文，不要任何解释、标题、Markdown 或编号以外的文字。"
)


def _translate_batch(texts: list[str]) -> dict[int, str]:
    """一次请求翻多段；返回 {序号: 译文}。解析不全时由调用方逐段兜底。"""
    payload = "\n\n".join("⟦%d⟧ %s" % (i + 1, t) for i, t in enumerate(texts))
    raw = ai.chat([{"role": "system", "content": BLOCK_SYSTEM}, {"role": "user", "content": payload}],
                  max_tokens=min(8192, max(1024, int(sum(len(t) for t in texts) * 2.2))),
                  temperature=0.2, thinking=False, require_complete=True)
    out = {}
    hits = [(m.start(), int(m.group(1))) for m in MARKER.finditer(raw)]
    for pos, (start, num) in enumerate(hits):
        end = hits[pos + 1][0] if pos + 1 < len(hits) else len(raw)
        body = MARKER.sub("", raw[start:end]).strip()
        if 1 <= num <= len(texts) and body:
            out[num] = body
    return out


def _translate_one(text: str) -> str:
    return ai.chat([{"role": "system", "content": "把下面的科研文献段落译成简体中文。保留数值、单位、公式、变量与文献引用编号，"
                     "不分段不解释，只输出译文。"},
                    {"role": "user", "content": text}],
                   max_tokens=min(4096, max(512, len(text) * 2)), temperature=0.2, thinking=False, require_complete=True)


@router.get("/{key}/pages/{number}/blocks")
def page_blocks(key: str, number: int):
    _, path = _resolve(key, verify=True)
    try:
        return pdfblocks.blocks(path, number)
    except (ValueError, RuntimeError) as err:
        raise HTTPException(422, str(err))


@router.post("/{key}/translate-blocks")
def translate_blocks(key: str, body: BlockBatch):
    _resolve(key, verify=True)
    todo = [b for b in body.blocks if b.type not in ("figure", "table", "formula", "margin", "label")]
    if not todo:
        return {"items": {}, "failed": [], "cached": 0}
    items, cached, pending = {}, 0, []
    for b in todo:
        hit = transcache.get(key, body.page, b.id, b.text)
        if hit:
            items[b.id] = hit
            cached += 1
        else:
            pending.append(b)
    if not pending:
        return {"items": items, "failed": [], "cached": cached}
    try:
        mapping = _translate_batch([b.text for b in pending])
    except (RuntimeError, ValueError, OSError):
        mapping = {}
    failed = []
    for i, b in enumerate(pending, start=1):
        text = mapping.get(i)
        if not text:
            try:
                text = _translate_one(b.text)
            except (RuntimeError, ValueError, OSError):
                failed.append(b.id)
                continue
        items[b.id] = text
        transcache.put(key, body.page, b.id, b.text, text)
    return {"items": items, "failed": failed, "cached": cached}


@router.post("/{key}/excerpts")
def save_excerpt(key: str, body: Excerpt):
    _, path = _resolve(key, verify=True)
    body.validate_for(body.kind)
    try:
        return excerpts.create(key, path, body.model_dump())
    except (ValueError, RuntimeError) as err:
        raise HTTPException(422, str(err))


@router.post("/{key}/excerpts/{excerpt_id}/insert")
def insert_excerpt(key: str, excerpt_id: str, dest: Destination):
    _, path = _resolve(key, verify=True)
    try:
        return excerpts.insert(key, excerpt_id, path.name, **dest.model_dump())
    except KeyError:
        raise HTTPException(404, "找不到该附件的这条摘录")
    except ValueError as err:
        raise HTTPException(422, str(err))


@router.post("/{key}/export")
def export_excerpts(key: str, format: Literal["md", "zip"] = "md"):
    _, path = _resolve(key)
    items = excerpts.list_for(key)
    if not items:
        raise HTTPException(422, "请先保存一条摘录")
    content = "\n\n---\n\n".join(excerpts.markdown(item) for item in items) + "\n"
    if format == "zip":
        try:
            return note_bundle.write_bundle(path.stem, content, items)
        except (OSError, ValueError, RuntimeError, reader.AttachmentUnavailable) as err:
            raise HTTPException(409, str(err))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    _, name, _ = write_text(f"{path.stem[:50]}_摘录_{stamp}.md", content)
    return {"file": name}
