"""在临时库验收摘录。--quartz-dir 可指向含 Li 2018 和 Sun 2021 两份石英论文的目录。"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit

import fitz
from playwright.sync_api import expect, sync_playwright

from smoke_journal_scroll import check_journal
from smoke_pdf_reader import DESKTOP, request, running


def setup(root, quartz_dir):
    library = root / "验收库"
    folder = library / "文献PDF/01_石英"
    folder.mkdir(parents=True)
    (library / "我的笔记").mkdir()
    (library / "探索笔记").mkdir()
    (library / "探索笔记/石英声速.md").write_text("# 石英声速\n\n既有笔记\n", encoding="utf-8")
    (root / "config.toml").write_text("[paths]\nlibrary_root = " + json.dumps(str(library)), encoding="utf-8")
    metadata = {}
    samples = []
    for first, year, number, phrase in (("Li", "2018", 3, "Measured bulk sound velocity"),
                                        ("Sun", "2021", 5, "Raw VISAR data for shot")):
        if quartz_dir:
            original = next(quartz_dir.glob(first + " " + year + "*石英*.pdf"))
            pdf = folder / original.name
            shutil.copyfile(original, pdf)
            with fitz.open(original) as doc:
                title = doc.metadata.get("title") or original.stem
        else:
            pdf = folder / f"{first} {year} - Quartz.pdf"
            title = pdf.stem
            with fitz.open() as doc:
                for i in range(number):
                    pg = doc.new_page()
                    pg.insert_text((40, 150), phrase if i == number - 1 else "Quartz")
                doc.save(pdf)
        metadata[pdf.name] = {"title": title, "authors": [{"family": first}], "year": year}
        samples.append((pdf, number, phrase, "text"))
    pdf = folder / "页面旋转与扫描.pdf"
    with fitz.open() as doc:
        for i in range(1, 11):
            pg = doc.new_page(width=595, height=842)
            text = f"Source line {i} quartz"
            if i % 2:
                pg.insert_text((130, 180), text)
            else:
                pg.draw_rect(fitz.Rect(105, 110, 355, 280), color=(0, 0, 0), fill=(0.7, 0.7, 0.7))
            pg.set_cropbox(fitz.Rect(20, 30, 560, 770))
            pg.set_rotation(90 * (i % 4))
            samples.append((pdf, i, text if i % 2 else f"图 {i}", "text" if i % 2 else "area"))
        doc.save(pdf)
    data = library / "文献库浏览器/data"
    data.mkdir(parents=True)
    (data / "refs.json").write_text(json.dumps({"files": metadata}), encoding="utf-8")
    return library, samples


def coordinates(marker):
    for _ in range(12):
        rect = marker.evaluate_all("""nodes => {
            const el = nodes[0]
            const canvas = el?.closest(".canvasWrapper")
            if (!el?.isConnected || !canvas) return null
            const p = canvas.getBoundingClientRect(), r = el.getBoundingClientRect()
            if (!p.width || !p.height || !r.width || !r.height) return null
            return [(r.left-p.left)/p.width, (r.top-p.top)/p.height, r.width/p.width, r.height/p.height]
        }""")
        if rect:
            return rect
        expect(marker).to_be_attached()
    raise AssertionError("标记在页面重绘后消失")


def same_rect(actual, expected):
    assert all(abs(a-b) < 0.009 for a, b in zip(actual, expected)), (actual, expected)


def printed_rectangles(printed, phrase):
    boxes = []
    for block in printed.get_text("rawdict",flags=fitz.TEXT_ACCURATE_BBOXES)["blocks"]:
        for line in block.get("lines", []):
            chars = [c for span in line["spans"] for c in span["chars"]]
            text = "".join(c["c"] for c in chars)
            start = text.find(phrase)
            if start >= 0:
                area = fitz.Rect()
                for c in chars[start:start+len(phrase)]:
                    area |= fitz.Rect(c["bbox"])
                boxes.append(area)
    return boxes


def capture(page, base, pdf, rel, number, phrase, kind, index):
    page.goto(base + "/#/reader?" + urlencode({"path": rel, "page": number}))
    expect(page.get_by_label("PDF 页码")).to_have_value(str(number))
    sheet = page.locator(f'.pdfViewer .page[data-page-number="{number}"]')
    expect(sheet.locator("canvas").first).to_be_visible()
    if kind == "text":
        span = sheet.locator(".textLayer span").filter(has_text=phrase).last
        span.scroll_into_view_if_needed()
        anchor = span.evaluate("""(el, text) => {
            const range = document.createRange()
            const start = el.firstChild.textContent.indexOf(text)
            range.setStart(el.firstChild,start)
            range.setEnd(el.firstChild,start+text.length)
            const s = getSelection(); s.removeAllRanges(); s.addRange(range)
            const r = range.getBoundingClientRect(), p = el.closest(".page").querySelector(".canvasWrapper").getBoundingClientRect()
            return [(r.left+r.width/2-p.left)/p.width, (r.top+r.height/2-p.top)/p.height]
        }""", phrase)
        # 用原始文献的字形作独立对照，浏览器替代字体的行宽可能相差数十点。
        with fitz.open(pdf) as doc:
            printed = doc[number-1]
            boxes = printed_rectangles(printed, phrase)
            w, h = printed.rect.width, printed.rect.height
            assert boxes, phrase
            r = min((b * printed.rotation_matrix for b in boxes),
                    key=lambda b: ((b.x0+b.x1)/(2*w)-anchor[0])**2 + ((b.y0+b.y1)/(2*h)-anchor[1])**2)
            expected = [r.x0/w, r.y0/h, r.width/w, r.height/h]
        page.get_by_role("button", name="高亮选文").click()
    else:
        page.get_by_role("button", name="框选图表").click()
        # 整页显示后实际拖动，包括原生旋转与非零裁切框。
        page.get_by_label("PDF 缩放").select_option("page-fit")
        box = sheet.locator(".canvasWrapper").bounding_box()
        x, y, w, h = [box[k] for k in ("x", "y", "width", "height")]
        page.mouse.move(x + .26*w, y + .30*h)
        page.mouse.down()
        page.mouse.move(x + .60*w, y + .52*h, steps=6)
        page.mouse.up()
        expected = [.26, .30, .34, .22]
        page.get_by_label("图号或说明").fill(phrase)
    page.get_by_label("我的批注").fill(f"核对记录 {index}")
    page.get_by_role("button", name="保存摘录").click()
    active = page.locator('.excerpt-list button[aria-pressed="true"]')
    expect(active).to_be_visible()
    eid = active.get_attribute("data-source")
    aid = urlsplit(page.url).fragment.split("/")[2]
    item = next(x for x in request(base + f"/api/reader/{aid}/excerpts") if x["id"] == eid)
    assert item["page"] == number and item["kind"] == kind and phrase in item["quote"], item
    marker = sheet.locator(f'.excerpt-mark[data-excerpt="{eid}"]').first
    expect(marker).to_be_attached()
    same_rect(coordinates(marker), expected)
    return item, expected


def verify(page, item, expected):
    expect(page.get_by_label("PDF 页码")).to_have_value(str(item["page"]))
    sel = page.locator(f'.excerpt-list button[data-source="{item["id"]}"]')
    expect(sel).to_have_attribute("aria-pressed", "true")
    marker = page.locator(f'.page[data-page-number="{item["page"]}"] .excerpt-mark.current').first
    expect(marker).to_be_in_viewport()
    same_rect(coordinates(marker), expected)


def check_status(url, status, payload=None):
    try:
        request(url, payload)
    except HTTPError as err:
        assert err.code == status, (err.code, url)
    else:
        raise AssertionError(f"应返回 {status}，实际成功 {url}")


def run(command, root, quartz_dir):
    library, samples = setup(root, quartz_dir)
    records = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge" if sys.platform == "win32" else None)
        page = browser.new_page(viewport={"width": 1220, "height": 820})
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        with running(command, root) as base:
            for index, (pdf, number, phrase, kind) in enumerate(samples):
                rel = pdf.relative_to(library).as_posix()
                item, expected = capture(page, base, pdf, rel, number, phrase, kind, index)
                records.append((item, expected))
                if index < 2:
                    for _ in range(2):
                        page.get_by_role("button", name="加入探索笔记").click()
                        expect(page.get_by_role("link", name="查看", exact=True)).to_be_visible()
                    page.get_by_role("link", name="查看", exact=True).click()
                    editor = page.locator("#jr-editor [contenteditable=true]")
                    back = editor.locator(f'a[href="{item["href"]}"]')
                    expect(back).to_have_count(1)
                    if index == 0:
                        editor.press("Control+End")
                        editor.press("Enter")
                        page.keyboard.insert_text("已复核原图")
                    back.click()
                    verify(page, item, expected)
                if index == 0:
                    page.get_by_role("button", name="加入我的笔记").click()
                    page.get_by_role("link", name="查看", exact=True).click()
                    page.get_by_role("link", name="回到原文", exact=False).click()
                    verify(page, item, expected)
                    page.get_by_role("button", name="关联矩阵字段").click()
                    page.get_by_role("link", name="查看", exact=True).click()
                    page.locator(f'.matrix-row a[href="{item["href"]}"]').click()
                    verify(page, item, expected)
                    page.get_by_role("button", name="导出 Markdown").click()
                    expect(page.get_by_text("已保存到 文献库浏览器/导出/", exact=False)).to_be_visible()
                    exported = next((library / "文献库浏览器/导出").glob("*.md")).read_text(encoding="utf-8")
                    assert all(value in exported for value in ["Li", "2018", "PDF 第 3 页", phrase, item["href"]])
            first = records[0][0]
            paper_note = library / "我的笔记" / samples[0][0].with_suffix(".md").name
            saved_note = paper_note.read_text(encoding="utf-8")
            check_status(base + "/api/note", 409, {"file": samples[0][0].name, "text": "旧草稿", "base_text": ""})
            assert paper_note.read_text(encoding="utf-8") == saved_note
            url = base + "/api/reader/" + first["attachment_id"] + "/excerpts"
            assert request(url, first)["id"] == first["id"]
            check_status(url, 422, first | {"rects": [[0, 0, 2, 1]]})
            assert not request(base + "/api/journal")[0]["tags"]
            page.goto("about:blank")
            for n, pdf in enumerate(dict.fromkeys(s[0] for s in samples)):
                changed = request(base + "/api/rename", {"file": pdf.name, "path": pdf.relative_to(library).as_posix(), "to": f"复核 {n}.pdf"})
                request(base + "/api/paper/delete", {"file": changed["file"]})
                aid = next(item["attachment_id"] for sample, (item, _) in zip(samples, records) if sample[0] == pdf)
                check_status(base + "/api/reader/" + aid, 409)
                entry = request(base + "/api/trash")["entries"][0]
                request(base + "/api/trash", {"restore": entry["ts"]})
        # 从完整库的副本启动，确认 Markdown 中的引用和 SQLite 中的位置可以一起迁移。
        restored = root / "从备份恢复的库"
        shutil.copytree(library, restored)
        library.rename(root / "旧库留存")
        library = restored
        (root / "config.toml").write_text("[paths]\nlibrary_root = " + json.dumps(str(library)), encoding="utf-8")
        with running(command, root) as base:
            for item, expected in records:
                page.goto(base + "/" + item["href"])
                verify(page, item, expected)
                page.get_by_label("PDF 缩放").select_option("1.5")
                page.locator(f'button[data-source="{item["id"]}"]').click()
                verify(page, item, expected)
            note = (library / "探索笔记/石英声速.md").read_text(encoding="utf-8")
            assert "既有笔记" in note and "已复核原图" in note
            assert all(note.count(item["href"]) == 1 for item, _ in records[:2])
            scroll_page = browser.new_page(viewport={"width": 1080, "height": 720})
            check_journal(scroll_page, urlsplit(base).port)
        browser.close()
        assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--quartz-dir", type=Path)
    args = parser.parse_args()
    command = [str(args.exe.resolve())] if args.exe else [sys.executable, str(DESKTOP / "launcher.py")]
    with tempfile.TemporaryDirectory(prefix="keyantong-excerpts-") as temp:
        run(command, Path(temp), args.quartz_dir)
    print("12 条摘录的高亮、框选、笔记回跳、矩阵、导出、改名、还原与重启验证通过")
