"""把笔记引用的 PDF 选区和本机图片装入可离线打开的 Markdown 压缩包。"""
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import unquote
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from backend.domain import excerpts, journal, reader
from backend.domain.export import export_path


# 匹配编辑器生成的行内链接。代码示例原样保留，包括反引号围起的行内示例。
_CODE = (r"(?P<code>^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n[\s\S]*?"
         r"(?:^ {0,3}(?P=fence)[ \t]*(?=\n|$)|\Z)|(?P<ticks>`+)[^\n]*?(?P=ticks))")
_SOURCE_LINK = (r"(?<![!\\])\[(?P<label>[^\]\n]*)\]\("
                r"#/reader/(?P<key>[0-9a-f]{32})\?excerpt=(?P<eid>[0-9a-f]{32})\)")
_IMAGE = (r"(?<!\\)(?P<img>!\[(?:\\.|[^\\\]\n])*\]\()[ \t]*"
          r"(?P<src><[^>\n]+>|(?:\\.|[^()\\\n]|\([^()\n]*\))+?)"
          r"(?P<title>[ \t]+[\"'][^\"'\n]*[\"'])?[ \t]*\)")
_TOKENS = re.compile("|".join((_CODE, _SOURCE_LINK, _IMAGE)), re.MULTILINE)


def _crop_png(page, box):
    import fitz

    # PDF.js 存的是原始 CropBox 中向右、向上的比例。MuPDF 渲染使用旋转后的页内坐标。
    frame = page.rect * page.derotation_matrix
    left, bottom, right, top = box
    rect = fitz.Rect(frame.x0 + left * frame.width, frame.y0 + (1 - top) * frame.height,
                     frame.x0 + right * frame.width, frame.y0 + (1 - bottom) * frame.height)
    clip = (rect * page.rotation_matrix) & page.rect
    if clip.is_empty:
        raise ValueError("原页中找不到保存的图表选区")
    scale = min(2.5, 1800 / max(clip.width, clip.height))
    return page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False).tobytes("png")


def write_bundle(title, markdown, items=()):
    import fitz

    images = {}
    figures = defaultdict(dict)
    sources = {(item["attachment_id"], item["id"]): item for item in items}
    remote_images = set()

    def portable(match):
        if match["code"]:
            return match[0]
        if match["img"]:
            src = match["src"].strip("<>")
            if src.startswith(("https://", "http://", "//")):
                remote_images.add(src)
                return match[0]
            if src.startswith("data:"):
                return match[0]
            raw = unquote(src.removeprefix("/jimg/?path="))
            path, _ = journal.image_info(re.sub(r"\\([() ])", r"\1", raw))
            if path is None:
                raise ValueError(f"找不到笔记中的本机图片「{Path(raw).name}」")
            if path not in images:
                images[path] = f"assets/image-{len(images) + 1}{Path(path).suffix.lower()}"
            return match["img"] + images[path] + (match["title"] or "") + ")"
        key, eid = match["key"], match["eid"]
        if (key, eid) not in sources:
            try:
                sources[key, eid] = excerpts.get(key, eid)
            except KeyError:
                raise ValueError(f"找不到笔记中的摘录「{match['label']}」") from None
        item = sources[key, eid]
        page = f"PDF 第 {item['page']} 页"
        label = match["label"]
        citation = excerpts.citation_text(item)
        prefix = markdown[markdown.rfind("\n", 0, match.start()) + 1:match.start()].rstrip(" ·")
        source = page if prefix.endswith(citation) else f"{citation} · {page}"
        if label not in (page, f"回到原文 · {page}"):
            source = f"{label}（{source}）"
        if item["kind"] == "text":
            return source
        figures[key][eid] = item
        return f"{source}\n\n![第 {item['page']} 页图表选区](assets/{eid}.png)"

    content = _TOKENS.sub(portable, markdown)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output, name = export_path(f"{title[:64]}_带图笔记_{stamp}_{uuid4().hex[:8]}.zip")
    with NamedTemporaryFile(dir=Path(output).parent, suffix=".tmp", delete=False) as temp:
        staging = Path(temp.name)
    try:
        with ZipFile(staging, "w", compression=ZIP_DEFLATED) as archive:
            for key, areas in figures.items():
                _, path = reader.resolve(key, verify=True)
                with fitz.open(path) as pdf:
                    for eid, item in areas.items():
                        png = _crop_png(pdf[item["page"] - 1], item["rects"][0])
                        archive.writestr(f"assets/{eid}.png", png)
            for path, internal in images.items():
                archive.write(path, internal)
            archive.writestr("笔记.md", content)
        staging.replace(output)
    finally:
        staging.unlink(missing_ok=True)
    return {"file": name, "images": len(images) + sum(map(len, figures.values())), "remote_images": len(remote_images)}
