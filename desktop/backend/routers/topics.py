"""backend/routers/topics.py — 主题（文献PDF/ 文件夹）管理（2026-10-26 用户需求）。

安全性：主题 id 一律 basename 化并校验存在且位于 PDF_DIR 内（防穿越）；
核心数据（refs/userdata）均按 PDF 文件名为主键，文件夹改名/移动不影响数据，
pdftext 缓存按路径哈希自动失效重建；删除 = 移入 _主题回收站（可手工找回）。
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Request

from backend import config
from backend.litjson import lit_json

router = APIRouter()

BAD = re.compile(r'[\\/:*?"<>|]')


def _pdf_dir() -> Path:
    d = config.library_root() / "文献PDF"
    d.mkdir(exist_ok=True)
    return d


def _topic_dir(tid: str) -> Path:
    name = os.path.basename(str(tid or "").strip())
    d = (_pdf_dir() / name).resolve()
    if not name or d.parent != _pdf_dir().resolve():
        raise ValueError("非法主题名: " + str(tid))
    return d


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


@router.post("/api/topics")
async def api_topics(request: Request):
    try:
        b = await _body(request)
        act = b.get("action")
        if act == "create":
            name = BAD.sub("_", str(b.get("name") or "").strip())[:60]
            if not name:
                raise ValueError("主题名为空")
            d = _topic_dir(name)
            if d.exists():
                raise ValueError("主题已存在: " + name)
            d.mkdir()
            return lit_json({"ok": True, "id": name})
        if act == "rename":
            old = _topic_dir(b.get("id"))
            if not old.is_dir():
                raise ValueError("主题不存在")
            name = BAD.sub("_", str(b.get("name") or "").strip())[:60]
            new = _topic_dir(name)
            if not name or new.exists():
                raise ValueError("新主题名无效或已存在")
            os.rename(old, new)
            # pdftext 缓存键含 rel 路径：清掉旧主题缓存（下次检索自动重建）
            cache = config.desktop_data_dir() / "pdftext"
            if cache.is_dir():
                for f in cache.glob("*.json"):
                    try:
                        f.unlink()
                    except OSError:
                        pass
            return lit_json({"ok": True, "id": name})
        if act == "delete":
            old = _topic_dir(b.get("id"))
            if not old.is_dir():
                raise ValueError("主题不存在")
            trash = _pdf_dir() / "_主题回收站"
            trash.mkdir(exist_ok=True)
            dst = trash / (time.strftime("%Y%m%d_%H%M%S") + "_" + old.name)
            shutil.move(str(old), str(dst))
            return lit_json({"ok": True, "moved_to": str(dst.relative_to(config.library_root()))})
        if act == "import":
            topic = _topic_dir(b.get("id"))
            if not topic.is_dir():
                raise ValueError("主题不存在")
            files = b.get("files") or []
            saved = []
            for f in files[:50]:
                fn = os.path.basename(str(f.get("name") or ""))
                if not fn.lower().endswith(".pdf") or BAD.search(fn):
                    continue
                data = str(f.get("dataURL") or "").split(",", 1)[-1]
                try:
                    raw = base64.b64decode(data, validate=False)
                except Exception:
                    continue
                if not raw.startswith(b"%PDF"):
                    raise ValueError("非 PDF 文件: " + fn)
                if len(raw) > 80 * 1024 * 1024:
                    raise ValueError("文件过大(>80MB): " + fn)
                dst = topic / fn
                i = 1
                while dst.exists():
                    dst = topic / (dst.stem + f"_{i}" + dst.suffix)
                    i += 1
                dst.write_bytes(raw)
                saved.append(dst.name)
            return lit_json({"ok": True, "saved": saved, "topic": topic.name})
        if act == "reorder":
            # order = 前端给定的新顺序（**全部**带编号主题的 id 列表）；按新顺序从 01
            # 连续重编号。防御：order 必须覆盖全部带 NN_ 前缀主题，避免部分列表导致
            # 全局编号错乱（真实事故教训：测试传 2 项把 01/02 让给了测试目录）。
            order = [os.path.basename(str(x)) for x in (b.get("order") or [])]
            all_numbered = [d.name for d in _pdf_dir().iterdir()
                            if d.is_dir() and re.match(r"^\d{2}_", d.name)]
            missing = [n for n in all_numbered if n not in order]
            if missing:
                raise ValueError("order 须包含全部编号主题（缺 %d 个，如 %s）"
                                 % (len(missing), missing[0]))
            numbered = []
            for tid in order:
                d = _topic_dir(tid)
                if not d.is_dir():
                    continue
                m = re.match(r"^(\d{2})_(.+)$", d.name)
                if m:
                    numbered.append((d, m.group(2)))
            n_changed = 0
            for n, (d, rest) in enumerate(numbered):
                new_name = "%02d_%s" % (n, rest)   # 库内编号自 00 起：原顺序即幂等零改名
                if d.name == new_name:
                    continue
                target = d.with_name(new_name)
                i = n
                while target.exists():
                    i += 1
                    target = d.with_name("%02d_%s" % (i, rest))
                os.rename(d, target)
                n_changed += 1
            return lit_json({"ok": True, "renumbered": n_changed})
        raise ValueError("未知操作: " + str(act))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)
