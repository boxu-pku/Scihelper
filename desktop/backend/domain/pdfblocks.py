"""pdfblocks.py — 版面分块（2026-11-27，对标 NeoRead 的“版面拆成块”）。

为什么不用 PDF.js 的文字层直接拼：文字层是按字形绝对定位的，没有段落语义，
译文栏只能靠“同行归并 + 垂直间距猜段落”，双栏论文经常串栏。这里改由 PyMuPDF
的 rawdict 取块/行级 bbox，再补四层处理：
  1) 图版层：位图 image block + 矢量绘图（get_drawings）聚簇成图区，图内文字全部
     丢掉（由图区裁图原样保留），否则坐标轴/图例小字会被当成正文翻译；
  2) 版面层：正文基准字号（按字符数加权）、按“词”做竖缝检测（避开通栏标题/摘要
     的干扰）、栏内按 y 排序、缩进/行距/重叠三规则把“一行一块”的中文期刊 PDF
     重新并回段落；
  3) 结构层：段落 / 标题 / 图注 / 公式 / 表格（表格上方的表头行并入表格区）；
  4) 阅读顺序：通栏块当分隔带，带内先左栏后右栏，各自按 y。

对外坐标：归一化 [x0, bottom, x1, top]，与摘录 rects 同一口径（y 自下而上），
前端可直接复用 onPage() 与 viewport.convertToViewportPoint。
"""
from __future__ import annotations

import os
import re
import threading

CAPTION = re.compile(
    r"^\s*(?:fig(?:ure)?|table|scheme|chart|algorithm|listing|图|表|图表|附图)\s*[.:]?\s*[0-9IVXivx]",
    re.I,
)
MATH_FONT = re.compile(r"(CMMI|CMSY|CMEX|Symbol|Mathematica|STIXMath|Math)", re.I)
FIG_ONLY_CAPTION = re.compile(r"^\s*(?:fig(?:ure)?|图|附图)\s*[.:]?\s*[0-9IVX一二三四五六七八九十]", re.I)
HEADING_HINT = re.compile(
    r"^\s*(?:abstract|introduction|conclusion|references|acknowledg|appendix|摘要|引言|绪论|"
    r"结论|参考文献|致谢|附录|(?:[A-Z]\.\s)|(?:\d+(?:\.\d+)*|[IVX]+\.?)\s+\S)",
    re.I,
)
LETTERISH = re.compile(r"[A-Za-z\u4e00-\u9fff0-9\s,.;:()\[\]%°·<>/'\"\-]")
NUMERIC = re.compile(r"[0-9]")

_cache: dict[tuple[str, float, int], dict] = {}
_lock = threading.Lock()

ROW_BANDS = 26          # 竖缝检测把页面纵向切成 26 条
COL_BINS = 100          # 横向 1% 一格


def _text_of(block) -> str:
    parts = []
    for line in block.get("lines", []):
        for span in line.get("spans", []):
            parts.append(span.get("text", ""))
        parts.append(" ")
    raw = "".join(parts)
    raw = re.sub(r"(\w)-\s+(\w)", r"\1\2", raw)
    return re.sub(r"\s+", " ", raw).strip()


def _join(a: str, b: str) -> str:
    """中英混排拼接：两侧都是拉丁字母才补空格。"""
    if not a:
        return b
    if re.search(r"[A-Za-z0-9]$", a) and re.match(r"[A-Za-z0-9]", b):
        return a + " " + b
    return a + b


def _body_size(spans) -> float:
    """按字符数加权取正文基准字号：图注/脚注字号出现频次高但字符少，不会带偏。"""
    weight: dict[float, int] = {}
    for size, text in spans:
        if text.strip():
            key = round(float(size), 1)
            weight[key] = weight.get(key, 0) + len(text.strip())
    if not weight:
        return 10.0
    return max(weight.items(), key=lambda kv: kv[1])[0]


def _is_formula(text: str, fonts: str) -> bool:
    if not text or len(text) > 600:
        return False
    if MATH_FONT.search(fonts) and ("=" in text or "∑" in text or "∫" in text):
        return True
    letters = len(LETTERISH.findall(text))
    ratio = letters / max(1, len(text))
    if ratio > 0.86:
        return False
    symbols = len(re.findall(r"[=≈≡±∓∑∏∫∮√∞≤≥∂∇×÷·]|\^|_\{", text))
    return symbols >= 2 and ratio < 0.72


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _overlaps(a, b, pad: float = 0.0) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def _areas(r) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _figure_regions(page, images, width: float, height: float):
    """位图 + 矢量绘图聚簇成图区。表格横线（极扁）、页眉页脚细线都在这里被筛掉。"""
    page_area = width * height
    rects = []
    for r in images:
        if _areas(r) >= page_area * 0.004:
            rects.append(r)
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None:
            continue
        box = (float(r.x0), float(r.y0), float(r.x1), float(r.y1))
        w, h = box[2] - box[0], box[3] - box[1]
        if w < 3.0 or h < 3.0:            # 分隔线、细边框不算图形内容
            continue
        if _areas(box) < page_area * 0.0005:
            continue
        rects.append(box)
    if not rects:
        return []

    clusters = []
    for r in sorted(rects, key=_areas, reverse=True):
        merged = False
        for i, c in enumerate(clusters):
            if _overlaps(c, r, pad=8.0):
                clusters[i] = _union(c, r)
                merged = True
                break
        if not merged:
            clusters.append(r)
    # 竖向并簇：只并“横向基本对齐”的簇，避免把整页的碎图形串成一大块。
    # pad 放到 30pt、重叠门槛 0.35：matplotlib 风格的多子图（散点/曲线/坐标轴）之间
    # 的空隙常超过 22pt，太紧会把一张图拆成几条窄带。
    changed = True
    while changed:
        changed = False
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                a, b = clusters[i], clusters[j]
                if not _overlaps(a, b, pad=30.0):
                    continue
                inter = min(a[2], b[2]) - max(a[0], b[0])
                narrow = min(a[2] - a[0], b[2] - b[0])
                if narrow <= 0 or inter / narrow < 0.35:
                    continue
                merged_box = _union(a, b)
                # 并完不能跨过栏宽太多：单栏图最宽约 0.5 页宽
                if merged_box[2] - merged_box[0] > width * 0.62:
                    continue
                clusters[i] = merged_box
                del clusters[j]
                changed = True
                break
            if changed:
                break

    out = []
    for c in clusters:
        w, h = c[2] - c[0], c[3] - c[1]
        area = _areas(c)
        if area < page_area * 0.012 or area > page_area * 0.45:
            continue
        if w < width * 0.12 and h < height * 0.08:
            continue
        out.append(c)
    return out


def _caption_figures(draw_rects, frags, figs, width: float, height: float):
    """图注上方若是“没文字的整块矢量图”，按图注的栏宽补一个图区。

    matplotlib 类曲线图只有细线条和坐标轴，聚簇拿不到完整轮廓（PRB 第 3 页 FIG.2
    就只剩一条 8% 宽的窄条）。这里改用排版事实：图注正上方到最近一段正文之间那段
    空白，整段都属于这张图。
    """
    out = list(figs)
    for f in frags:
        if f.get("kind") != "caption":
            continue
        if not FIG_ONLY_CAPTION.match(f["text"]):
            continue
        x0, y0, x1, y1 = f["bbox"]
        above_bottom = height * 0.05
        for g in frags:
            if g is f or g.get("kind") in ("caption", "figure"):
                continue
            bx0, _, bx1, by1 = g["bbox"]
            if min(x1, bx1) - max(x0, bx0) < (x1 - x0) * 0.5:
                continue
            if by1 > y0 + 1:                       # 不在图注上方（内部坐标 y 向下增）
                continue
            above_bottom = max(above_bottom, by1)
        top = y0 - 3.0
        if top - (above_bottom + 3.0) < height * 0.09:
            continue
        region = (x0, max(0.0, above_bottom + 3.0), x1, top)
        # 区域内必须有真图形，避免把纯空白当图
        lines = 0
        for r in draw_rects:
            if r[0] < region[2] and r[2] > region[0] and r[1] < region[3] and r[3] > region[1]:
                lines += 1
        if lines < 3:
            continue
        # 已有图区覆盖过半（或单块重叠够多）就不补，避免同一张图裁两遍
        covered = 0.0
        worst = 0.0
        area_region = _areas(region)
        for a in figs:
            piece = _areas((max(a[0], region[0]), max(a[1], region[1]),
                            min(a[2], region[2]), min(a[3], region[3])))
            covered += piece
            worst = max(worst, piece)
        if covered >= area_region * 0.35 or worst >= area_region * 0.3:
            continue
        # 区域里若还有成段正文，说明判断错了，放弃
        bodies = 0
        for g in frags:
            if g is f:
                continue
            gx0, gy0, gx1, gy1 = g["bbox"]
            if len(g["text"]) >= 40 and gx1 - gx0 >= width * 0.25 and gy0 >= region[1] and gy1 <= region[3]:
                bodies += 1
        if bodies >= 2:
            continue
        out = [a for a in out
               if _areas((max(a[0], region[0]), max(a[1], region[1]),
                          min(a[2], region[2]), min(a[3], region[3]))) < _areas(a) * 0.7]
        out.append(region)
    return out


def _gutter(words, width: float, height: float, fig_rects):
    """按“词”做竖缝检测：页面纵向切 26 条，横向 1% 一格，看哪一格在多数行里没有
    任何文字/图形穿过。比“块右边界分位数”稳，通栏标题和摘要不会把缝填掉。"""
    if not words:
        return None
    covered = [[False] * COL_BINS for _ in range(ROW_BANDS)]
    rows = 0
    for band in range(ROW_BANDS):
        y0 = height * (0.22 + 0.76 * band / ROW_BANDS)
        y1 = height * (0.22 + 0.76 * (band + 1) / ROW_BANDS)
        hits = 0
        for x0, wy0, x1, wy1 in words:
            if wy1 < y0 or wy0 > y1:
                continue
            hits += 1
            b0 = max(0, int(x0 / width * COL_BINS))
            b1 = min(COL_BINS - 1, int(x1 / width * COL_BINS))
            for b in range(b0, b1 + 1):
                covered[band][b] = True
        for fr in fig_rects:                 # 图区同样算占用，避免大图带出假缝
            if fr[3] < y0 or fr[1] > y1:
                continue
            b0 = max(0, int(fr[0] / width * COL_BINS))
            b1 = min(COL_BINS - 1, int(fr[2] / width * COL_BINS))
            for b in range(b0, b1 + 1):
                covered[band][b] = True
        if hits >= 3:
            rows += 1
    if rows < 8:
        return None

    free = [sum(0 if covered[b][i] else 1 for b in range(ROW_BANDS)) / ROW_BANDS for i in range(COL_BINS)]
    best = None
    i = int(COL_BINS * 0.28)
    while i < int(COL_BINS * 0.74):
        if free[i] < 0.5:
            i += 1
            continue
        j = i
        while j < COL_BINS and free[j] >= 0.5:
            j += 1
        if j - i >= 2 and (best is None or (j - i) > (best[1] - best[0])):
            if i >= int(COL_BINS * 0.26) and j <= int(COL_BINS * 0.74):
                best = (i, j)
        i = j
    if best is None:
        return None
    return (best[0] * width / COL_BINS, best[1] * width / COL_BINS)


def _expand_figures(figs, frags, width: float, single_h: float, body: float):
    """图区外扩：把落在图区纵向范围内、水平方向紧邻的单行小字（坐标轴/图例/示意图标注）并进来。"""
    out = []
    for fr in figs:
        box = fr
        minx0, maxx2 = fr[0] - width * 0.12, fr[2] + width * 0.12
        miny0, maxy3 = fr[1] - 26.0, fr[3] + 26.0
        for _ in range(5):
            grew = False
            for f in frags:
                if f["kind"] in ("caption", "margin", "table", "formula"):
                    continue
                if len(f["text"]) > 60 or f["size"] > body * 1.6:
                    continue
                b = f["bbox"]
                if b[2] - b[0] > width * 0.35:      # 一条正文行不是图注
                    continue
                h = b[3] - b[1]
                if h > max(14.0, single_h * 1.6):
                    continue
                if b[3] < box[1] - 14 or b[1] > box[3] + 14:
                    continue
                if b[0] > box[2] + width * 0.08 or b[2] < box[0] - width * 0.08:
                    continue
                nb = _union(box, b)
                if nb != box and nb[0] >= minx0 and nb[2] <= maxx2 and nb[1] >= miny0 and nb[3] <= maxy3:
                    box = nb
                    grew = True
            if not grew:
                break
        out.append(box)
    return out


def _merge(frags, size_hint: float, single_h: float):
    """把“一行一块”的碎片并回段落。四段判据：行距、首行缩进、水平重叠、句末标点+编号。

    关键点：同一页里常常是“左栏正文 + 右侧图例小字”按 y 交错，所以不能只和上一个
    碎片比，必须回头在同 y 附近的同类碎片里找真正的上一行（最多回溯 8 个）。
    """
    out = []
    for f in sorted(frags, key=lambda x: (x["bbox"][1], x["bbox"][0])):
        prev, can = None, False
        if not f["hard"]:
            for cand in reversed(out[-8:]):
                if cand["kind"] != f["kind"] or cand["hard"]:
                    continue
                overlap = min(cand["bbox"][2], f["bbox"][2]) - max(cand["bbox"][0], f["bbox"][0])
                width = min(cand["bbox"][2] - cand["bbox"][0], f["bbox"][2] - f["bbox"][0])
                if width <= 0 or overlap / width < 0.45:
                    continue
                gap = f["bbox"][1] - cand["bbox"][3]
                if gap < -2 or gap > max(3.0, (single_h or max(6.0, f["size"] or size_hint)) * 0.9):
                    continue
                prev = cand
                break
            if prev:
                indent = f["bbox"][0] - prev["bbox"][0]
                unit = max(6.0, f["size"] or size_hint)
                if indent <= unit * 1.15:
                    ends = prev["text"].rstrip()[-1:] in "。！？.!?:："
                    starts = bool(re.match(r"^(?:\d+(?:\.\d+)*|[IVX]+)[\s.、]", f["text"]))
                    can = not (ends and (starts or indent > unit * 0.55))
        if can:
            prev["text"] = _join(prev["text"], f["text"])
            prev["bbox"] = (min(prev["bbox"][0], f["bbox"][0]), prev["bbox"][1],
                            max(prev["bbox"][2], f["bbox"][2]), max(prev["bbox"][3], f["bbox"][3]))
            prev["size"] = max(prev["size"], f["size"])
        else:
            out.append(dict(f))
    return out


def _numeric_ratio(text: str) -> float:
    return len(NUMERIC.findall(text)) / max(1, len(text))


def _is_table_block(text: str, width_ratio: float, body: float, size: float) -> bool:
    if len(text) < 12:
        return False
    if len(re.findall(r"±", text)) >= 2:
        return True
    digits = _numeric_ratio(text)
    runs = len(re.findall(r"[-\u2212]?\d+\.\d+\s*±\s*\d+\.\d+", text))
    if runs >= 3:
        return True
    return len(text) >= 60 and digits > 0.28 and width_ratio >= 0.45


def blocks(path, number: int) -> dict:
    import fitz

    try:
        stamp = os.stat(path).st_mtime
    except OSError:
        stamp = 0.0
    key = (str(path), float(stamp), int(number))
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            return hit

    with fitz.open(path) as pdf:
        if number < 1 or number > len(pdf):
            raise ValueError("找不到这页 PDF")
        page = pdf[number - 1]
        crop = page.cropbox
        width, height = crop.width, crop.height
        raw = page.get_text("dict", flags=fitz.TEXT_ACCURATE_BBOXES)["blocks"]
        words = [(float(w[0]), float(w[1]), float(w[2]), float(w[3])) for w in page.get_text("words")]
        images = [tuple(float(v) for v in b.get("bbox", (0, 0, 0, 0))) for b in raw if b.get("type") == 1]
        figs = _figure_regions(page, images, width, height)
        draw_rects = []
        for d in page.get_drawings():
            r = d.get("rect")
            if r is None:
                continue
            draw_rects.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1)))

    spans, frags, figures = [], [], []
    for block in raw:
        bbox = tuple(float(v) for v in block.get("bbox", (0, 0, 0, 0)))
        if block.get("type") == 1:
            continue                       # 位图已并入图区
        text = _text_of(block)
        if not text:
            continue
        sizes = [(float(span.get("size", 0)), span.get("text", "")) for line in block.get("lines", [])
                 for span in line.get("spans", []) if span.get("text", "").strip()]
        spans.extend(sizes)
        fonts = " ".join(span.get("font", "") for line in block.get("lines", []) for span in line.get("spans", []))
        frags.append({"bbox": bbox, "text": text, "size": max((s for s, _ in sizes), default=0.0),
                      "fonts": fonts, "kind": "text", "hard": False})

    body = _body_size(spans)
    # 正文基准字号再用“像段落的块”校准一次：表格里的 8pt 数字字符多，会把基准带偏
    para_sizes = {}
    for f in frags:
        if len(f["text"]) >= 40 and f["bbox"][2] - f["bbox"][0] >= width * 0.25 and _numeric_ratio(f["text"]) < 0.2:
            para_sizes[round(f["size"], 1)] = para_sizes.get(round(f["size"], 1), 0) + len(f["text"])
    if para_sizes:
        body = max(para_sizes.items(), key=lambda kv: kv[1])[0]

    heights = sorted(round(f["bbox"][3] - f["bbox"][1], 1) for f in frags)
    single_h = heights[len(heights) // 4] if heights else 0.0   # 下四分位≈单行块高

    for f in frags:
        text = f["text"]
        y0, y1 = f["bbox"][1], f["bbox"][3]
        w_ratio = (f["bbox"][2] - f["bbox"][0]) / width
        f["kind"] = "text"
        f["hard"] = False
        if (y0 < height * 0.05 or y1 > height * 0.955) and (len(text) <= 200 or re.fullmatch(r"[0-9IVXivx\-]{1,6}", text)):
            f["kind"] = "margin"
            f["hard"] = True
        elif CAPTION.match(text) and len(text) < 900:
            f["kind"] = "caption"
        elif _is_formula(text, f["fonts"]):
            f["kind"] = "formula"
            f["hard"] = True
        elif _is_table_block(text, w_ratio, body, f["size"]):
            f["kind"] = "table"
            f["hard"] = True
        elif len(text) <= 90 and HEADING_HINT.match(text) and f["size"] >= body * 0.85 and not re.search(r"[。.!?]$", text):
            f["kind"] = "heading"
            f["hard"] = True
        elif (len(text) <= 60 and f["size"] >= body * 0.85 and text.upper() == text
              and re.search(r"[A-Z]{3,}", text) and (y1 - y0) <= max(14, single_h * 1.8)):
            f["kind"] = "heading"        # 全大写单行：III. EXPERIMENTAL RESULTS 这类节标题常比正文小一号
            f["hard"] = True
        elif len(text) <= 220 and f["size"] >= body * 1.12:
            f["kind"] = "heading"
            f["hard"] = True
        elif (f["size"] < body * 0.92 and w_ratio < 0.5
              and (len(text) <= 45 or len(re.findall(r"\[\d+(?:[,\- ]\d+)*\]", text)) >= 2)):
            f["kind"] = "label"          # 图内坐标轴/图例小字，不参与重排翻译
            f["hard"] = True

    # 图注上方的空白带补图区（matplotlib 类曲线图靠聚簇会漏）
    figs = _caption_figures(draw_rects, frags, figs, width, height)
    # 图区外扩：把紧贴图区的坐标轴/图例/示意图标注并进图区，裁图才带字
    figs = _expand_figures(figs, frags, width, single_h, body)
    keep = []
    for f in frags:
        inside = None
        for fr in figs:
            inter = _areas((max(fr[0], f["bbox"][0]), max(fr[1], f["bbox"][1]),
                            min(fr[2], f["bbox"][2]), min(fr[3], f["bbox"][3])))
            if inter >= _areas(f["bbox"]) * 0.55:
                inside = fr
                break
        if inside is not None and f["kind"] != "caption":
            # 真段落不会被图区吞掉：够长、够宽、字号正常的块留下
            if not (len(f["text"]) >= 140 and f["size"] >= body * 0.95
                    and f["bbox"][2] - f["bbox"][0] >= width * 0.25):
                continue             # 图区内的文字丢掉，图区裁图原样保留
        keep.append(f)
    frags = keep

    for fr in figs:
        figures.append({"bbox": fr, "text": "", "size": 0.0, "kind": "figure", "hard": True})

    gutter = _gutter(words, width, height, [f["bbox"] for f in figures])
    two_col = gutter is not None
    if two_col:
        gx0, gx1 = gutter
        for f in frags:
            x0, _, x1, _ = f["bbox"]
            if x0 < gx0 - 2 and x1 > gx1 + 2:
                f["col"] = 0
            elif x1 <= gx0 + 3:
                f["col"] = 1
            elif x0 >= gx1 - 3:
                f["col"] = 2
            else:
                f["col"] = 2 if (x0 + x1) / 2 > (gx0 + gx1) / 2 else 1
        for col in (1, 2):
            seg = _merge([f for f in frags if f["col"] == col], body, single_h)
            for s in seg:
                s["col"] = col
            frags = [f for f in frags if f["col"] != col] + seg
        for f in figures:
            f["col"] = 0

    merged = _merge([f for f in frags if not f.get("hard")], body, single_h) + [f for f in frags if f.get("hard")]
    merged += figures

    # 表头行并入表格：紧贴表格上方、横向覆盖 70% 以上、不以句号结尾的那一块
    for t in [f for f in merged if f.get("kind") == "table"]:
        tw = t["bbox"][2] - t["bbox"][0]
        best = None
        for c in merged:
            if c is t or c.get("kind") in ("table", "figure", "margin", "formula"):
                continue
            gap = t["bbox"][1] - c["bbox"][3]
            if gap < -1 or gap > max(4.0, body * 1.6):
                continue
            overlap = min(t["bbox"][2], c["bbox"][2]) - max(t["bbox"][0], c["bbox"][0])
            if overlap < tw * 0.7:
                continue
            if re.search(r"[。.]$", c["text"].strip()) and len(c["text"]) > 60:
                continue
            if len(c["text"]) > 320:
                continue
            if best is None or c["bbox"][3] > best["bbox"][3]:
                best = c
        if best is not None:                       # 表头并入表格区，图里连表头一起裁
            t["bbox"] = _union(best["bbox"], t["bbox"])
            best["drop"] = True

    merged = [f for f in merged if not f.get("drop")]

    # 阅读顺序：通栏块（col=0）当分隔带，带内先左栏后右栏
    if two_col:
        spans = sorted([f for f in merged if f.get("col", 0) == 0], key=lambda f: f["bbox"][1])
        cols = [f for f in merged if f.get("col", 0) != 0]
        cuts = [s["bbox"][1] for s in spans]

        def band_of(f):
            top = f["bbox"][1]
            return sum(1 for c in cuts if top > c + 2)

        ordered = []
        for b in range(len(cuts) + 1):
            seg = [f for f in cols if band_of(f) == b]
            for col in (1, 2):
                ordered.extend(sorted([f for f in seg if f["col"] == col], key=lambda f: (f["bbox"][1], f["bbox"][0])))
            if b < len(spans):
                ordered.append(spans[b])
    else:
        ordered = sorted(merged, key=lambda f: (f["bbox"][1], f["bbox"][0]))

    # 跨栏接续段：上一段没写完（无句末标点）且下一栏开头是小写，拼回同一段
    if two_col:
        joined = []
        for f in ordered:
            prev = joined[-1] if joined else None
            if (prev is not None and prev.get("kind") in ("text", "paragraph") and f.get("kind") in ("text", "paragraph")
                    and prev.get("col") != f.get("col") and not re.search(r"[。.!?:;]$", prev["text"].rstrip())
                    and re.match(r"[a-z,;)]", f["text"])):
                prev["text"] = _join(prev["text"], f["text"])
                prev["bbox"] = (min(prev["bbox"][0], f["bbox"][0]), min(prev["bbox"][1], f["bbox"][1]),
                                max(prev["bbox"][2], f["bbox"][2]), max(prev["bbox"][3], f["bbox"][3]))
                continue
            joined.append(f)
        ordered = joined

    def make(f):
        x0, y0, x1, y1 = f["bbox"]
        nx0, nx1 = max(0.0, x0 / width), min(1.0, x1 / width)
        ny0, ny1 = max(0.0, 1 - y1 / height), min(1.0, 1 - y0 / height)
        if nx1 <= nx0 or ny1 <= ny0:
            return None
        kind = f.get("kind", "figure")
        return {"type": {"text": "paragraph"}.get(kind, kind),
                "text": f["text"], "size": round(float(f.get("size") or 0), 1),
                "bbox": [round(nx0, 4), round(ny0, 4), round(nx1, 4), round(ny1, 4)]}

    items = [it for it in (make(f) for f in ordered) if it]
    for i, it in enumerate(items):
        it["id"] = "b%d_%d" % (number, i)
    result = {"page": number, "width": round(width, 2), "height": round(height, 2),
              "two_column": bool(two_col), "blocks": items}
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = result
    return result
