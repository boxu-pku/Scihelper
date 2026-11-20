"""在全新临时库中检验离线引用、跨论文摘录、图文包与篇内导航。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote, urlencode
from uuid import uuid4
from zipfile import ZipFile

import fitz
from playwright.sync_api import TimeoutError as PlaywrightTimeout, expect, sync_playwright

from smoke_excerpts import check_status, setup
from smoke_pdf_reader import DESKTOP, request, running


STYLES = ["gbt-numeric", "gbt-ad", "aip", "apa", "ieee", "nature"]
TEST_WORD = "石英图框核对"


def citations(page, base, library, samples):
    imported = library.parent / "新库题录.json"
    records = [
        ("A quartz fixture for offline citations", "Miller", "2018", samples[0][0]),
        ("石英声速中文引用样本", "李明", "2021", samples[2][0]),
    ]
    imported.write_text(json.dumps([{"type": "article-journal", "title": title,
        "author": [{"family" if author == "Miller" else "literal": author}], "issued": {"date-parts": [[int(year)]]},
        "container-title": "Research Notes"} for title, author, year, _ in records],
        ensure_ascii=False), encoding="utf-8")
    inbox = request(base + "/api/inbox", {"action": "zotero_import", "path": str(imported)})
    assert inbox["imported"] == 2
    for title, author, year, path in records:
        record = next(entry for entry in inbox["entries"] if entry["title"] == title)
        request(base + "/api/refs", {"file": path.name, "patch": {"title": record["title"],
            "authors": [{"family": record["authors"]}], "year": record["year"], "container": record["journal"], "type": "article-journal"}})
        page.goto("about:blank")
        page.goto(base + "/#/workbench/" + quote(path.name))
        page.get_by_role("button", name="复制引用").click()
        for i, style in enumerate(STYLES):
            page.locator(".cite-grid").first.get_by_role("button").nth(i).click()
            expect(page.locator(".cite-tip")).to_contain_text("已复制（" + style + "）")
            copied = page.evaluate("navigator.clipboard.readText()")
            assert author.casefold() in copied.casefold() and year in copied, (style, copied)
    page.goto(base + "/#/export")
    for style in STYLES:
        page.locator('select').filter(has=page.locator('option[value="ieee"]')).select_option(style)
        with page.expect_response(lambda r: r.url.endswith("/api/export/save") and r.request.method == "POST") as saved:
            page.get_by_role("button", name="渲染参考文献表").click()
        out = library / "文献库浏览器/导出" / saved.value.json()["file"]
        body = out.read_text(encoding="utf-8").casefold()
        assert "miller" in body and "李明" in body and "2018" in body and "2021" in body, style
    # 恢复真实文献的题录，让后面的出处断言核对 Li 2018。
    path = samples[0][0]
    with fitz.open(path) as doc:
        title = doc.metadata.get("title") or path.stem
    request(base + "/api/refs", {"file": path.name, "patch": {"title": title, "authors": [{"family": "Li"}], "year": "2018"}})


def mark_figure(page, base, library, sample, topic):
    path, number, caption, _ = sample
    with fitz.open(path) as doc:
        sheet = doc[number - 1]
        assert sheet.search_for(caption), caption
        region = fitz.Rect(sheet.get_image_info()[0]["bbox"])
        desired = [region.x0 / sheet.rect.width, region.y0 / sheet.rect.height,
                   region.x1 / sheet.rect.width, region.y1 / sheet.rect.height]
    page.goto(base + "/#/reader?" + urlencode({"path": path.relative_to(library).as_posix(), "page": number}))
    expect(page.get_by_label("PDF 页码")).to_have_value(str(number))
    page.get_by_role("button", name="框选图表").click()
    page.get_by_label("PDF 缩放").select_option("page-fit")
    surface = page.locator(f'.page[data-page-number="{number}"] .canvasWrapper')
    surface.scroll_into_view_if_needed()
    box = surface.bounding_box()
    x, y, w, h = (box[field] for field in ("x", "y", "width", "height"))
    page.mouse.move(x + w * desired[0], y + h * desired[1])
    page.mouse.down()
    page.mouse.move(x + w * desired[2], y + h * desired[3], steps=6)
    page.mouse.up()
    # 一条命中说明，另一条命中批注。两条都在加入任何笔记前即可搜到。
    label = "图 2 · " + caption
    comment = "与实验记录对照"
    if number == 3:
        label += " " + TEST_WORD
    else:
        comment += " " + TEST_WORD
    page.get_by_label("图号或说明").fill(label)
    page.get_by_label("我的批注").fill(comment)
    page.get_by_role("button", name="保存摘录").click()
    selected = page.locator('.excerpt-list button[aria-pressed="true"]')
    expect(selected).to_be_visible()
    eid = selected.get_attribute("data-source")
    hits = request(base + "/api/search?" + urlencode({"q": TEST_WORD}))["excerpt_results"]
    item = next(h for h in hits if h["id"] == eid)
    page.get_by_label("探索笔记", exact=True).select_option(topic)
    page.get_by_role("button", name="加入探索笔记").click()
    expect(page.get_by_role("link", name="查看", exact=True)).to_be_visible()
    if number == 3:
        page.get_by_role("button", name="加入我的笔记").click()
        expect(page.get_by_text("已加入我的笔记", exact=False)).to_be_visible()
    return item, region


def search_hits(page, base, items):
    url = base + "/#/search?" + urlencode({"q": TEST_WORD})
    for item in items:
        page.goto(url)
        section = page.get_by_role("region", name="我的摘录")
        expect(section.get_by_role("link")).to_have_count(2)
        section.locator(f'a[href="{item["href"]}"]').click()
        expect(page.get_by_label("PDF 页码")).to_have_value(str(item["page"]))
        expect(page.locator(f'.excerpt-mark.current[data-excerpt="{item["id"]}"]')).to_be_in_viewport()
        expect(page.get_by_role("link", name="返回检索结果")).to_be_visible()
    hits = request(base + "/api/search?" + urlencode({"q": "图 2 " + TEST_WORD}))["excerpt_results"]
    assert {hit["id"] for hit in hits} == {item["id"] for item in items}


def search_highlight(page, base, library, sample):
    path, number, caption, _ = sample
    page.goto(base + "/#/reader?" + urlencode({"path": path.relative_to(library).as_posix(), "page": number}))
    span = page.locator(f'.page[data-page-number="{number}"] .textLayer span').filter(has_text=caption).last
    span.scroll_into_view_if_needed()
    span.evaluate("""(el, phrase) => {
        const text = el.firstChild, start = text.textContent.indexOf(phrase), range = document.createRange()
        range.setStart(text, start); range.setEnd(text, start + phrase.length)
        getSelection().removeAllRanges(); getSelection().addRange(range)
    }""", caption)
    page.get_by_role("button", name="高亮选文").click()
    page.get_by_label("我的批注").fill("复核图注原文")
    page.get_by_role("button", name="保存摘录").click()
    selected = page.locator('.excerpt-list button[aria-pressed="true"]')
    expect(selected).to_be_visible()
    query = urlencode({"q": caption.upper() + " 复核图注原文"})
    hits = request(base + "/api/search?" + query)["excerpt_results"]
    assert len(hits) == 1 and hits[0]["id"] == selected.get_attribute("data-source") and hits[0]["kind"] == "text"


def verify_bundle(browser, page, base, library, topic, items, regions, samples):
    page.goto(base + "/#/journal/" + quote(topic))
    ed = page.locator("#jr-editor [contenteditable=true]")
    ed.press("Control+End")
    ed.press("Enter")
    page.keyboard.insert_text("组会复核两幅图的原始记录")
    with page.expect_response(lambda r: "/api/journal/export?" in r.url) as finished:
        page.get_by_role("button", name="导出带图笔记 ZIP").click()
    out = finished.value.json()
    assert out["images"] == 3 and not out["remote_images"], out
    offline = library.parent / "离线交接"
    offline.mkdir()
    with ZipFile(library / "文献库浏览器/导出" / out["file"]) as archive:
        assert archive.testzip() is None and len(archive.namelist()) == 4
        archive.extractall(offline)
    md = (offline / "笔记.md").read_text(encoding="utf-8")
    assert all(word in md for word in ["既有笔记", "组会复核", "Li", "2018", "Sun", "2021", "PDF 第 3 页", "PDF 第 5 页", "Measured bulk", "Raw VISAR"])
    assert "#/reader/" not in md and "附件/" not in md
    for item, region, (pdf, number, _, _) in zip(items, regions, samples):
        actual = fitz.Pixmap(str(offline / "assets" / (item["id"] + ".png")))
        with fitz.open(pdf) as source:
            expected = source[number - 1].get_pixmap(clip=region)
        # 比较整张图像的色块分布，容许实际鼠标框选有 1–2 像素的舍入差异。
        a = fitz.Pixmap(actual, 32, 24).samples
        b = fitz.Pixmap(expected, 32, 24).samples
        assert len(a) == len(b) and sum(abs(x-y) for x, y in zip(a, b))/len(a) < 12, pdf
    with browser.new_context(offline=True) as disconnected:
        preview = disconnected.new_page()
        preview.goto((offline / "笔记.md").as_uri())
        preview.add_script_tag(content=(DESKTOP.parent / "static/marked.min.js").read_text(encoding="utf-8"))
        preview.evaluate("md => { document.body.innerHTML = marked.parse(md) }", md)
        preview.wait_for_function("document.images.length === 3 && [...document.images].every(i => i.complete && i.naturalWidth > 0)")
    for item in items:
        single = request(base + f"/api/reader/{item['attachment_id']}/export?format=zip", {})
        assert single["images"] == 1


def check_rotations(base, folder):
    path = folder / "旋转裁切图框.pdf"
    with fitz.open() as pdf:
        for angle in (0, 90, 180, 270):
            pg = pdf.new_page(width=340, height=420)
            pg.draw_rect((65, 120, 125, 180), color=None, fill=(1, 0, 0))
            pg.draw_rect((125, 120, 185, 180), color=None, fill=(0, 0, 1))
            pg.set_cropbox(fitz.Rect(25, 40, 325, 400))
            pg.set_rotation(angle)
        pdf.save(path)
    rel = "文献PDF/" + folder.name + "/" + path.name
    aid = request(base + "/api/reader/open?" + urlencode({"path": rel}))["id"]
    ids = []
    for i in range(4):
        eid = uuid4().hex
        request(base + f"/api/reader/{aid}/excerpts", {"id": eid, "page": i+1, "kind": "area",
            "quote": "双色方向检查", "rects": [[40/300, 1-140/360, 160/300, 1-80/360]]})
        ids.append(eid)
    export = base + f"/api/reader/{aid}/export?format=zip"
    name = request(export, {})["file"]
    outdir = folder.parents[1] / "文献库浏览器/导出"
    with ZipFile(outdir / name) as z:
        for i, eid in enumerate(ids):
            pix = fitz.Pixmap(z.read("assets/" + eid + ".png"))
            assert (pix.width > pix.height) == (i % 2 == 0)
            coords = [(0.25, 0.5), (0.5, 0.25), (0.75, 0.5), (0.5, 0.75)]
            for test_index, rgb in ((i, (255, 0, 0)), ((i + 2) % 4, (0, 0, 255))):
                x, y = coords[test_index]
                assert pix.pixel(int(x * pix.width), int(y * pix.height)) == rgb, i
    paths = set(outdir.iterdir())
    path.write_bytes(b"replaced in the isolated library")
    check_status(export, 409, {})
    assert set(outdir.iterdir()) == paths


def navigation(page, base, library, paths):
    def open_pdf(path):
        page.goto(base + "/#/reader?" + urlencode({"path": path.relative_to(library).as_posix(), "page": 1}))
        expect(page.get_by_label("PDF 页码")).to_have_value("1")
    open_pdf(paths[0])
    page.get_by_role("button", name="目录", exact=True).click()
    expect(page.get_by_text("本篇 PDF 没有内嵌目录")).to_be_visible()
    page.get_by_role("button", name="收起目录").click()
    zoom = page.get_by_label("PDF 缩放")
    zoom.select_option("1.5")
    link = page.locator('.page[data-page-number="1"] .annotationLayer a[href$="intralink-c1"]').first
    link.scroll_into_view_if_needed()
    reading = page.locator(".reader-viewport")
    coords = "() => [document.querySelector('.reader-viewport').scrollTop, document.querySelector('.reader-viewport').scrollLeft]"
    assert page.evaluate(coords)[0] > 30
    link.hover()
    tooltip = page.get_by_role("tooltip")
    expect(tooltip).to_contain_text("第 5 页")
    assert tooltip.locator("img").evaluate("img => img.naturalWidth") >= 250
    page.mouse.move(0, 0)
    expect(tooltip).to_have_count(0)
    link.focus()
    expect(tooltip).to_be_visible()
    expect(page.get_by_label("PDF 页码")).to_have_value("1")
    origin = page.evaluate(coords)
    page.keyboard.press("Enter")
    expect(page.get_by_label("PDF 页码")).to_have_value("5")
    zoom.select_option("0.75")
    page.get_by_role("button", name="返回阅读位置").click()
    expect(page.get_by_label("PDF 页码")).to_have_value("1")
    expect(zoom).to_have_value("1.5")
    try:
        page.wait_for_function("([y,x]) => {const v=document.querySelector('.reader-viewport'); return Math.abs(v.scrollTop-y)<=2 && Math.abs(v.scrollLeft-x)<=2}", arg=origin, timeout=4000)
    except PlaywrightTimeout as err:
        raise AssertionError(f"阅读返回前后偏移 {origin} → {page.evaluate(coords)}") from err
    external = reading.locator('.annotationLayer a[href^="http"]').first
    external.hover()
    expect(external).to_have_attribute("target", "_blank")
    expect(tooltip).to_have_count(0)
    open_pdf(paths[1])
    page.get_by_role("button", name="目录", exact=True).click()
    expect(page.locator(".outline-entry")).to_have_count(8)
    page.get_by_role("button", name="Results", exact=True).click()
    expect(page.get_by_label("PDF 页码")).to_have_value("5")
    page.get_by_role("button", name="返回阅读位置").click()
    expect(page.get_by_label("PDF 页码")).to_have_value("1")


def run(command, root, quartz):
    library, samples = setup(root, quartz)
    topic = "石英声速.md"
    assets = library / "探索笔记/附件/石英声速"
    assets.mkdir(parents=True)
    pix = fitz.Pixmap(fitz.csRGB, (0, 0, 30, 30))
    pix.clear_with(128)
    pix.save(str(assets / "附图.png"))
    with (library / "探索笔记" / topic).open("a", encoding="utf-8") as f:
        f.write("\n![组会附图](附件/石英声速/附图.png)\n")
    paths = [s[0] for s in samples[:2]]
    checksums = [hashlib.sha256(p.read_bytes()).digest() for p in paths]
    assert not (library / "文献库浏览器/static").exists()
    with sync_playwright() as pw, running(command, root) as base:
        with pw.chromium.launch(channel="msedge" if sys.platform == "win32" else None) as browser:
            with browser.new_context(viewport={"width": 1220, "height": 820}, permissions=["clipboard-read", "clipboard-write"]) as context:
                remote = []
                failures = []
                def restrict(route):
                    if route.request.url.startswith(base + "/"):
                        route.continue_()
                    else:
                        remote.append(route.request.url)
                        route.abort()
                context.route("http://**/*", restrict)
                context.route("https://**/*", restrict)
                page = context.new_page()
                page.on("pageerror", lambda e: failures.append(str(e)))
                assert not request(base + "/api/search?q=quartz")["excerpt_results"]
                assert not (library / "文献库浏览器/data/reading.sqlite3").exists()
                citations(page, base, library, samples)
                print("中英文题录的六种引用和参考文献表通过", flush=True)
                items, regions = zip(*(mark_figure(page, base, library, sample, topic) for sample in samples[:2]))
                search_hits(page, base, items)
                search_highlight(page, base, library, samples[0])
                print("Li、Sun 图 2、原文高亮和批注的全库检索与选区回跳通过", flush=True)
                verify_bundle(browser, page, base, library, topic, items, regions, samples)
                navigation(page, base, library, paths)
                check_rotations(base, paths[0].parent)
                assert not remote and not failures, (remote, failures)
    assert [hashlib.sha256(p.read_bytes()).digest() for p in paths] == checksums


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quartz-dir", type=Path, required=True)
    parser.add_argument("--exe", type=Path)
    args = parser.parse_args()
    cmd = [str(args.exe.resolve())] if args.exe else [sys.executable, str(DESKTOP / "launcher.py")]
    with tempfile.TemporaryDirectory(prefix="keyantong-offline-") as temp:
        run(cmd, Path(temp), args.quartz_dir)
    print("六种离线引用、两篇图 2 跨笔记检索与离线图文包、四种页面方向、引文预览与原位返回、八项目录通过")
