"""内置阅读器回归。使用临时库、PyMuPDF 和 Playwright，Windows 默认使用 Edge。

在 desktop 下运行 python _build/smoke_pdf_reader.py [--exe dist/文献库/文献库.exe]。
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import fitz
from playwright.sync_api import expect, sync_playwright

from smoke_packaged import free_port, stop


DESKTOP = Path(__file__).resolve().parents[1]


def request(url, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    with urlopen(Request(url, data=body, headers={"Content-Type": "application/json"}), timeout=8) as response:
        return json.load(response)


@contextmanager
def running(command, root):
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ | {"LITLIB_CONFIG_DIR": str(root)}
    if sys.platform == "win32" and command[0] == sys.executable and sys._base_executable != sys.executable:
        # 直接持有后端进程句柄，测试退出时一并释放临时日志和数据库。
        env["__PYVENV_LAUNCHER__"] = sys.executable
        command = [sys._base_executable, *command[1:]]
    with (root / "launcher.log").open("ab") as log:
        proc = subprocess.Popen([*command, "--headless", "--port", str(port)], env=env,
                                cwd=root, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("阅读器测试服务提前退出")
                try:
                    if request(base + "/health")["library_root_ok"]:
                        break
                except URLError:
                    time.sleep(0.15)
            else:
                raise TimeoutError("等待测试服务超时")
            yield base
        finally:
            stop(proc)


def make_pdf(path, hit):
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as pdf:
        for number in range(1, 9):
            page = pdf.new_page()
            page.insert_text((40, 60), f"Physical page {number}")
            if number == hit:
                page.insert_text((40, 110), "keyantongsample")
        pdf.save(path)


def verify(page, number):
    expect(page.get_by_label("PDF 页码")).to_have_value(str(number))
    target = page.locator(f'.pdfViewer .page[data-page-number="{number}"]')
    expect(target.locator("canvas").first).to_be_in_viewport()
    expect(target.get_by_text(f"Physical page {number}", exact=True)).to_be_attached()


def run(command, root):
    library = root / "旧库"
    (library / "我的笔记").mkdir(parents=True)
    (root / "config.toml").write_text("[paths]\nlibrary_root = " + json.dumps(str(library)), encoding="utf-8")
    name = "同名 %2F#&+ 研究.pdf"
    paths = ["文献PDF/01_甲/" + name, "文献PDF/02_乙/" + name]
    for rel, number in zip(paths, (3, 5)):
        make_pdf(library / rel, number)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge" if sys.platform == "win32" else None)
        page = browser.new_page(viewport={"width": 1080, "height": 720})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        with running(command, root) as base:
            page.goto(base + "/#/all")
            page.locator(".pc-title").first.click()
            verify(page, 1)
            request(base + "/api/pdftext/build", {})
            for _ in range(80):
                if request(base + "/api/pdftext/status")["done"] == 2:
                    break
                time.sleep(0.1)
            ids = []
            for rel, number in zip(paths, (3, 5)):
                page.goto(base + "/#/search?q=keyantongsample")
                target = "#/reader?" + urlencode({"path": rel, "page": number})
                page.locator(f'a[href="{target}"]').click()
                verify(page, number)
                ids.append(urlsplit(page.url).fragment.rsplit("/", 1)[1])
            assert ids[0] != ids[1]
            page.get_by_role("link", name="返回检索结果").click()
            hit = page.locator(".paper-hit").filter(has_text="02_乙")
            hit.click()
            page.locator(".dp-ops").get_by_role("button", name="精读 PDF").click()
            verify(page, 5)
            assert page.url.endswith(ids[1])
            page.get_by_role("link", name="返回检索结果").click()
            hit.get_by_role("button", name="工作台").click()
            page.wait_for_url("**/#/workbench/**")
            expect(page.locator(".paper-hit")).to_have_count(0)
            page.get_by_role("main").get_by_role("button", name="精读 PDF", exact=True).click()
            verify(page, 5)
            assert page.url.endswith(ids[1])
            page.get_by_role("button", name="下一页").click()
            page.get_by_label("PDF 缩放").select_option("1.5")
            page.locator(".reader-viewport").evaluate("el => el.scrollBy(0, 170)")
            verify(page, 6)
            offset = page.locator(".reader-viewport").evaluate("el => el.scrollTop")
            for _ in range(50):
                position = request(base + "/api/reader/" + ids[1])
                if position["page"] == 6 and position["zoom"] == "1.5" and 0 < (position["y"] or 0) < 840:
                    break
                page.wait_for_timeout(60)
            else:
                raise AssertionError(f"未保存翻页、缩放后的页内位置 {position}")
            page.goto("about:blank")

        with running(command, root) as base:
            page.goto(base + "/#/reader/" + ids[1])
            verify(page, 6)
            expect(page.get_by_label("PDF 缩放")).to_have_value("1.5")
            assert abs(page.locator(".reader-viewport").evaluate("el => el.scrollTop") - offset) < 8
            page.goto("about:blank")
            request(base + "/api/refs", {"file": name, "patch": {"title": "旧题录", "citekey": "sample2021"}})
            request(base + "/api/meta", {"file": name, "patch": {"rating": 4}})
            request(base + "/api/note", {"file": name, "text": "共同的旧笔记"})
            renamed = request(base + "/api/rename", {"file": name, "path": paths[1], "to": "改名.pdf"})
            pdf = library / renamed["path"]
            assert pdf.parent == (library / paths[1]).parent and (library / paths[0]).is_file()
            for filename in (name, pdf.name):
                assert (library / "我的笔记" / Path(filename).with_suffix(".md")).read_text(encoding="utf-8") == "共同的旧笔记"
            refs = request(base + "/api/refs")["files"]
            assert refs[name]["citekey"] != refs[pdf.name]["citekey"]
            userdata = json.loads((library / "文献库浏览器/data/userdata.json").read_text(encoding="utf-8"))
            assert userdata["papers"][name]["rating"] == userdata["papers"][pdf.name]["rating"] == 4
            moved = pdf.with_name("手工移动.pdf")
            pdf.rename(moved)
            old = base + "/api/reader/" + ids[1]
            assert request(old)["path"] == moved.relative_to(library).as_posix()
            original = request(old)
            request(old + "/position", {"page": 1, "zoom": "1", "saved_at": 1})
            assert request(old) == original
            with urlopen(Request(old + "/file", headers={"Range": "bytes=0-7"})) as r:
                assert r.status == 206 and r.read().startswith(b"%PDF-")
            shutil.copyfile(library / paths[0], moved)
            changed = request(base + "/api/reader/open?" + urlencode({"path": original["path"]}))
            assert changed["id"] not in ids and changed["page"] == 1
            try:
                request(old)
            except HTTPError as exc:
                assert exc.code == 409
            else:
                raise AssertionError("旧链接指向了另一份文件")
        browser.close()
        assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    args = parser.parse_args()
    command = [str(args.exe.resolve())] if args.exe else [sys.executable, str(DESKTOP / "launcher.py")]
    with tempfile.TemporaryDirectory(prefix="keyantong-reader-") as temp:
        run(command, Path(temp))
    print("PDF 搜索跳页、文本层、缩放、重启续读、同名附件和文件版本检查通过")
