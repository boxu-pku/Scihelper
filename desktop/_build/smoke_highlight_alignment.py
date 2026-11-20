"""用 PDF 印刷坐标拖选，并对照画布的实际墨迹检查高亮。"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.parse import urlencode

import fitz
from playwright.sync_api import expect, sync_playwright

from smoke_pdf_reader import DESKTOP, request, running
from smoke_excerpts import printed_rectangles


WIDTH, HEIGHT = 500, 740
FONT = 10
LEFT = 54
ROWS = [(601, "Above must stay clear"), (613, "TARGET belongs here"), (625, "Second selected line"), (637, "Below must stay clear")]


def sample(root):
    library = root / "验收库"
    folder = library / "文献PDF/01_排版"
    folder.mkdir(parents=True)
    (library / "我的笔记").mkdir()
    path = folder / "紧排双栏.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=WIDTH, height=HEIGHT)
        for i, (y, label) in enumerate(ROWS):
            page.insert_text((LEFT, y), label, fontsize=FONT)
            page.insert_text((285, y), f"Neighbour column {i}", fontsize=FONT)
        turned = pdf.new_page(width=WIDTH,height=HEIGHT)
        turned.insert_text((LEFT,201),"Sideways line above",fontsize=FONT)
        turned.insert_text((LEFT,213),"TURN at this row",fontsize=FONT)
        turned.set_cropbox(fitz.Rect(14,23,WIDTH-12,HEIGHT-15))
        turned.set_rotation(90)
        pdf.save(path)
    (root / "config.toml").write_text("[paths]\nlibrary_root = " + json.dumps(str(library)), encoding="utf-8")
    return path.relative_to(library).as_posix()


def word_width(s):
    return fitz.get_text_length(s, fontsize=FONT)


def drag(page, canvas, start, end, size=(WIDTH, HEIGHT)):
    box = canvas.bounding_box()
    def screen(point):
        return (box["x"] + point[0] / size[0] * box["width"], box["y"] + point[1] / size[1] * box["height"])
    page.mouse.move(*screen(start))
    page.mouse.down()
    page.mouse.move(*screen(end), steps=12)
    page.mouse.up()


def ink_bands(canvas):
    # 直接从画布取左栏前几个字的非白像素。返回纸面坐标中的上下边界。
    return canvas.evaluate("""(cv, [w,h,left]) => {
      const x = Math.round((left + 1) / w * cv.width), cw = Math.round(24 / w * cv.width)
      const top = Math.round(585 / h * cv.height), rows = Math.round(58 / h * cv.height)
      const pixels = cv.getContext("2d").getImageData(x, top, cw, rows).data
      const bands = []
      let start = null
      for (let y=0; y<=rows; y++) {
        let ink = false
        for (let i=0; y<rows && i<cw; i++) {
          const n = 4*(y*cw+i)
          if (pixels[n+3] > 128 && pixels[n] < 150) { ink = true; break }
        }
        if (ink && start === null) start = y
        if (!ink && start !== null) {
          bands.push([(top+start)*h/cv.height, (top+y)*h/cv.height])
          start = null
        }
      }
      return bands
    }""", [WIDTH, HEIGHT, LEFT])


def center(target):
    expect(target).to_be_attached()
    target.evaluate("""async el => {
      el.scrollIntoView({block:'center',inline:'nearest'})
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
    }""")


def rotated_page(page, base, library, rel):
    with fitz.open(library / rel) as doc:
        printed = doc[1]
        r, = printed_rectangles(printed,"TURN")
        y = (r.y0+r.y1)/2
        a = fitz.Point(r.x0+0.2,y) * printed.rotation_matrix
        b = fitz.Point(r.x1-0.2,y) * printed.rotation_matrix
        size = (printed.rect.width,printed.rect.height)
    page.goto(base + "/#/reader?" + urlencode({"path":rel,"page":2}))
    page.get_by_label("PDF 缩放").select_option("page-fit")
    sheet = page.locator('.page[data-page-number="2"]')
    center(sheet.locator(".textLayer span").filter(has_text="TURN").last)
    drag(page,sheet.locator(".canvasWrapper canvas").first, a,b,size)
    page.get_by_role("toolbar",name="选中文字操作").get_by_role("button",name="批注",exact=True).click()
    assert page.locator(".draft blockquote").inner_text() == "TURN", page.locator(".draft blockquote").inner_text()
    page.get_by_role("button",name="取消",exact=True).click()
    print("旋转 90 度、非零裁切框页面上的逐字拖选通过",flush=True)


def real_papers(page, base, library, folder):
    for author, number, phrase, zoom in (("Li 2018", 3, "Measured bulk sound velocity", "1.5"),
                                         ("Sun 2021", 5, "Raw VISAR data", "0.75")):
        pdf = next(folder.glob(author + "*石英*.pdf"))
        local = library / "文献PDF/01_排版" / pdf.name
        shutil.copyfile(pdf, local)
        with fitz.open(local) as doc:
            source = doc[number-1]
            size = (source.rect.width, source.rect.height)
            line = next(line for block in source.get_text("rawdict",flags=0)["blocks"]
                        for line in block.get("lines", []) if phrase in "".join(c["c"] for s in line["spans"] for c in s["chars"]))
            chars = [c for s in line["spans"] for c in s["chars"]]
            start = "".join(c["c"] for c in chars).index(phrase)
            first, last = chars[start], chars[start+len(phrase)-1]
            y = (first["bbox"][1] + first["bbox"][3]) / 2
            x0, x1 = first["bbox"][0], last["bbox"][2]
        page.goto(base + "/#/reader?" + urlencode({"path":local.relative_to(library).as_posix(),"page":number}))
        page.get_by_label("PDF 缩放").select_option(zoom)
        sheet = page.locator(f'.page[data-page-number="{number}"]')
        center(sheet.locator(".textLayer span").filter(has_text=phrase).last)
        canvas = sheet.locator(".canvasWrapper canvas").first
        drag(page, canvas, (x0+.1,y), (x1-.1,y), size)
        toolbar = page.get_by_role("toolbar",name="选中文字操作")
        try:
            expect(toolbar).to_be_visible(timeout=3000)
        except AssertionError:
            print(author, canvas.evaluate("""(cv,[w,h,x,y])=>{
              const r=cv.getBoundingClientRect(), cx=r.x+x/w*r.width, cy=r.y+y/h*r.height
              return {canvas:[r.x,r.y,r.width,r.height], start:[cx,cy], hit:document.elementFromPoint(cx,cy)?.outerHTML.slice(0,260),
                selection:getSelection().toString().slice(0,150),preview:document.querySelectorAll('.drag-preview span').length}
            }""",[size[0],size[1],x0+.1,y]), flush=True)
            raise
        toolbar.get_by_role("button",name="批注",exact=True).click()
        actual = page.locator(".draft blockquote").inner_text()
        if actual != phrase:
            details = sheet.locator(".textLayer span").filter(has_text=phrase).last.evaluate("""(s,[phrase,pw,ph])=>{
              const range=document.createRange(), index=s.firstChild.textContent.indexOf(phrase)
              range.setStart(s.firstChild,index); range.setEnd(s.firstChild,index+phrase.length)
              const b=range.getBoundingClientRect(), cv=s.closest('.page').querySelector('.canvasWrapper').getBoundingClientRect()
              return {domText:[(b.left-cv.left)/cv.width*pw,(b.right-cv.left)/cv.width*pw,(b.top-cv.top)/cv.height*ph,(b.bottom-cv.top)/cv.height*ph],
                full:s.textContent, style:s.style.cssText, font:getComputedStyle(s).fontFamily}
            }""",[phrase,*size])
            raise AssertionError((actual,phrase,(x0,x1,y),details))
        page.get_by_role("button",name="保存摘录",exact=True).click()
        expect(page.get_by_text("摘录已保存",exact=True)).to_be_visible()
        mark = sheet.locator(".excerpt-mark").first
        expect(mark).to_be_visible()
        upper, lower = mark.evaluate("""m => {
          const r=m.getBoundingClientRect(), p=m.closest('.canvasWrapper').getBoundingClientRect()
          return [(r.top-p.top)/p.height,(r.bottom-p.top)/p.height]
        }""")
        assert upper*size[1] < y < lower*size[1], (author,upper*size[1],y,lower*size[1])
        print(author, "实际论文选字与纸面位置通过", flush=True)


def exercise(page, base, root, rel, papers):
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    page.goto(base + "/#/reader?" + urlencode({"path": rel}))
    page.get_by_label("PDF 缩放").select_option("0.75")
    sheet = page.locator('.page[data-page-number="1"]')
    target = sheet.locator(".textLayer span").filter(has_text="TARGET").last
    center(target)
    canvas = sheet.locator(".canvasWrapper canvas").first
    bands = ink_bands(canvas)
    assert len(bands) == 4, bands
    paper = canvas.bounding_box()
    layer = sheet.locator(".textLayer").bounding_box()
    print("画布/选字层宽高", [(round(b["width"]), round(b["height"])) for b in (paper, layer)], "实际墨迹行", bands, flush=True)
    y = sum(bands[1]) / 2
    drag(page, canvas, (LEFT + .3, y), (LEFT + word_width("TARGET") - .25, y))
    toolbar = page.get_by_role("toolbar", name="选中文字操作")
    expect(toolbar).to_be_visible()
    live = sheet.locator(".drag-preview span")
    expect(live).to_have_count(1)
    top, bottom = live.evaluate("""m => {
      const r=m.getBoundingClientRect(),p=m.closest('.canvasWrapper').getBoundingClientRect()
      return [(r.top-p.top)/p.height,(r.bottom-p.top)/p.height]
    }""")
    assert bands[0][1] <= top*HEIGHT < y < bottom*HEIGHT <= bands[2][0]
    toolbar.get_by_role("button", name="批注", exact=True).click()
    draft = page.locator(".draft blockquote")
    assert draft.inner_text() == "TARGET", f"拖选纸面 TARGET 实际取到 {draft.inner_text()!r}"
    page.get_by_label("我的批注").fill("第一版")
    page.get_by_role("button", name="保存摘录", exact=True).click()
    expect(page.get_by_text("摘录已保存", exact=True)).to_be_visible()
    aid = request(base + "/api/reader/open?" + urlencode({"path": rel}))["id"]
    url = base + "/api/reader/" + aid + "/excerpts"
    item, = request(url)
    assert item["quote"] == "TARGET"
    mark = sheet.locator(f'.excerpt-mark[data-excerpt="{item["id"]}"]').first
    expect(mark).to_be_attached()
    marked = mark.bounding_box()
    box = canvas.bounding_box()
    y0 = (marked["y"] - box["y"]) / box["height"] * HEIGHT
    y1 = y0 + marked["height"] / box["height"] * HEIGHT
    assert bands[0][1] <= y0 < y < y1 <= bands[2][0], (bands, y0, y1)
    assert abs((y0+y1)/2 - y) < 2, (bands, y0, y1)
    print("单行选字与相邻两行的墨迹边界通过", flush=True)
    button("收起摘录").click()
    center(target)
    def click_mark(which="left"):
        r = mark.bounding_box()
        page.mouse.click(r["x"]+r["width"]/2,r["y"]+r["height"]/2,button=which)
    click_mark()
    menu = page.get_by_role("toolbar", name="批注操作")
    menu.get_by_role("button",name="编辑批注").click()
    page.get_by_label("我的批注").fill("在原页改好的批注")
    button("保存修改").click()
    expect(page.locator(".source-actions .comment")).to_have_text("在原页改好的批注")
    button("重新选取原文").click()
    center(target)
    drag(page, canvas, (LEFT+word_width("Second")-.25, sum(bands[2])/2), (LEFT+.3,y))
    expect(live).to_have_count(2)
    copied = page.evaluate("""() => {
      const data = new DataTransfer()
      document.activeElement.dispatchEvent(new ClipboardEvent("copy",{bubbles:true,cancelable:true,clipboardData:data}))
      return data.getData("text/plain")
    }""")
    assert copied == "TARGET belongs here\nSecond", copied
    toolbar.get_by_role("button",name="使用这段原文").click()
    assert page.locator(".draft blockquote").inner_text() == "TARGET belongs here\nSecond"
    button("保存修改").click()
    expect(page.get_by_text("摘录已保存",exact=True)).to_be_visible()
    after = request(url + "/" + item["id"])
    assert after["href"] == item["href"] and after["comment"] == "在原页改好的批注"
    assert len(after["rects"]) == 2 and all(r[2]*WIDTH < 285 for r in after["rects"]), after["rects"]
    button("收起摘录").click()
    center(target)
    click_mark("right")
    menu.get_by_role("button",name="删除批注").click()
    expect(mark).to_have_count(0)
    assert request(url) == []
    button("恢复摘录").click()
    expect(mark).to_be_attached()
    # 模拟已存的旧版偏移：原文唯一时，显示位置应回到实际文字。
    old = request(url, {"id":"d"*32, "kind":"text","page":1,"rects":[[.1,.4,.35,.42]],"quote":"Above must stay clear"})
    page.goto(base + "/" + old["href"])
    legacy_mark = sheet.locator(f'.excerpt-mark[data-excerpt="{old["id"]}"]')
    expect(legacy_mark).to_be_visible()
    center(sheet.locator(".textLayer span").filter(has_text="Above").last)
    r = legacy_mark.bounding_box()
    box = canvas.bounding_box()
    assert abs((r["y"]+r["height"]/2-box["y"])/box["height"]*HEIGHT - sum(bands[0])/2) < 2
    row = page.locator(".excerpt-list li").filter(has=page.locator(f'[data-source="{old["id"]}"]'))
    row.get_by_role("button",name="删除批注").click()
    expect(legacy_mark).to_have_count(0)
    print("逆向跨两行只标左栏，原页编辑、删除、恢复、重选和旧批注定位通过", flush=True)
    rotated_page(page,base,root / "验收库",rel)
    if papers:
        real_papers(page, base, root / "验收库", papers)
    assert not errors, errors


def run(command, root, papers):
    rel = sample(root)
    with running(command, root) as base, sync_playwright() as pw:
        with pw.chromium.launch(channel="msedge" if sys.platform == "win32" else None) as browser:
            page = browser.new_page(viewport={"width": 1264, "height": 820}, device_scale_factor=1.25)
            exercise(page, base, root, rel, papers)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--quartz-dir", type=Path)
    args = parser.parse_args()
    command = [str(args.exe.resolve())] if args.exe else [sys.executable, str(DESKTOP / "launcher.py")]
    with tempfile.TemporaryDirectory(prefix="keyantong-ink-", ignore_cleanup_errors=True) as tmp:
        run(command, Path(tmp), args.quartz_dir)
