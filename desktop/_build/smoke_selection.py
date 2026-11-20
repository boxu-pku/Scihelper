"""在独立库、独立模型配置中验证选区工具条，以及旧批注和已引用摘录。"""
import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from urllib.parse import urlencode
from uuid import uuid4

import fitz
from playwright.sync_api import expect, sync_playwright

from smoke_excerpts import check_status
from smoke_pdf_reader import DESKTOP, request, running


QUOTE = "Sound speed is 6.2 km/s at 20 GPa."
TRANSLATION = "在 20 GPa 下，声速为 6.2 km/s。"
OTHER = "An adjacent paragraph stays local."


@contextmanager
def model_server():
    received = []
    pending, release = threading.Event(), threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append(body)
            attempt = len(received)
            if attempt == 2:
                pending.set()
                release.wait(10)
            payload = json.dumps({"choices": [{"message": {"content": TRANSLATION},
                                               "finish_reason": "length" if attempt == 1 else "stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except OSError:
                pass

        def log_message(self, *args):
            pass
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        listener = threading.Thread(target=server.serve_forever, daemon=True)
        listener.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", received, pending, release
        finally:
            release.set()
            server.shutdown()
            listener.join()


def select(page, phrase, occurrence=0):
    span = page.locator(".textLayer span").filter(has_text=phrase).nth(occurrence)
    span.scroll_into_view_if_needed()
    span.evaluate("""(el, text) => {
        const node = el.firstChild, start = node.textContent.indexOf(text)
        const range = document.createRange()
        range.setStart(node, start); range.setEnd(node, start + text.length)
        const selection = getSelection(); selection.removeAllRanges(); selection.addRange(range)
    }""", phrase)
    toolbar = page.get_by_role("toolbar", name="选中文字操作")
    expect(toolbar).to_be_visible()
    return toolbar


def run(root, command):
    lib = root / "验收库"
    folder = lib / "文献PDF/01_实验"
    folder.mkdir(parents=True)
    (lib / "我的笔记").mkdir()
    pdf = folder / "选段测试.pdf"
    with fitz.open() as doc:
        sheet = doc.new_page()
        sheet.insert_text((65, 130), QUOTE)
        sheet.insert_text((65, 175), OTHER)
        sheet.insert_text((65, 235), QUOTE)
        doc.save(pdf)
    digest = sha256(pdf.read_bytes()).hexdigest()
    (root / "config.toml").write_text("[paths]\nlibrary_root = " + json.dumps(str(lib)), encoding="utf-8")
    rel = pdf.relative_to(lib).as_posix()
    with model_server() as (model, calls, pending, release), sync_playwright() as pw:
        with pw.chromium.launch(channel="msedge" if sys.platform == "win32" else None) as browser:
            page = browser.new_page(viewport={"width": 1280, "height": 850})
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            button = lambda name: page.get_by_role("button", name=name, exact=True)
            with running(command, root) as base:
                aid = request(base + "/api/reader/open?" + urlencode({"path": rel}))["id"]
                api = base + "/api/reader/" + aid + "/excerpts"
                legacy = uuid4().hex
                with closing(sqlite3.connect(lib / "文献库浏览器/data/reading.sqlite3")) as db, db:
                    db.execute("""CREATE TABLE excerpts(id TEXT PRIMARY KEY,attachment_id TEXT,page INTEGER,kind TEXT,
                                  rects TEXT,quote TEXT,comment TEXT,citation TEXT)""")
                    db.execute("INSERT INTO excerpts VALUES (?,?,?,?,?,?,?,?)",
                               (legacy, aid, 1, "text", "[[0.1,0.1,0.2,0.2]]", "既有高亮", "旧批注", "旧出处"))
                old = request(api)[0]
                assert (old["id"], old["color"], old["style"], old["revision"]) == (legacy, "yellow", "highlight", 0)
                page.goto(base + "/#/reader/" + aid)
                span = page.locator(".textLayer span").filter(has_text=OTHER).first
                span.scroll_into_view_if_needed()
                box = span.bounding_box()
                y = box["y"] + box["height"] / 2
                page.mouse.move(box["x"] + 1, y)
                page.mouse.down()
                page.mouse.move(box["x"] + box["width"] * 0.55, y, steps=12)
                page.mouse.up()
                bar = page.get_by_role("toolbar", name="选中文字操作")
                expect(bar).to_be_visible()
                bar.get_by_role("button", name="高亮", exact=True).click()
                expect(page.get_by_text("摘录已保存", exact=True)).to_be_visible()
                assert len(request(api)) == 2 and not calls
                highlighted = next(row for row in request(api) if row["id"] != legacy)
                assert highlighted["text_offset"] is not None
                page.get_by_label("PDF 缩放").select_option("0.75")
                select(page, highlighted["quote"]).get_by_role("button", name="批注", exact=True).click()
                expect(button("保存修改")).to_be_visible()
                button("取消").click()
                select(page, QUOTE).get_by_role("button", name="批注", exact=True).click()
                page.get_by_label("我的批注").fill("原始注释")
                page.get_by_label("标记颜色").select_option("blue")
                page.get_by_label("标记样式").select_option("underline")
                button("保存并加入我的笔记").click()
                expect(page.get_by_text("已加入我的笔记", exact=False)).to_be_visible()
                item = next(row for row in request(api) if row["quote"] == QUOTE)
                url = api + "/" + item["id"]
                marker = page.locator(f'.excerpt-mark[data-excerpt="{item["id"]}"]')
                expect(marker.first).to_have_attribute("data-style", "underline")
                expect(marker.first).to_have_attribute("data-color", "blue")
                note = lib / "我的笔记" / pdf.with_suffix(".md").name
                assert "原始注释" in note.read_text(encoding="utf-8")
                journal_entry = request(url + "/insert", {"target": "journal", "topic": "选段复核"})
                journal_target = {"target": "journal", "topic_file": journal_entry["topic_file"]}
                journal_note = lib / "探索笔记" / journal_entry["topic_file"]
                assert "原始注释" in journal_note.read_text(encoding="utf-8")
                bar = select(page, QUOTE)
                page.keyboard.press("Tab")
                expect(bar.get_by_role("button", name="高亮", exact=True)).to_be_focused()
                bar.get_by_role("button", name="翻译", exact=True).click()
                expect(page.get_by_role("alert")).to_contain_text("AI 设置")
                assert not calls
                page.get_by_label("我的批注").fill("重试期间正在编辑的意见")
                request(base + "/api/ai/config", {"base_url": model, "allow_local": True, "model": "test-translator"})
                button("重试翻译").click()
                expect(page.get_by_role("alert")).to_contain_text("完整译文")
                button("重试翻译").click()
                assert pending.wait(5)
                button("取消等待").click()
                release.set()
                expect(button("翻译选段")).to_be_enabled()
                expect(page.get_by_label("我的批注")).to_have_value("重试期间正在编辑的意见")
                button("翻译选段").click()
                expect(page.locator(".draft .translated")).to_have_text(TRANSLATION)
                expect(page.get_by_label("我的批注")).to_have_value("重试期间正在编辑的意见")
                page.get_by_label("我的批注").fill("我的复核意见")
                button("保存并加入我的笔记").click()
                expect(page.get_by_text("已加入我的笔记", exact=False)).to_be_visible()
                current = request(url)
                assert len(request(api)) == 3 and current["translation"] == TRANSLATION
                assert len(calls) == 3 and all(c["messages"][-1] == {"role": "user", "content": QUOTE} and
                    OTHER not in json.dumps(c) for c in calls)
                text = note.read_text(encoding="utf-8")
                assert text.count(item["href"]) == 1 and all(x in text for x in [QUOTE, TRANSLATION, "我的复核意见"])
                assert "原始注释" not in text
                request(url + "/insert", journal_target)
                refreshed = journal_note.read_text(encoding="utf-8")
                assert refreshed.count(item["href"]) == 1 and TRANSLATION in refreshed and "原始注释" not in refreshed
                edited = refreshed.replace("我的复核意见", "我在探索笔记里亲自改写的内容")
                journal_note.write_text(edited, encoding="utf-8")
                check_status(url + "/insert", 422, journal_target)
                assert journal_note.read_text(encoding="utf-8") == edited
                check_status(url + "/update", 409, {"revision": item["revision"], "comment": "过期编辑"})
                query = base + "/api/search?" + urlencode({"q": "声速为"})
                assert [r["id"] for r in request(query)["excerpt_results"]] == [item["id"]]
                page.locator(".excerpt-list li").filter(has=page.locator(f'[data-source="{item["id"]}"]')).get_by_role("button", name="删除批注").click()
                expect(button("恢复摘录")).to_be_visible()
                assert not request(query)["excerpt_results"] and len(request(api)) == 2
                journal = request(base + "/api/reader/" + aid + "/export", {})
                assert TRANSLATION not in (lib / "文献库浏览器/导出" / journal["file"]).read_text(encoding="utf-8")
            # 旧版本只记选区坐标，升级后以另一缩放重选亦应识别为同一处。
            with closing(sqlite3.connect(lib / "文献库浏览器/data/reading.sqlite3")) as db, db:
                db.execute("DELETE FROM excerpt_text_anchors WHERE excerpt_id=?", (highlighted["id"],))
            with running(command, root) as base:
                page.goto(base + "/" + item["href"])
                expect(button("恢复摘录")).to_be_visible()
                expect(marker.first).to_be_in_viewport()
                button("恢复摘录").click()
                expect(page.locator(".source-actions .translated")).to_contain_text(TRANSLATION)
                select(page, QUOTE).get_by_role("button", name="翻译", exact=True).click()
                expect(page.locator(".draft .translated")).to_have_text(TRANSLATION)
                assert len(calls) == 3
                button("取消").click()
                page.get_by_label("PDF 缩放").select_option("1.5")
                select(page, highlighted["quote"]).get_by_role("button", name="批注", exact=True).click()
                expect(button("保存修改")).to_be_visible()
                button("取消").click()
                assert len(request(base + "/api/reader/" + aid + "/excerpts")) == 3
                select(page, QUOTE, occurrence=1).get_by_role("button", name="批注", exact=True).click()
                expect(page.get_by_label("我的批注")).to_have_value("")
                button("保存摘录").click()
                expect(page.get_by_text("摘录已保存", exact=True)).to_be_visible()
                same_words = [r for r in request(base + "/api/reader/" + aid + "/excerpts") if r["quote"] == QUOTE]
                assert len(same_words) == 2 and len({r["text_offset"] for r in same_words}) == 2
                assert not errors, errors
    assert sha256(pdf.read_bytes()).hexdigest() == digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    args = parser.parse_args()
    command = [str(args.exe.resolve())] if args.exe else [sys.executable, str(DESKTOP / "launcher.py")]
    with tempfile.TemporaryDirectory(prefix="keyantong-selection-") as tmp:
        run(Path(tmp), command)
    print("选区工具条、多色下划线、批注修改、翻译重试与取消、笔记同步、旧记录和移除后回跳恢复通过")
