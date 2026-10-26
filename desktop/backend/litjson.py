"""backend/litjson.py — 老版响应格式复刻（P1）。

老版 _json 用 json.dumps(obj, ensure_ascii=False)（默认分隔符 ", "/": "）。
对齐审计要求逐字节等价，故全部 JSON 端点经 lit_json 返回，不用 Starlette
默认 JSONResponse（其分隔符是紧凑式，字节不等价）。
"""
from __future__ import annotations

import json

from fastapi import Response


def lit_json(obj, code: int = 200) -> Response:
    return Response(
        content=json.dumps(obj, ensure_ascii=False),
        status_code=code,
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


def qp(params, key: str, default: str = "") -> str:
    """Starlette query_params → 老版 (query.get(k) or [default])[0] 等价取值。"""
    v = params.get(key)
    return v if v is not None else default
