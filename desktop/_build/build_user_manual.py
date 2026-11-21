"""从离线 HTML 生成带目录和练习附件的 A4 手册。

在有中文字体、PyMuPDF、Playwright 和 Edge 的 Windows 电脑上运行
python _build/build_user_manual.py。普通安装与阅读无需构建工具。
"""
from pathlib import Path
from shutil import copyfile
import sys

import fitz
from playwright.sync_api import sync_playwright


MANUAL = Path(__file__).resolve().parents[1] / "manual"
EXERCISE = MANUAL / "练习-温度采样.pdf"
OUTPUT = MANUAL / "科研通用户手册.pdf"


def main():
    copyfile(MANUAL.parent / "_build" / "app-256.png", MANUAL / "images" / "keyantong.png")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge" if sys.platform == "win32" else None)
        page = browser.new_page()
        page.goto((MANUAL / "index.html").as_uri(), wait_until="load")
        page.emulate_media(media="print")
        page.evaluate("document.fonts.ready")
        missing = page.locator("img").evaluate_all(
            "images => images.filter(img => !img.complete || !img.naturalWidth).map(img => img.src)"
        )
        if missing:
            raise ValueError(f"手册插图无法读取 {missing}")
        titles = page.locator(".sheet").evaluate_all(
            "sheets => sheets.map(sheet => sheet.querySelector('h1, h2').textContent)"
        )
        developer = page.locator("#manual-developer").inner_text()
        contents = page.locator(".toc a").evaluate_all(
            "links => links.map(a => [document.querySelector(a.hash).id, Number(a.lastElementChild.textContent)])"
        )
        sections = page.locator(".sheet").evaluate_all("sheets => sheets.map(s => s.id)")
        for anchor, printed in contents:
            if sections.index(anchor) + 1 != printed:
                raise ValueError(f"目录页码与章节顺序不符 {anchor}")
        encoded = page.pdf(prefer_css_page_size=True, print_background=True, tagged=True, outline=True)
        browser.close()

    with fitz.open(stream=encoded, filetype="pdf") as document:
        if len(document) != len(titles):
            raise ValueError(f"分页溢出：预期 {len(titles)} 页，得到 {len(document)} 页")
        if not document.get_toc():
            raise ValueError("PDF 缺少书签")
        for number, (sheet, title) in enumerate(zip(document, titles), 1):
            if "".join(title.split()) not in "".join(sheet.get_text().split()):
                raise ValueError(f"第 {number} 页标题排版或字体异常 {title}")
        document.embfile_add("temperature-sampling.pdf", EXERCISE.read_bytes(),
                             filename="temperature-sampling.pdf", ufilename=EXERCISE.name,
                             desc="温度采样练习（两页）")
        document.set_metadata({**document.metadata, "title": "科研通用户手册", "author": developer,
                               "subject": "Windows 桌面版中文操作指南"})
        rendered = document.tobytes(garbage=3, deflate=True)
    OUTPUT.write_bytes(rendered)
    print(f"{OUTPUT.name}  ·  {len(titles)} 页  ·  {len(rendered):,} 字节")


if __name__ == "__main__":
    main()
