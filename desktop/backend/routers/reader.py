"""科研通内置阅读器。文件由 Starlette 按需返回字节范围。"""
from math import isfinite
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.domain import reader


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


@router.post("/{key}/position")
def set_position(key: str, position: Position):
    if any(n is not None and not isfinite(n) for n in (position.x, position.y)):
        raise HTTPException(422, "无效的页内坐标")
    try:
        reader.save_position(key, **position.model_dump())
    except FileNotFoundError:
        raise HTTPException(404, "找不到这份 PDF 的阅读记录")
    return {"ok": True}
