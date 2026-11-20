"""桌面版启动后运行 python _build/smoke_journal_scroll.py [--port 8790]。

需要 Python Playwright。Windows 使用本机 Edge，其他平台使用 Playwright Chromium。
两篇测试笔记由浏览器拦截返回，写请求不会到达文献库。
"""
import argparse
import sys
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page, Route, expect, sync_playwright


def check_journal(page: Page, port: int) -> None:
    titles = ["第一篇长笔记", "第二篇长笔记"]
    topics = [{"file": title + ".md", "title": title} for title in titles]
    sections = "\n\n".join(f"阅读段落 {i}" for i in range(160))

    def journal_response(route: Route) -> None:
        url = urlsplit(route.request.url)
        if route.request.method == "GET" and url.path == "/api/journal":
            route.fulfill(json=topics)
        elif route.request.method == "GET" and url.path == "/api/journal/file":
            name = parse_qs(url.query)["name"][0]
            title = name.removesuffix(".md")
            route.fulfill(json={"name": name, "text": f"# {title}\n\n{sections}", "mtime": "1"})
        else:
            route.abort()

    page.route("**/api/journal**", journal_response)
    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
    page.get_by_role("link", name="探索笔记", exact=True).click()
    editor = page.locator("#jr-editor [contenteditable=true]")
    viewport = page.locator("main.content")
    for index, title in enumerate(titles):
        if index:
            page.locator(".jn-item").get_by_text(title, exact=True).click()
        heading = editor.get_by_role("heading", name=title, exact=True)
        expect(heading).to_be_attached()
        expect(editor).to_be_focused()
        expect(heading).to_be_in_viewport(ratio=1)
        expect(viewport).to_have_js_property("scrollTop", 0)
        assert heading.evaluate("""heading => {
            const selection = window.getSelection()
            return selection.isCollapsed && heading.contains(selection.anchorNode) && selection.anchorOffset === 0
        }"""), f"{title} 的光标没有停在开头"
        page.keyboard.press("Meta+ArrowDown" if sys.platform == "darwin" else "Control+End")
        expect(editor.get_by_text("阅读段落 159", exact=True)).to_be_in_viewport()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        channel = "msedge" if sys.platform == "win32" else None
        browser = playwright.chromium.launch(channel=channel)
        try:
            check_journal(browser.new_page(viewport={"width": 1080, "height": 720}), args.port)
        finally:
            browser.close()
    print("探索笔记首次打开、切换、光标与手动滚动检查通过")
