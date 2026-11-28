"""AI 助手 harness、库内文件工具、扫描版梳理兜底的隔离回归测试（不触碰真实文献库）。

运行（desktop/ 目录下，与 build_installer.ps1 同样的方式）：
    $env:PYTHONPATH = <desktop>; .venv-build\\Scripts\\python.exe -X utf8 _build\\test_ai_harness.py

隔离：LITLIB_CONFIG_DIR 指向临时目录，库根是临时假库；LLM（ai.chat）与 Crossref 全部
打桩，只有 OCR 走系统真实引擎——系统没有 OCR 语言包时相关用例跳过。
每个用例自备收件箱文件（setUp 重建夹具），不依赖执行顺序。
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.TemporaryDirectory(prefix="litlib ai harness 测试 ")
_ROOT = Path(_TMP.name)
_LIB = _ROOT / "库"
_FIX = _ROOT / "fixtures"
_CFG = _ROOT / "用户配置"
for d in (_LIB / "文献PDF", _LIB / "我的笔记", _FIX, _CFG):
    d.mkdir(parents=True)
(_CFG / "config.toml").write_text(
    '[paths]\nlibrary_root = %s\n[server]\nport = 8791\n[ai]\n'
    'base_url = "https://example.invalid/v1"\nmodel = "fake-model"\napi_key = "test-key"\n'
    % json.dumps(str(_LIB), ensure_ascii=False), encoding="utf-8")
os.environ["LITLIB_CONFIG_DIR"] = str(_CFG)

import fitz  # noqa: E402
from backend import config  # noqa: E402
from backend.domain import ai, aichat, ailib, inbox, pdfocr, pdftext, refs  # noqa: E402

_MASTER = "已下载文献总索引.md"
_BRIEF = "内容简介.md"
_EN_TEXT = (
    "Physics of Shock Waves and High-Temperature Hydrodynamic Phenomena\n\n"
    "Ya. B. Zel'dovich and Yu. P. Raizer\n\n"
    "ABSTRACT: Line-imaging VISAR traces the side rarefaction wave propagating "
    "from the free surface of a laser-driven shock target. The sound velocity of "
    "shocked quartz is measured continuously along the Hugoniot from 0.25 to 1.45 TPa. "
    "The shock front structure and the release path are discussed in detail.\n\n") * 3
_ZH_TEXT = "激波物理与高温流体动力学现象 第一卷\n\n摘要：本书系统讲述激波与高温流体动力学，" \
           "包括一维气体流动、强爆炸、激波结构、粘性与热传导等。\n\n"


def _inbox() -> Path:
    return _LIB / "_文献收件箱"


def _text_pdf(path: Path, body: str, pages=4, font="helv", title=""):
    with fitz.open() as doc:
        for _ in range(pages):
            doc.new_page().insert_textbox(fitz.Rect(50, 60, 545, 780), body, fontsize=12, fontname=font)
        if title:
            doc.set_metadata({**doc.metadata, "title": title})
        doc.save(str(path))


def _scan_pdf(path: Path, source: Path, n=1):
    """把文本 PDF 的第 1 页渲染成图再装回新 PDF——没有文本层的扫描件。"""
    with fitz.open(str(source)) as src:
        png = src[0].get_pixmap(dpi=150).tobytes("png")
    with fitz.open() as doc:
        for _ in range(n):
            page = doc.new_page()
            page.insert_image(page.rect, stream=png)
        doc.save(str(path))


def _clear_inbox():
    """清空收件箱（条目＋盘上内容，含子文件夹与隐藏项）。"""
    for e in inbox.list_entries():
        inbox.remove(e["id"], delete_file=True)
    for p in list(_inbox().iterdir()):
        if p.name == "_索引.json":
            continue
        shutil.rmtree(p) if p.is_dir() else p.unlink()


def _put(name, src=None, sub=""):
    """把一个夹具 PDF 放进收件箱（sub=相对收件箱的子文件夹）；src 省略时写一段不是 PDF 的
    字节（测损坏文件）。顶层文件会被对账登记，返回其条目 id。"""
    fp = _inbox() / sub / name
    fp.parent.mkdir(parents=True, exist_ok=True)
    if src is not None:
        shutil.copy2(src, fp)
    else:
        fp.write_bytes(b"%PDF-1.4 this is not a real pdf")
    inbox.sync_from_folder()
    if not sub:
        return next(e["id"] for e in inbox.list_entries() if e["file"] == name)
    return None


def _reset_inbox_fixture():
    """收件箱基线：3 个顶层 PDF＋子文件夹里 1 个＋压缩包与系统垃圾；顺带清掉 AI 移动日志。"""
    _clear_inbox()
    log = config.data_dir() / "ai_backup" / "_moves.jsonl"
    if log.is_file():
        log.unlink()          # 撤销是「撤最近一次 AI 移动」——日志跨用例共用，先清空才测得准
    for n in ("paper_text.pdf", "scan_en.pdf", "scan_zh.pdf"):
        _put(n, _FIX / n)
    _put("Zh-Vol1.pdf", _FIX / "zh_text.pdf", sub="book")
    (_inbox() / "junk.zip").write_bytes(b"PK\x03\x04junk")
    (_inbox() / "__MACOSX").mkdir()
    (_inbox() / "__MACOSX" / "._book.pdf").write_bytes(b"junk")
    (_inbox() / ".hidden").mkdir()
    (_inbox() / ".hidden" / "x.pdf").write_bytes(b"junk")


def _mk_fixtures():
    topics = {"00_声速": ("动态压缩下的声速测量专题", "以声速测量为主要内容的文献归此"),
              "01_冲击波方法": ("冲击波与爆轰波理论方法专题", "以冲击波物理为主要内容的文献归此")}
    for t, (pos, crit) in topics.items():
        d = _LIB / "文献PDF" / t
        d.mkdir(parents=True)
        (d / _BRIEF).write_text(
            "# %s 文件夹简介\n\n> **定位**：%s。\n> **收录判据**：%s。\n> **与相近主题分界**：略。\n" % (t, pos, crit),
            encoding="utf-8")
    (_LIB / _MASTER).write_text("\n".join([
        "# 已下载文献总索引", "", "## 库结构", "", "- 略", "", "## 主题编号体系", "",
        "| 编号 | 主题 | 典型内容 |", "|---|---|---|",
        "| 00 | 00_声速 | 动态压缩声速实验 |", "| 01 | 01_冲击波方法 | 冲击波理论 |", "",
        "## 文献清单（详见各文件夹 内容简介.md）", "", "### 00_声速", "", "| 文件 | 出处 |", "|---|---|", "",
        "### 01_冲击波方法", "", "| 文件 | 出处 |", "|---|---|", "",
        "## 不纳入重命名整理的位置", "", "- 略", "", "## 更新日志", "", "- 测试库。", ""]), encoding="utf-8")
    app = _LIB / "文献库浏览器"
    (app / "data").mkdir(parents=True, exist_ok=True)   # 导入 backend 时可能已建好（desktop_data_dir）
    (app / "app_sentinel.py").write_text("x = 1\n", encoding="utf-8")
    (app / "data" / "userdata.json").write_text("{}", encoding="utf-8")
    _text_pdf(_FIX / "paper_text.pdf", _EN_TEXT, pages=4, title="Sound velocity of shocked quartz")
    _text_pdf(_FIX / "zh_text.pdf", _ZH_TEXT, pages=2, font="china-s", title="激波物理 第一卷")
    _scan_pdf(_FIX / "scan_en.pdf", _FIX / "paper_text.pdf")
    _scan_pdf(_FIX / "scan_zh.pdf", _FIX / "zh_text.pdf")
    _scan_pdf(_FIX / "scan_long.pdf", _FIX / "paper_text.pdf", n=35)
    _inbox().mkdir()
    _reset_inbox_fixture()


_mk_fixtures()

# ---- LLM 打桩：梳理管线按提示词内容给固定决策；对话回合按脚本逐次弹出 ----
_SCRIPT: list = []          # 对话回合脚本：每项是 str 或「返回 str 的可调用」
_SEEN: list = []            # 每次对话回合 LLM 调用收到的完整 messages（断言历史是怎么渲染的）
_DIGEST_SLEEP = [0.0]       # 梳理批次里写详解的人为耗时（让批次晚于发起回合结束，测唤醒）


def _classify(text: str) -> dict:
    return {"topic": "01_冲击波方法" if "shock" in text.lower() else "00_声速",
            "suggest_new_topic": "", "pdf_name": "测试 2020 - 样本",
            "digest_name": "测试_2020_归类样本详解", "reason": "测试归类理由",
            "index_row": 'Test Author, "Sample Title", J. Test 1, 2 (2020)'}


def _fake_chat(messages, **_kw):
    text = "\n".join(str(m.get("content") or "") for m in messages)
    if "为下面这篇文献确定归类主题" in text:
        return json.dumps(_classify(text), ensure_ascii=False)
    if "为下面文献撰写详解 md 与内容简介节" in text:
        time.sleep(_DIGEST_SLEEP[0])
        return ("# 测试 2020 — 样本详解\n\n" + "这是测试正文，讲述激波与声速。" * 200
                + "\n\n===CONTENT_BRIEF===\n## 样本.pdf\n**引用**: 略\n**简介**: 略\n**关联**: 略\n"
                  "**配套详解**: [x](x)\n")
    if not _SCRIPT:
        raise AssertionError("LLM 脚本已用尽，最后一段上下文：\n" + text[-500:])
    _SEEN.append([dict(m) for m in messages])
    step = _SCRIPT.pop(0)
    return step() if callable(step) else step


def _call(tool, **args):
    return json.dumps({"tool": tool, "args": args, "say": "测试调用 " + tool}, ensure_ascii=False)


def _reply(text):
    return json.dumps({"reply": text}, ensure_ascii=False)


def _reset_chat(full_access=True):
    with aichat._lock:
        aichat._state.update(sessions=[], active="", running=False, pending=None, turn_error="",
                             compacting=False, stop=False, activity="", full_access=full_access)
    _SCRIPT.clear()
    _SEEN.clear()


def _msgs():
    with aichat._lock:
        return [dict(m) for m in aichat._active_session()["messages"]]


def _wait_idle(pred=None, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not aichat._state["running"] and not ai.sort_status()["running"] and (pred is None or pred()):
            return
        time.sleep(0.1)
    raise AssertionError("等待空闲超时；消息尾部：%s" % [m.get("content") or m.get("result") for m in _msgs()[-3:]])


def _said(text):
    """当前会话是否已有这句最终回复。"""
    return any(m.get("role") == "assistant" and not m.get("note") and m.get("content") == text for m in _msgs())


def _seed_past(**msg):
    """往当前会话放一条带指定 ts 的"过去"消息（_append_to 会把 ts 覆盖成现在）。锁内调用。"""
    aichat._active_session()["messages"].append(msg)


def _restore_builtin_macro():
    """把内置「整理收件箱」的提示词写回出厂版——有的用例会把它改成自定义文案，别串到后面。"""
    aichat._save_macros([{"id": "m-sort-inbox", "name": "整理收件箱", "prompt": aichat._SORT_MACRO_PROMPT,
                          "builtin": True, "created": "x", "updated": "x"}])


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = [mock.patch.object(ai, "chat", side_effect=_fake_chat),
                       mock.patch.object(refs, "crossref", side_effect=RuntimeError("测试环境离线"))]
        for p in cls.patches:
            p.start()

    @classmethod
    def tearDownClass(cls):
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        _reset_chat()
        _DIGEST_SLEEP[0] = 0.0
        self.lib = config.library_root()


# ================================================================ 库内文件工具

class FileToolsTests(_Base):
    def setUp(self):
        super().setUp()
        _reset_inbox_fixture()

    def test_01_resolve_guardrails(self):
        lib = str(self.lib)
        bad = ["../x.md", "/etc/passwd", "C:/Windows/win.ini", lib + "/文献PDF/x.md", "文献PDF/../文献PDF/x.md",
               ".git/config", "文献PDF/.隐藏/x.md", "文献PDF/__pycache__/x.pyc", "%2E%2E/x"]
        for b in bad:
            with self.subTest(bad=b), self.assertRaises(ValueError):
                ailib._resolve(b)
        self.assertEqual(ailib._resolve("文献PDF/00_声速")[1], ["文献PDF", "00_声速"])
        self.assertEqual(ailib._resolve("文献PDF\\00_声速")[1], ["文献PDF", "00_声速"])   # 反斜杠也认
        self.assertEqual(ailib._resolve("")[1], [])

    def test_02_write_zones_and_backup(self):
        with self.assertRaisesRegex(ValueError, "只读"):
            ailib.write_file("文献库浏览器/app_sentinel.py", "x = 1")
        with self.assertRaisesRegex(ValueError, "只读"):
            ailib.write_file("文献库浏览器/data/userdata.json", "{}")
        with self.assertRaisesRegex(ValueError, "收件箱索引"):
            ailib.write_file("_文献收件箱/_索引.json", "[]")
        with self.assertRaisesRegex(ValueError, "文本类"):
            ailib.write_file("文献PDF/00_声速/evil.py", "print(1)")
        with self.assertRaisesRegex(ValueError, "文本类"):
            ailib.write_file("文献PDF/00_声速/x.pdf", "not a pdf")
        with self.assertRaisesRegex(ValueError, "系统目录"):
            ailib.write_file("_文献回收站/x.md", "x")
        with self.assertRaisesRegex(ValueError, "文本类"):
            ailib.edit_file("_文献收件箱/paper_text.pdf", "%PDF", "x")     # 二进制不碰
        with self.assertRaises(ValueError):
            ailib.write_file("文献PDF/00_声速/空.md", "   ")
        rel = "文献PDF/00_声速/AI笔记.md"
        self.assertIn("已新建", ailib.write_file(rel, "第一版"))
        out = ""
        for i in range(7):
            out = ailib.write_file(rel, "第%d版" % (i + 2))
        self.assertIn("已备份到", out)
        self.assertEqual(Path(ailib._resolve(rel)[0]).read_text(encoding="utf-8"), "第8版")
        baks = list((config.data_dir() / "ai_backup" / "files" / "文献PDF" / "00_声速").glob("AI笔记.md.*.bak"))
        self.assertEqual(len(baks), ailib._KEEP_BACKUPS)          # 每文件只留 5 份
        self.assertIn("第7版", sorted(baks)[-1].read_text(encoding="utf-8"))   # 最新一份备份是上一版
        with self.assertRaisesRegex(ValueError, "上级文件夹不存在"):
            ailib.write_file("文献PDF/不存在的主题/x.md", "x")
        self.assertIn("entries", ailib.read_file("_文献收件箱/_索引.json"))   # 索引可读、不可写

    def test_03_edit_file(self):
        rel = "文献PDF/00_声速/" + _BRIEF
        self.assertIn("已修改", ailib.edit_file(
            rel, "> **定位**：动态压缩下的声速测量专题。", "> **定位**：动态压缩声速（已改）。"))
        self.assertIn("已改", ailib.read_file(rel))
        self.assertNotIn("动态压缩下的声速测量专题", ailib.read_file(rel))
        with self.assertRaisesRegex(ValueError, "不唯一"):
            ailib.edit_file(rel, "> **", "x")
        with self.assertRaisesRegex(ValueError, "未找到"):
            ailib.edit_file(rel, "根本不存在的句子", "x")
        self.assertIn("全部", ailib.edit_file(rel, "> **", ">> **", replace_all=True))
        with self.assertRaises(ValueError):
            ailib.edit_file("文献库浏览器/app_sentinel.py", "x = 1", "x = 2")
        self.assertEqual(Path(ailib._resolve("文献库浏览器/app_sentinel.py")[0]).read_text(encoding="utf-8"), "x = 1\n")

    def test_04_list_and_read(self):
        out = ailib.list_dir("_文献收件箱", recursive=True)
        for want in ("book/Zh-Vol1.pdf", "junk.zip", "paper_text.pdf"):
            self.assertIn(want, out)
        for hidden in ("__MACOSX", ".hidden", "._book.pdf"):
            self.assertNotIn(hidden, out)                       # 隐藏项/系统垃圾不对 AI 可见
        flat = ailib.list_dir("_文献收件箱")
        self.assertIn("scan_en.pdf", flat)
        self.assertIn("📁", flat)
        self.assertNotIn("Zh-Vol1.pdf", flat)                      # 不递归
        root = ailib.list_dir("")
        self.assertIn("文献PDF/", root)
        self.assertNotIn("文献库浏览器", root)                      # 应用目录不列
        self.assertNotIn("_文献回收站", root)
        small = ailib.list_dir("", limit=1)
        self.assertIn("仅列前 1 项", small)
        r = ailib.read_file(_MASTER, offset=1, limit=3)
        self.assertEqual(len(r.split("\n")), 4)                    # 表头 1 行＋正文 3 行
        n = len((self.lib / _MASTER).read_text(encoding="utf-8").splitlines())
        self.assertIn("共 %d 行" % n, r)
        with self.assertRaisesRegex(ValueError, "read_pdf"):
            ailib.read_file("_文献收件箱/scan_en.pdf")
        self.assertIn("超出范围", ailib.read_file(_MASTER, offset=9999))
        with self.assertRaises(ValueError):
            ailib.read_file(".hidden/x")

    def test_05_move_rules_and_inbox_cleanup(self):
        ib = _inbox()
        ailib.move_path("_文献收件箱/book/Zh-Vol1.pdf", "_文献收件箱/")
        self.assertTrue((ib / "Zh-Vol1.pdf").is_file())
        self.assertFalse((ib / "book" / "Zh-Vol1.pdf").exists())
        shutil.copy2(_FIX / "zh_text.pdf", ib / "book" / "Zh-Vol1.pdf")
        with self.assertRaisesRegex(ValueError, "已存在"):
            ailib.move_path("_文献收件箱/book/Zh-Vol1.pdf", "_文献收件箱/")
        ailib.move_path("_文献收件箱/book/Zh-Vol1.pdf", "_文献收件箱/Zh-Vol2.pdf")   # 移动并改名
        self.assertTrue((ib / "Zh-Vol2.pdf").is_file())
        for src in ("文献PDF", "我的笔记", _MASTER, "文献库浏览器/app_sentinel.py",
                    "_文献回收站/_索引.json", "_文献收件箱", "不存在的文件.pdf"):
            with self.subTest(src=src), self.assertRaises(ValueError):
                ailib.move_path(src, "_文献收件箱/x")
        with self.assertRaises(ValueError):
            ailib.move_path("_文献收件箱/junk.zip", "文献库浏览器/junk.zip")
        with self.assertRaises(ValueError):
            ailib.move_path("_文献收件箱/junk.zip", "_文献回收站/junk.zip")
        with self.assertRaisesRegex(ValueError, "上级文件夹不存在"):
            ailib.move_path("_文献收件箱/junk.zip", "不存在的目录/junk.zip")
        (self.lib / "文献PDF" / "09_待改名").mkdir()
        ailib.move_path("文献PDF/09_待改名", "文献PDF/09_已改名")          # 主题改名允许
        self.assertTrue((self.lib / "文献PDF" / "09_已改名").is_dir())
        with self.assertRaisesRegex(ValueError, "只能在 文献PDF/"):
            ailib.move_path("文献PDF/09_已改名", "我的笔记/09_已改名")      # 主题不能整体挪走
        ailib.make_dir("文献PDF/09_已改名/inner")
        with self.assertRaisesRegex(ValueError, "只能在 文献PDF/"):
            ailib.move_path("文献PDF/09_已改名", "文献PDF/09_已改名/inner/x")   # 主题文件夹不能挪走（含挪进自己内部）
        with self.assertRaisesRegex(ValueError, "自己内部"):
            ailib.move_path("_文献收件箱/book", "_文献收件箱/book/inner")         # 普通文件夹不能移进自己内部
        # 收件箱顶层 PDF 被移走 → 条目同步核销
        inbox.sync_from_folder()
        self.assertTrue(any(e["file"] == "Zh-Vol1.pdf" for e in inbox.list_entries()))
        ailib.move_path("_文献收件箱/Zh-Vol1.pdf", "文献PDF/00_声速/")
        self.assertFalse(any(e["file"] == "Zh-Vol1.pdf" for e in inbox.list_entries()))
        self.assertTrue((self.lib / "文献PDF" / "00_声速" / "Zh-Vol1.pdf").is_file())
        log = (config.data_dir() / "ai_backup" / "_moves.jsonl").read_text(encoding="utf-8")
        self.assertIn('"src": "_文献收件箱/Zh-Vol1.pdf"', log)             # 移动留痕
        self.assertIn('"dst": "文献PDF/00_声速/Zh-Vol1.pdf"', log)

    def test_06_trash_and_undo(self):
        ib = _inbox()
        self.assertIn("已移入回收站", ailib.trash_path("_文献收件箱/junk.zip"))
        self.assertFalse((ib / "junk.zip").exists())
        gone = list((self.lib / "_文献回收站" / "AI移入").glob("*_junk.zip"))
        self.assertEqual(len(gone), 1)
        out = ailib.undo_moves(1)
        self.assertIn("已撤销 1 项", out)
        self.assertTrue((ib / "junk.zip").exists())
        self.assertFalse(gone[0].exists())
        self.assertIn("没有可撤销", ailib.undo_moves(1))         # 撤销过的不能再撤一遍
        for bad in ("文献PDF", "我的笔记", "_文献回收站/AI移入/whatever", "_文献收件箱"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ailib.trash_path(bad)
        ailib.trash_path("_文献收件箱/book")                      # 文件夹整体回收
        self.assertFalse((ib / "book").exists())
        self.assertTrue(any(p.is_dir() and p.name.endswith("_book") for p in (self.lib / "_文献回收站" / "AI移入").iterdir()))
        ailib.undo_moves(2)                                        # 连同刚才的 junk.zip 一起撤销
        self.assertTrue((ib / "junk.zip").exists())
        self.assertTrue((ib / "book" / "Zh-Vol1.pdf").is_file())
        # 回收后也能直接用 move_path 从 _文献回收站/AI移入/ 移回（＝手工撤销）
        ailib.trash_path("_文献收件箱/junk.zip")
        restored = next((self.lib / "_文献回收站" / "AI移入").glob("*_junk.zip"))
        ailib.move_path(str(restored.relative_to(self.lib)).replace("\\", "/"), "_文献收件箱/junk.zip")
        self.assertTrue((ib / "junk.zip").exists())
        self.assertFalse(restored.exists())

    def test_07_create_topic_registers_index(self):
        out = ailib.create_topic("02_专著教材")
        self.assertIn("已新建主题", out)
        self.assertIn("总索引", out)
        self.assertTrue((self.lib / "文献PDF" / "02_专著教材" / _BRIEF).is_file())
        idx = (self.lib / _MASTER).read_text(encoding="utf-8")
        self.assertEqual(idx.count("| 02 | 02_专著教材 |"), 1)
        a, b, c = idx.index("### 01_冲击波方法"), idx.index("### 02_专著教材"), idx.index("## 不纳入重命名整理的位置")
        self.assertLess(a, b)
        self.assertLess(b, c)                                    # 小节落在文献清单末尾、下一个二级标题之前
        num_sec = idx.split("## 主题编号体系")[1].split("## 文献清单")[0]
        numbered = [ln for ln in idx.splitlines() if ln.startswith("| 0") or ln.startswith("| —")]
        self.assertTrue(all(ln in num_sec.splitlines() for ln in numbered))   # 编号行只落在编号体系表里
        self.assertEqual((self.lib / "文献PDF" / "02_专著教材" / _BRIEF).read_text(encoding="utf-8").count("\n> **"), 3)
        with self.assertRaises(ValueError):
            ailib.create_topic("02_专著教材")
        for bad in ("../x", "a/b", "CON", "x.", "", "文件夹:名"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ailib.create_topic(bad)
        with self.assertRaises(ValueError):
            ailib.make_dir("文献库浏览器/data/ai")
        self.assertIn("已新建文件夹", ailib.make_dir("文献PDF/00_声速/子目录/再一层"))
        with self.assertRaises(ValueError):
            ailib.make_dir("文献PDF/00_声速/子目录/再一层")
        self.assertIn("待补", out)

    def test_08_append_and_duplicate_heading_guard(self):
        brief = "文献PDF/00_声速/" + _BRIEF
        raw = lambda: Path(ailib._resolve(brief)[0]).read_text(encoding="utf-8")   # 原始内容（read_file 带行数表头）
        before = raw()
        section = "##新书 2020 - 测试样本.pdf\n**引用**: 略\n**简介**: 新加的一节。\n"
        self.assertIn("追加", ailib.append_file(brief, section))
        after = raw()
        self.assertTrue(after.startswith(before.rstrip()))          # 原内容原样在前
        self.assertTrue(after.endswith(section.strip() + "\n"))     # 新节在末尾
        with self.assertRaisesRegex(ValueError, "已经存在"):        # 同一节不能加两遍
            ailib.append_file(brief, section)
        self.assertIn("已新建文件并写入", ailib.append_file("文献PDF/00_声速/新笔记.md", "第一行"))
        self.assertEqual(Path(ailib._resolve("文献PDF/00_声速/新笔记.md")[0]).read_text(encoding="utf-8"), "第一行\n")
        with self.assertRaises(ValueError):
            ailib.append_file("文献库浏览器/data/userdata.json", "x")
        # 复现真模型实测的失误（2026-11-24）：往中间插新节时，把紧邻其上的条目标题行也复制进了 new
        heads = [ln for ln in after.splitlines() if ln.startswith("##")]
        a_head = heads[-1]
        bad_new = "## 插队 2022.pdf\n**引用**: x\n\n" + a_head + "\n**引用**: 略\n**简介**: 新加的一节。"
        with self.assertRaisesRegex(ValueError, "重复了文件中已有的标题行"):
            ailib.edit_file(brief, "**简介**: 新加的一节。", bad_new)
        self.assertEqual(raw(), after)                            # 被拒的修改不落盘
        # 正确写法放行：old 从该条目标题行开始，new = 新节全文＋原标题行原样
        self.assertIn("已修改", ailib.edit_file(brief, a_head, "## 插队 2022.pdf\n**引用**: x\n\n" + a_head))
        lines = raw().splitlines()
        heads2 = [ln for ln in lines if ln.startswith("##")]
        self.assertEqual(len(heads2), len(heads) + 1)
        self.assertEqual(len(set(heads2)), len(heads2))            # 没有重复标题
        self.assertLess(lines.index("## 插队 2022.pdf"), lines.index(a_head))
        self.assertIn("新加的一节", raw())                           # 原条目内容仍在


# ================================================================ OCR

class OcrTests(_Base):
    def setUp(self):
        super().setUp()
        _reset_inbox_fixture()

    def test_languages_and_pages(self):
        langs = pdfocr.languages()
        if not langs:
            self.skipTest("系统没有可用的 OCR 语言包")
        got = pdfocr.ocr_pages(str(_FIX / "scan_en.pdf"), [0])
        self.assertTrue(any("shock" in t.lower() for t in got.values()), got)
        self.assertEqual(list(got), [0])
        if any(l.lower().startswith("zh") for l in langs):
            got = pdfocr.ocr_pages(str(_FIX / "scan_zh.pdf"), [0])
            self.assertTrue(any("激波" in t for t in got.values()), got)
            self.assertNotRegex(" ".join(got.values()), r"[\u4e00-\u9fff] [\u4e00-\u9fff]")   # 汉字间空格已压掉
        self.assertEqual(pdfocr.ocr_pages(str(_FIX / "scan_en.pdf"), []), {})
        self.assertEqual(pdfocr.ocr_pages(str(_ROOT / "不存在.pdf"), [0]), {})
        self.assertEqual(pdfocr.ocr_pages(str(_inbox() / "junk.zip"), [0]), {})   # 不是 PDF 也只是返回空

    def test_read_pdf_tool_uses_ocr(self):
        if not pdfocr.languages():
            self.skipTest("系统没有可用的 OCR 语言包")
        rel = "_文献收件箱/scan_en.pdf"
        full = str(_inbox() / "scan_en.pdf")
        cp = pdftext._confine(pdftext._cache_path(rel), pdftext.CACHE_DIR)
        if os.path.isfile(cp):                                   # 此前别的用例可能已为同名同修改时间的文件
            os.remove(cp)                                        # 做过 OCR——先清缓存，测的是「现场识别」这条路
        with mock.patch.object(pdfocr, "ocr_pages", wraps=pdfocr.ocr_pages) as m:
            out = aichat._t_read_pdf(rel, pages=1)
        self.assertEqual(m.call_count, 1)                        # 没文本层 → 现场识别这一页
        self.assertIn("OCR", out)
        self.assertIn("共 1 页", out)
        self.assertRegex(out.lower(), r"shock")
        self.assertEqual(pdftext.ocr_marks(rel), {0})            # 缓存里记下「这一页是 OCR 补的」
        again = aichat._t_read_pdf(rel, pages=1)
        self.assertEqual(again, out)                             # 再读走缓存、结果一致，仍如实标注来源
        self.assertIn("OCR", again)
        out = aichat._t_read_pdf("_文献收件箱/paper_text.pdf", start=2, pages=1)
        self.assertIn("现读第 2–2 页", out)
        self.assertIn("共 4 页", out)
        self.assertNotIn("OCR", out)                             # 原生文本层不标 OCR
        with self.assertRaises(ValueError):
            aichat._t_read_pdf("_文献收件箱/paper_text.pdf", start=99)
        with self.assertRaises(ValueError):
            aichat._t_read_pdf("_文献收件箱/junk.zip")
        self.assertEqual(aichat._t_read_pdf(rel, pages=5), again)   # pages 超过总页数：只读到末页，结果一致
        pages = pdftext.load_cached("_文献收件箱/scan_en.pdf", str(_inbox() / "scan_en.pdf"))
        self.assertTrue(pages and "shock" in " ".join(pages).lower())      # OCR 结果已并入全文缓存
        hits, _unc = pdftext.search("shock waves")                        # 并入后全文检索也能命中扫描件
        self.assertIn("_文献收件箱/scan_en.pdf", [r["path"] for r in hits], hits)


# ================================================================ 梳理管线（扫描版兜底 / hints / 完成回调）

class SortPipelineTests(_Base):
    def _run(self, eids, depth="full", hints=None, light=None):
        got = []
        ai.start_sort(eids, depth, hints=hints, light_ids=light,
                      notify=lambda st, sid: got.append((st, sid)), sid="s-test")
        t0 = time.time()
        while ai.sort_status()["running"] and time.time() - t0 < 120:
            time.sleep(0.1)
        st = ai.sort_status()
        self.assertFalse(st["running"])
        return st, got

    def test_move_locked_keeps_draft_and_retry_skips_llm(self):
        """归档彻底失败（连复制都不行）：详解落草稿；重试只挪文件，不再调模型。"""
        eid = _put("p_lock.pdf", _FIX / "paper_text.pdf")
        with mock.patch.object(ai, "_archive_pdf", side_effect=ValueError("PDF 正被其它程序占用")):
            st, _ = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertFalse(job["ok"])
        self.assertIn("占用", job["error"])
        self.assertEqual(job["topic"], "01_冲击波方法")          # 决策已回填到卡片
        drafts = list(ai._draft_dir().glob("*.json"))
        self.assertEqual(len(drafts), 1)
        with mock.patch.object(ai, "chat", side_effect=AssertionError("命中草稿后不应再调模型")):
            st2, _ = self._run([eid], "full")
        job2 = st2["jobs"][0]
        self.assertTrue(job2["ok"], job2.get("error"))
        self.assertTrue(any("复用上次草稿" in n for n in job2["notes"]))
        self.assertTrue((self.lib / "文献PDF" / job2["topic"] / job2["pdf_name"]).is_file())
        self.assertEqual(list(ai._draft_dir().glob("*.json")), [])

    def test_locked_pdf_archived_by_copy_then_source_pending(self):
        """只读占用（WPS 预览）：复制归档成功，源文件残留记入 pending_unlink，不再重复收件。"""
        eid = _put("p_copy.pdf", _FIX / "paper_text.pdf")
        with mock.patch.object(ai, "_move_retry", side_effect=ValueError("占用")), \
                mock.patch.object(ai.os, "remove", side_effect=PermissionError("locked")):
            st, _ = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["archive"], "copy")
        self.assertTrue(any("复制归档" in n for n in job["notes"]))
        self.assertTrue((_inbox() / "p_copy.pdf").exists())          # 源文件删不掉
        doc = json.loads((_inbox() / "_索引.json").read_text(encoding="utf-8"))
        self.assertIn("p_copy.pdf", [x["file"] for x in doc.get("pending_unlink") or []])
        # 解锁后的第一次对账：既不重复收件，也顺手把残留源文件删掉
        self.assertEqual(inbox.sync_from_folder(), 0)
        self.assertFalse((_inbox() / "p_copy.pdf").exists())
        self.assertEqual(inbox.pending_unlinks(), [])

    def test_text_paper_full_sort(self):
        eid = _put("p_text.pdf", _FIX / "paper_text.pdf")
        st, got = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["source"], "text")
        self.assertEqual(job["topic"], "01_冲击波方法")
        d = self.lib / "文献PDF" / "01_冲击波方法"
        self.assertTrue((d / job["pdf_name"]).is_file())
        self.assertTrue((d / job["digest_name"]).is_file())
        self.assertGreater(job["detail_chars"], 1000)
        self.assertFalse((_inbox() / "p_text.pdf").exists())
        self.assertFalse(any(e["id"] == eid for e in inbox.list_entries()))
        idx = (self.lib / _MASTER).read_text(encoding="utf-8")
        self.assertIn(job["pdf_name"], idx)
        self.assertIn(job["digest_name"], idx)
        self.assertIn("## " + job["pdf_name"], (d / _BRIEF).read_text(encoding="utf-8"))
        self.assertRegex(idx.split("## 更新日志")[-1], r"AI 梳理·完整.*入库 1/1 篇")
        self.assertTrue(job["brief"])
        status = aichat._t_sort_status()                           # 结果里写明梳理器已登记了什么
        self.assertIn("梳理器已自动完成", status)
        self.assertIn("总索引 PDF 行＋详解行", status)
        self.assertIn("内容简介已加一节", status)
        self.assertIn("不要重复登记", status)
        self.assertEqual(len(got), 1)                           # 批次结束回调恰一次，且带着发起会话 id
        self.assertEqual((got[0][0]["total"], got[0][1]), (1, "s-test"))
        self.assertTrue(got[0][0]["jobs"][0]["ok"])

    def test_light_with_hints(self):
        eid = _put("p_light.pdf", _FIX / "paper_text.pdf")
        brief = self.lib / "文献PDF" / "00_声速" / _BRIEF
        before = brief.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "不存在"):       # hints 里有不存在的条目 → 整批拒绝启动
            ai.start_sort([eid], "light", hints={eid: "00_声速", "不存在的": "01_冲击波方法"})
        self.assertFalse(ai.sort_status()["running"])
        st, _ = self._run([eid], "light", hints={eid: "00_声速"})
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["topic"], "00_声速")                # hint 精确命中 → 压过归类 LLM 的自行判断
        self.assertEqual(job["detail_chars"], 0)                 # 轻量模式不写详解
        self.assertEqual(job["digest_name"], "")
        self.assertFalse(job["brief"])                             # 轻量：没加简介节，汇报里要如实说
        self.assertIn("内容简介未加节（简介待补）", aichat._t_sort_status())
        self.assertEqual(brief.read_text(encoding="utf-8"), before)   # 轻量模式不动内容简介
        self.assertEqual(ai._match_topic("01_冲击波方法", ["00_声速", "01_冲击波方法"], "不存在的主题"),
                         "01_冲击波方法")                        # hint 不命中时仍用 LLM 的选择
        self.assertEqual(ai._match_topic("随便写的", ["00_声速"], "03_没有"), "_待分类")
        self.assertEqual(ai._match_topic("随便写的", ["00_声速"], "00_声"), "00_声速")   # hint 前缀模糊也认

    def test_scanned_meta_fallback_when_no_ocr(self):
        eid = _put("p_meta.pdf", _FIX / "scan_en.pdf")
        with mock.patch.object(pdfocr, "ocr_pages", return_value={}):
            st, _ = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["source"], "meta")
        self.assertEqual(job["detail_chars"], 0)                 # 没通读就不写详解
        self.assertEqual(job["digest_name"], "")
        brief = (self.lib / "文献PDF" / job["topic"] / _BRIEF).read_text(encoding="utf-8")
        self.assertIn("未通读", brief)
        self.assertNotIn("配套详解", brief.split("## " + job["pdf_name"])[-1])
        self.assertFalse((_inbox() / "p_meta.pdf").exists())
        self.assertTrue(any("仅凭题录" in n for n in job["notes"]))

    def test_long_scan_is_partial_and_gets_no_digest(self):
        eid = _put("p_long.pdf", _FIX / "scan_long.pdf")
        fake = {i: "Shock wave physics page %d. " % i * 30 for i in range(14)}
        with mock.patch.object(pdfocr, "ocr_pages", return_value=fake) as m:
            st, _ = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["source"], "ocr")
        self.assertTrue(job["partial"])
        self.assertEqual(job["detail_chars"], 0)
        self.assertEqual(len(m.call_args[0][1]), 10)             # 长文档只认开头 8 页＋中间、末页
        self.assertEqual(m.call_args[0][1][:1] + m.call_args[0][1][-2:], [0, 17, 34])
        brief = (self.lib / "文献PDF" / job["topic"] / _BRIEF).read_text(encoding="utf-8")
        self.assertIn("OCR 识别，未写详解", brief)
        self.assertTrue((self.lib / "文献PDF" / job["topic"] / job["pdf_name"]).is_file())
        self.assertFalse((_inbox() / "p_long.pdf").exists())
        self.assertTrue(any("未通读" in n for n in job["notes"]))

    def test_short_scan_real_ocr(self):
        if not pdfocr.languages():
            self.skipTest("系统没有可用的 OCR 语言包")
        eid = _put("p_ocr.pdf", _FIX / "scan_zh.pdf")
        st, _ = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["source"], "ocr")
        self.assertFalse(job.get("partial"))
        self.assertTrue(any("OCR" in n for n in job["notes"]))
        self.assertIn("OCR 识别，未写详解", (self.lib / "文献PDF" / job["topic"] / _BRIEF).read_text(encoding="utf-8"))

    def test_ocr_with_enough_text_writes_digest(self):
        eid = _put("p_ocrbig.pdf", _FIX / "scan_en.pdf")
        fake = {i: "Shock wave physics content page %d. " % i * 60 for i in range(3)}    # ≥6000 字符、整本识别
        with mock.patch.object(pdfocr, "ocr_pages", return_value=fake):
            st, _ = self._run([eid], "full")
        job = st["jobs"][0]
        self.assertTrue(job["ok"], job.get("error"))
        self.assertEqual(job["source"], "ocr")
        self.assertGreater(job["detail_chars"], 0)               # 文本量够、又整本识别了 → 照常写详解
        self.assertTrue((self.lib / "文献PDF" / job["topic"] / job["digest_name"]).is_file())

    def test_mixed_depth_in_one_batch(self):
        a = _put("m_full.pdf", _FIX / "paper_text.pdf")
        b = _put("m_light.pdf", _FIX / "paper_text.pdf")
        with self.assertRaisesRegex(ValueError, "不在本批"):
            ai.start_sort([a], "full", light_ids=[b])           # light_ids 必须属于本批
        self.assertFalse(ai.sort_status()["running"])
        st, _ = self._run([a, b], "full", light=[b])            # 论文写详解、书籍只归位——一批搞定
        jobs = {j["id"]: j for j in st["jobs"]}                # 批内按收件箱顺序（新→旧），按 id 取
        ja, jb = jobs[a], jobs[b]
        self.assertTrue(ja["ok"] and jb["ok"], (ja.get("error"), jb.get("error")))
        self.assertGreater(ja["detail_chars"], 0)
        self.assertEqual(jb["detail_chars"], 0)
        self.assertEqual(jb["digest_name"], "")
        self.assertRegex((self.lib / _MASTER).read_text(encoding="utf-8").split("## 更新日志")[-1], r"AI 梳理·混合")

    def test_corrupt_pdf_reports_clearly(self):
        eid = _put("bad.pdf")
        st, got = self._run([eid], "full")
        self.assertFalse(st["jobs"][0]["ok"])
        self.assertIn("无法打开", st["jobs"][0]["error"])
        self.assertTrue((_inbox() / "bad.pdf").exists())        # 文件留在原地，不丢
        self.assertEqual(len(got), 1)                            # 全军覆没也要回调（对话要汇报）

    def test_second_batch_rejected_while_running(self):
        eid = _put("p_busy.pdf", _FIX / "paper_text.pdf")
        _DIGEST_SLEEP[0] = 0.8
        ai.start_sort([eid], "full")
        with self.assertRaisesRegex(ValueError, "正在进行"):
            ai.start_sort(None, "full")
        _wait_idle()
        self.assertTrue(ai.sort_status()["jobs"][0]["ok"])


# ================================================================ 对话 harness

@unittest.skip("2026-11-24 AI 助手改用 OpenAI Agents SDK 原生 function calling："
               "旧的「手写 JSON 协议 + 打桩 ai.chat」用例针对已删除的 _llm_json/_turn 实现，"
               "保留仅作历史参考；现行覆盖见 AgentHarnessTests 与 e2e_ai_real.py")
class ChatHarnessTests(_Base):
    def setUp(self):
        super().setUp()
        _reset_inbox_fixture()

    def test_01_list_inbox_reports_nested_pdfs(self):
        out = aichat._t_list_inbox()
        self.assertIn("子文件夹", out)
        self.assertIn("_文献收件箱/book/Zh-Vol1.pdf", out)
        self.assertNotIn("_文献收件箱/_文献收件箱", out)         # 路径就是能直接喂给 move_path 的库内相对路径
        nested = inbox.nested_pdfs()
        self.assertEqual(nested, ["_文献收件箱/book/Zh-Vol1.pdf"])
        self.assertTrue(all((config.library_root() / p).is_file() for p in nested))
        self.assertNotIn("__MACOSX", out)
        self.assertNotIn(".hidden", out)
        self.assertNotIn("paper_text.pdf", out.split("子文件夹")[1])   # 已登记的不重复报

    def test_02_macro_prompt_migrated_only_if_untouched(self):
        mp = aichat._macros_file()
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps({"macros": [
            {"id": "m-sort-inbox", "name": "整理收件箱", "prompt": aichat._SORT_MACRO_PROMPT_OLD,
             "builtin": True, "created": "x", "updated": "x"}]}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(aichat._load_macros()[0]["prompt"], aichat._SORT_MACRO_PROMPT)
        custom = "我的自定义整理流程：先 list_inbox 再 sort_inbox。"
        mp.write_text(json.dumps({"macros": [
            {"id": "m-sort-inbox", "name": "整理收件箱", "prompt": custom, "builtin": True, "created": "x", "updated": "x"}]},
            ensure_ascii=False), encoding="utf-8")
        self.assertEqual(aichat._load_macros()[0]["prompt"], custom)   # 用户改过的一个字不动
        _restore_builtin_macro()
        for tool in ("list_inbox", "list_topics", "sort_inbox", "move_path", "trash_path", "append_file"):
            self.assertIn(tool, aichat._SORT_MACRO_PROMPT)
        self.assertNotIn("等我确认", aichat._SORT_MACRO_PROMPT)
        self.assertNotIn("反复用 sort_status", aichat._SORT_MACRO_PROMPT)
        self.assertIn("自动叫你汇报", aichat._SORT_MACRO_PROMPT)
        snap = aichat.snapshot_state()
        self.assertIn("整理收件箱", [m["name"] for m in snap["macros"]])
        self.assertGreaterEqual(len(aichat.TOOLS), 20)
        for name in ("read_pdf", "read_file", "list_dir"):
            self.assertFalse(aichat.TOOLS[name]["write"])       # 读类
        for name in ("wait", "move_path", "write_file", "edit_file", "make_dir", "create_topic",
                     "trash_path", "undo_moves"):
            self.assertEqual(aichat.TOOLS[name]["write"], name != "wait")   # 只有 wait 是免确认的非读类
        self.assertEqual(aichat._FREE_TOOLS, {"wait", "sort_status"})
        prompt = aichat._system_prompt()
        for name in ("wait", "read_pdf", "read_file", "list_dir", "move_path", "write_file", "edit_file",
                     "make_dir", "create_topic", "trash_path", "undo_moves"):
            self.assertIn(name, prompt)                         # 系统提示词列全了工具
        self.assertIn("把事做完再回复", prompt)
        self.assertIn("完全访问", prompt)
        self.assertIn("工作纪律", prompt)

    def test_03_full_flow_wakes_after_batch_and_reports(self):
        _clear_inbox()
        _put("w1.pdf", _FIX / "paper_text.pdf")
        _put("w2.pdf", _FIX / "paper_text.pdf")
        _DIGEST_SLEEP[0] = 1.0
        _SCRIPT.extend([_call("list_inbox"), _call("sort_inbox"), _reply("已启动，完成后自动汇报"),
                        _reply("汇报完毕：两篇均已归档")])
        aichat.send("整理收件箱")
        _wait_idle(lambda: _said("汇报完毕：两篇均已归档"))
        ms = _msgs()
        self.assertEqual([m.get("name") for m in ms if m.get("role") == "tool"][:2], ["list_inbox", "sort_inbox"])
        notes = [m for m in ms if m.get("note")]
        self.assertEqual(len(notes), 1)                         # 批次结束的系统通知恰一条
        self.assertTrue(notes[0]["ok"])
        self.assertIn("批次：2 篇，已完成 2", notes[0]["result"])
        self.assertNotIn("✗", notes[0]["result"])
        self.assertEqual([m["content"] for m in ms if m.get("role") == "assistant" and not m.get("note")],
                         ["已启动，完成后自动汇报", "汇报完毕：两篇均已归档"])
        self.assertEqual(len(_SCRIPT), 0)                       # 唤醒那一回合确实跑了
        self.assertFalse(aichat._state["running"])
        self.assertEqual(aichat._state["activity"], "")
        snap = aichat.snapshot_state()
        self.assertEqual(len(snap["sessions"]), 1)
        self.assertEqual(snap["sessions"][0]["title"], "整理收件箱")
        self.assertTrue(aichat._persist_file().is_file())
        self.assertTrue(any(p.name.startswith("测试 2020 - 样本") for p in (self.lib / "文献PDF" / "01_冲击波方法").iterdir()))

    def test_04_free_tools_do_not_exhaust_budget(self):
        _SCRIPT.extend([_call("sort_status")] * 15 + [_call("wait", seconds=1)] * 2 + [_reply("好了")])
        aichat.send("等着看进度")
        _wait_idle(lambda: _said("好了"))
        ms = _msgs()
        self.assertEqual(sum(1 for m in ms if m.get("name") == "sort_status"), 15)
        self.assertEqual(sum(1 for m in ms if m.get("name") == "wait"), 2)
        self.assertNotIn("上限", json.dumps(ms, ensure_ascii=False))
        wait_card = next(m for m in ms if m.get("name") == "wait")
        self.assertIn("已等待 1 秒", wait_card["result"])

    def test_05_tool_budget_cap_and_recovery_hint(self):
        _SCRIPT.extend([_call("read_file", path="不存在的文件.md")] * 45 + [_reply("不该到这")])
        aichat.send("反复读一个不存在的文件")
        _wait_idle(lambda: _msgs()[-1].get("note"))             # 以「达到上限」的系统提示收尾
        ms = _msgs()
        self.assertEqual(sum(1 for m in ms if m.get("name") == "read_file"), aichat._MAX_TOOLS)
        self.assertTrue(ms[-1].get("note"))
        self.assertIn("上限", ms[-1]["content"])
        self.assertIn("继续", ms[-1]["content"])
        self.assertIn("执行失败", ms[1]["result"])
        self.assertEqual(len(_SCRIPT), 5)

    def test_06_history_shows_own_calls_and_pins_request(self):
        _SCRIPT.extend([_call("list_topics"), _call("list_inbox"), _reply("完")])
        aichat.send("看看主题和收件箱")
        _wait_idle(lambda: _said("完"))
        hist = aichat._history_msgs()
        roles = [m["role"] for m in hist]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant", "user", "assistant"])
        self.assertEqual(json.loads(hist[1]["content"]), {"tool": "list_topics", "args": {}, "say": "测试调用 list_topics"})
        self.assertTrue(hist[2]["content"].startswith("〔工具结果 list_topics（成功）〕"))
        self.assertEqual(json.loads(hist[-1]["content"])["reply"], "完")
        # 把用户请求挤出窗口后仍置顶重申
        with aichat._lock:
            sess = aichat._active_session()
            for i in range(45):
                aichat._append_to(sess, {"role": "tool", "name": "list_tasks", "args": {}, "ok": True,
                                         "approved": None, "say": "填窗口 %d" % i, "result": "待办清单是空的"})
        hist = aichat._history_msgs()
        self.assertIn("原样重申", hist[0]["content"])
        self.assertIn("看看主题和收件箱", hist[0]["content"])
        self.assertTrue(json.loads(hist[1]["content"])["say"].startswith("填窗口"))   # 窗口里只剩最近的调用
        self.assertLessEqual(len(hist), aichat._SEND_HISTORY + 1)
        # 字符预算：塞一条几乎占满预算的超大工具结果后，更早的内容让位（最新一条再大也必留）
        big = aichat._HISTORY_CHARS - 20
        with aichat._lock:
            aichat._append_to(aichat._active_session(), {
                "role": "tool", "name": "read_file", "args": {}, "ok": True, "approved": None,
                "say": "大读取", "result": "长" * big})
        hist = aichat._history_msgs()
        total = sum(len(m["content"]) for m in hist[1:])
        self.assertGreaterEqual(total, big)                      # 这一条本身留得住
        self.assertLess(total, aichat._HISTORY_CHARS + 200)      # 余量不够再装下一条
        self.assertEqual(len(hist) - 1, 2)
        self.assertIn("原样重申", hist[0]["content"])                   # 请求置顶不受影响

    def test_07_stop_interrupts_turn(self):
        def _slow(result):
            def _fn():
                time.sleep(1.2)
                return result
            return _fn
        # 在途的是工具调用：停止后不再执行
        _SCRIPT.extend([_slow(_call("list_topics")), _reply("不该到这")])
        aichat.send("慢慢来")
        time.sleep(0.3)
        self.assertEqual(aichat._state["activity"], "思考中…")
        aichat.stop()
        self.assertEqual(aichat._state["activity"], "正在停止…")
        _wait_idle()
        ms = _msgs()
        self.assertFalse(any(m.get("name") == "list_topics" for m in ms))   # 停止后不再执行工具
        self.assertIn("已按你的要求停止", ms[-1]["content"])
        self.assertTrue(ms[-1].get("note"))
        self.assertFalse(aichat._state["stop"])
        self.assertEqual(len(_SCRIPT), 1)
        with self.assertRaises(ValueError):
            aichat.stop()
        self.assertFalse(aichat._state["running"])
        # 在途的是最终回复：同样不采纳（界面冒烟抓出的漏洞——回复分支曾排在停止检查之前）
        _reset_chat()
        _SCRIPT.extend([_slow(_reply("迟到的回复")), _reply("不该到这")])
        aichat.send("再慢一次")
        time.sleep(0.3)
        aichat.stop()
        _wait_idle()
        ms = _msgs()
        self.assertFalse(_said("迟到的回复"))
        self.assertIn("已按你的要求停止", ms[-1]["content"])
        self.assertTrue(ms[-1].get("note"))

    def test_08_approval_mode_gates_write_tools(self):
        def approver(decision):
            """另起线程盯确认卡：出现即允许/拒绝（脚本项要等工具结束才轮到，不能靠它放行）。"""
            t0 = time.time()
            while time.time() - t0 < 10 and not aichat._state["pending"]:
                time.sleep(0.05)
            if aichat._state["pending"]:
                aichat.approve(decision)
        eid = next(e["id"] for e in inbox.list_entries() if e["file"] == "paper_text.pdf")
        _reset_chat(full_access=False)
        threading.Thread(target=approver, args=(True,), daemon=True).start()
        _SCRIPT.extend([_call("set_hint", id=eid, hint="00_声速"), _reply("已设置")])
        aichat.send("把 paper_text 归到声速")
        _wait_idle(lambda: _said("已设置"))
        card = next(m for m in _msgs() if m.get("name") == "set_hint")
        self.assertTrue(card["approved"])                       # 允许后才执行
        self.assertEqual(next(e["hint"] for e in inbox.list_entries() if e["id"] == eid), "00_声速")
        self.assertIn("逐条确认", aichat._system_prompt())
        # 拒绝：写工具不执行，结果如实回填，原值不变
        _reset_chat(full_access=False)
        threading.Thread(target=approver, args=(False,), daemon=True).start()
        _SCRIPT.extend([_call("set_hint", id=eid, hint="01_冲击波方法"), _reply("被拒了")])
        aichat.send("再改一次")
        _wait_idle(lambda: _said("被拒了"))
        card = next(m for m in _msgs() if m.get("name") == "set_hint")
        self.assertFalse(card["ok"])
        self.assertIs(card["approved"], False)
        self.assertIn("用户拒绝", card["result"])
        self.assertEqual(next(e["hint"] for e in inbox.list_entries() if e["id"] == eid), "00_声速")
        hist = aichat._history_msgs()
        self.assertIn("用户拒绝执行", json.dumps(hist, ensure_ascii=False))   # AI 看得见「被拒绝」
        # 停止按钮也能解开等确认的回合
        _reset_chat(full_access=False)
        _SCRIPT.extend([_call("set_hint", id=eid, hint="00_声速"), _reply("不该到这")])
        aichat.send("又要改")
        time.sleep(0.3)
        self.assertIsNotNone(aichat._state["pending"])
        aichat.stop()
        _wait_idle()
        self.assertIsNone(aichat._state["pending"])
        self.assertIn("已按你的要求停止", _msgs()[-1]["content"])
        self.assertEqual(len(_SCRIPT), 1)

    def test_09_new_file_tools_reachable_from_chat(self):
        ib = _inbox()
        note = self.lib / "文献PDF" / "00_声速" / "AI写的笔记.md"
        if note.exists():
            note.unlink()
        _SCRIPT.extend([
            _call("list_dir", path="_文献收件箱"), _call("move_path", src="_文献收件箱/book/Zh-Vol1.pdf",
                                                       dst="_文献收件箱/"),
            _call("write_file", path="文献PDF/00_声速/AI写的笔记.md", content="AI 写的笔记\n"),
            _call("edit_file", path="文献PDF/00_声速/AI写的笔记.md", old="AI 写的笔记", new="AI 改过的笔记"),
            _call("append_file", path="文献PDF/00_声速/" + _BRIEF,
                  content="## 追加测试 2024.pdf\n**引用**: 略\n**简介**: 对话里追加的一节。\n"),
            _call("create_topic", name="03_对话新建"), _call("trash_path", path="_文献收件箱/junk.zip"),
            _call("undo_moves", n=1), _call("read_file", path="文献PDF/00_声速/AI写的笔记.md"),
            _call("read_pdf", rel="_文献收件箱/Zh-Vol1.pdf", pages=1), _reply("完")])
        aichat.send("把新工具都用一遍")
        _wait_idle(lambda: _said("完"))
        cards = [m for m in _msgs() if m.get("role") == "tool"]
        self.assertEqual([m["name"] for m in cards], ["list_dir", "move_path", "write_file", "edit_file", "append_file",
                                                      "create_topic", "trash_path", "undo_moves", "read_file",
                                                      "read_pdf"])
        for m in cards:
            self.assertTrue(m["ok"], (m["name"], m.get("result")))
            if m["name"] in ("move_path", "write_file", "edit_file", "append_file", "create_topic", "trash_path",
                             "undo_moves"):
                self.assertTrue(m["approved"])                  # 完全访问：写工具直接执行并标记
        self.assertTrue((self.lib / "文献PDF" / "00_声速" / _BRIEF).read_text(encoding="utf-8").rstrip().endswith(
            "对话里追加的一节。"))
        self.assertTrue((ib / "Zh-Vol1.pdf").is_file())
        self.assertIn("AI 改过的笔记", note.read_text(encoding="utf-8"))
        self.assertTrue((self.lib / "文献PDF" / "03_对话新建").is_dir())
        self.assertTrue((ib / "junk.zip").is_file())            # 已撤销回收
        self.assertIn("激波", next(m for m in cards if m["name"] == "read_pdf")["result"])
        # 护栏在对话工具里同样生效：应用目录只读、不覆盖同名目标、绝对路径不接受
        _reset_chat()
        _SCRIPT.extend([_call("write_file", path="文献库浏览器/data/userdata.json", content="{}"),
                        _call("move_path", src="_文献收件箱/Zh-Vol1.pdf", dst="文献PDF/00_声速/AI写的笔记.md"),
                        _call("write_file", path=str(self.lib / "文献PDF" / "00_声速" / "abs.md"), content="x"),
                        _reply("完")])
        aichat.send("试试越界")
        _wait_idle(lambda: _said("完"))
        bad = [m for m in _msgs() if m.get("role") == "tool"]
        self.assertTrue(all(m["ok"] is False for m in bad))
        self.assertIn("只读", bad[0]["result"])
        self.assertIn("已存在", bad[1]["result"])
        self.assertIn("相对路径", bad[2]["result"])
        self.assertFalse((self.lib / "文献PDF" / "00_声速" / "abs.md").exists())
        self.assertEqual(Path(ailib._resolve("文献库浏览器/data/userdata.json")[0]).read_text(encoding="utf-8"), "{}")
        self.assertIn("AI 改过的笔记", note.read_text(encoding="utf-8"))

    def test_10_wake_only_when_origin_session_is_active_and_idle(self):
        eid = next(e["id"] for e in inbox.list_entries() if e["file"] == "paper_text.pdf")
        _SCRIPT.append(_reply("你好！"))
        aichat.send("你好")
        _wait_idle(lambda: _said("你好！"))
        sid = aichat.snapshot_state()["active"]
        other = aichat.new_session()["active"]
        self.assertNotEqual(sid, other)
        ai.start_sort([eid], "light", notify=aichat.on_sort_done, sid=sid)

        def origin_got_note():
            with aichat._lock:
                return any(m.get("note") for m in aichat._session(sid)["messages"])
        _wait_idle(origin_got_note)
        with aichat._lock:
            self.assertTrue(origin_got_note())                  # 结果卡落在发起会话
            self.assertFalse(any(m.get("note") for m in aichat._active_session()["messages"]))   # 不落进别的会话
        self.assertEqual(len(_SCRIPT), 0)                       # 发起会话不是当前会话 → 不唤醒
        self.assertFalse(aichat._state["running"])
        aichat.switch_session(sid)
        self.assertEqual(aichat.snapshot_state()["active"], sid)
        self.assertTrue(any(m.get("note") for m in aichat.snapshot_state()["messages"]))
        # 发起会话正是当前会话且空闲 → 自动起一回合汇报
        eid = next(e["id"] for e in inbox.list_entries() if e["file"] == "scan_en.pdf")
        _SCRIPT.append(_reply("唤醒后的汇报"))
        ai.start_sort([eid], "light", notify=aichat.on_sort_done, sid=sid)
        _wait_idle(lambda: _said("唤醒后的汇报"))
        self.assertEqual(len(_SCRIPT), 0)

    def test_11_unknown_tool_and_llm_error_end_turn(self):
        _SCRIPT.extend([json.dumps({"tool": "不存在的工具", "args": {}, "say": "瞎调"}), _reply("完")])
        aichat.send("调一个没有的工具")
        _wait_idle(lambda: _said("完"))
        card = _msgs()[1]
        self.assertFalse(card["ok"])
        self.assertIn("未知工具", card["result"])
        _reset_chat()
        _SCRIPT.extend(["这不是 JSON 也不是工具调用的一段闲聊"] * 2)   # 两次都解析不了 → 把末次原文当回复
        aichat.send("闲聊")
        _wait_idle(lambda: _said("这不是 JSON 也不是工具调用的一段闲聊"))
        _reset_chat()
        _SCRIPT.extend(["x", "y"])
        aichat.send("再说一遍")
        _wait_idle(lambda: _said("y"))
        _reset_chat()
        aichat.send("脚本用尽")                                  # LLM 抛异常 → 回合以错误收尾，不卡 running
        _wait_idle()
        ms = _msgs()
        self.assertIn("出错了", ms[-1]["content"])
        self.assertTrue(aichat._state["turn_error"])
        self.assertFalse(aichat._state["running"])


    def test_12_batch_finishing_during_llm_call_still_gets_reported(self):
        """轻量批次几十毫秒就完：AI 那次在途的模型请求看不到结束通知，回了句"已启动"就想收尾——
        不许收尾，要带着唤醒指令再走一步（界面冒烟抓出的时序漏洞）。"""
        eid = next(e["id"] for e in inbox.list_entries() if e["file"] == "paper_text.pdf")
        sid_holder = {}

        def _batch_finishes_while_thinking():
            sid = aichat.snapshot_state()["active"]
            base = aichat._state["notices"]                      # 通知数跨用例累计，等的是"比基线多"
            ai.start_sort([eid], "light", notify=aichat.on_sort_done, sid=sid)
            t0 = time.time()
            while time.time() - t0 < 30 and aichat._state["notices"] == base:
                time.sleep(0.05)
            assert aichat._state["notices"] > base, "批次没有在思考期间结束"
            return _reply("已启动，完成后自动汇报")            # 基于过时上下文的回复
        _SCRIPT.extend([_batch_finishes_while_thinking, _reply("汇报：批次已结束，全部归档")])
        aichat.send("整理收件箱")
        _wait_idle(lambda: _said("汇报：批次已结束，全部归档"))
        ms = _msgs()
        self.assertFalse(_said("已启动，完成后自动汇报"))       # 过时的那句回复被丢弃
        notes = [m for m in ms if m.get("note")]
        self.assertEqual(len(notes), 1)
        self.assertEqual(ms[-1]["content"], "汇报：批次已结束，全部归档")
        self.assertEqual(len(_SCRIPT), 0)
        self.assertFalse(aichat._state["running"])


    def test_13_history_marks_past_records_with_time(self):
        """真模型把四天前"批次进行中 4/11"的旧卡片当成现状——早于本轮的消息必须标成历史记录并带时间。"""
        with aichat._lock:                                       # 会话里先放几条"过去"的消息
            sess = aichat._active_session()
            sess["messages"] += [
                {"role": "user", "content": "整理收件箱", "ts": "2026-11-20 15:54"},
                {"role": "tool", "name": "sort_status", "args": {}, "ok": True, "approved": None, "say": "查进度",
                 "result": "批次：11 篇，已完成 4，深度 full，进行中", "ts": "2026-11-20 15:55"},
                {"role": "assistant", "content": "批次进行中，继续轮询。", "ts": "2026-11-20 15:55"},
                {"role": "tool", "name": "/tasks", "args": {}, "ok": True, "approved": None, "say": "斜杠命令",
                 "result": "没有未完成的待办", "ts": "2026-11-21 09:00"},
                {"role": "tool", "name": "sort_inbox", "args": {}, "note": True, "ok": True, "approved": None,
                 "say": "后台梳理批次已结束（系统通知）", "result": "批次：2 篇，已完成 2", "ts": "2026-11-21 09:05"}]
        _SCRIPT.extend([_call("sort_status"), _reply("没有在跑的批次")])
        aichat.send("现在批次怎么样了")
        _wait_idle(lambda: _said("没有在跑的批次"))
        hist = _SEEN[0]
        texts = [m["content"] for m in hist]
        self.assertTrue(any(t.startswith("〔历史记录 11-20 15:55｜工具结果 sort_status（成功）〕\n批次：11 篇") for t in texts))
        self.assertTrue(any(t.startswith("〔历史记录 11-20 15:54｜用户消息〕整理收件箱") for t in texts))
        self.assertTrue(any(t.startswith("〔历史记录 11-21 09:00｜命令结果 /tasks（成功）〕") for t in texts))
        self.assertTrue(any(t.startswith("〔历史记录 11-21 09:05｜系统通知〕后台梳理批次已结束") for t in texts))
        self.assertIn("现在批次怎么样了", texts[-1])                 # 本轮的用户消息不标历史
        fresh = _SEEN[1]                                          # 第二步：本轮刚查到的结果不带"历史记录"
        now_result = next(m["content"] for m in fresh
                          if m["content"].startswith("〔工具结果 sort_status（成功）〕"))
        self.assertRegex(now_result, r"^〔工具结果 sort_status（成功）〕\n(当前没有梳理批次|批次)")
        self.assertNotIn("历史记录", now_result)
        self.assertIn("历史记录", aichat._system_prompt())          # 系统提示词讲清"历史≠现状"

    def test_14_unverified_status_claim_is_bounced(self):
        with aichat._lock:                                       # 会话里有旧的工具记录（有"历史"可被误信）
            _seed_past(role="tool", name="sort_status", args={}, ok=True, approved=None, say="查进度",
                       result="批次：11 篇，已完成 4，进行中", ts="2026-11-20 15:55")
        stale = "梳理批次已经在后台运行中（就是刚才启动的那批，共 11 篇），已完成 4/11，现在无需操作。"
        _SCRIPT.extend([_reply(stale), _call("sort_status"), _reply("核实过了：当前没有在跑的批次")])
        aichat.send("梳理收件箱现在什么情况")
        _wait_idle(lambda: _said("核实过了：当前没有在跑的批次"))
        ms = _msgs()
        self.assertFalse(_said(stale))                            # 凭历史断言现状的回复不采纳
        names = [m.get("name") for m in ms if m.get("role") == "tool"]
        self.assertEqual(names[1:], ["sort_status"])              # 第一张是预置的旧卡片；本轮只查了一次进度
        self.assertEqual(len(_SEEN), 3)
        self.assertTrue(_SEEN[1][-1]["content"].startswith("〔系统提示〕你这一轮还没有调用任何工具"))   # 打回时讲明原因
        self.assertFalse(_said(stale))
        # 与库状态无关的闲聊不被打回（哪怕会话里有历史）
        _reset_chat()
        _seed_past(role="tool", name="list_tasks", args={}, ok=True, approved=None, say="x",
                   result="没有未完成的待办", ts="2026-11-20 15:55")
        _SCRIPT.append(_reply("不客气！"))
        aichat.send("谢谢")
        _wait_idle(lambda: _said("不客气！"))
        self.assertEqual(len(_SEEN), 1)
        # 打回后仍不核实 → 只打回一次，采纳它的回复（不能无限绕）
        _reset_chat()
        _seed_past(role="tool", name="sort_status", args={}, ok=True, approved=None, say="x",
                   result="进行中", ts="2026-11-20 15:55")
        _SCRIPT.extend([_reply("批次仍在后台进行中"), _reply("我确认还是进行中")])
        aichat.send("批次呢")
        _wait_idle(lambda: _said("我确认还是进行中"))
        self.assertEqual(len(_SEEN), 2)

    def test_15_macro_turn_must_call_a_tool(self):
        _restore_builtin_macro()
        macro = aichat._SORT_MACRO_PROMPT                           # 全新会话、没有历史：动作请求同样必须先动工具
        _SCRIPT.extend([_reply("好的，批次已在后台启动"), _call("list_inbox"), _reply("已核实并处理")])
        aichat.send(macro)
        _wait_idle(lambda: _said("已核实并处理"))
        ms = _msgs()
        self.assertFalse(_said("好的，批次已在后台启动"))
        self.assertEqual([m.get("name") for m in ms if m.get("role") == "tool"], ["list_inbox"])
        # 普通消息＋全新会话：直接回复不打回
        _reset_chat()
        _SCRIPT.append(_reply("你好！想查点什么？"))
        aichat.send("你好")
        _wait_idle(lambda: _said("你好！想查点什么？"))
        self.assertEqual(len(_SEEN), 1)

    def test_16_wake_turn_reports_without_being_bounced(self):
        eid = next(e["id"] for e in inbox.list_entries() if e["file"] == "paper_text.pdf")

        def _finish_batch_while_thinking():
            base = aichat._state["notices"]
            ai.start_sort([eid], "light", notify=aichat.on_sort_done, sid=aichat.snapshot_state()["active"])
            t0 = time.time()
            while time.time() - t0 < 30 and aichat._state["notices"] == base:
                time.sleep(0.05)
            return _reply("已启动")
        _SCRIPT.extend([_finish_batch_while_thinking, _reply("批次已结束，全部归档完成")])   # 汇报里全是"状态词"
        aichat.send("整理收件箱")
        _wait_idle(lambda: _said("批次已结束，全部归档完成"))
        self.assertEqual(len(_SEEN), 2)                           # 唤醒后直接汇报，没被"没核实"打回
        self.assertTrue(_SEEN[1][-1]["content"].startswith("〔系统唤醒〕"))

    def test_17_activity_snapshot_and_sort_brief(self):
        snap = aichat.activity_snapshot()
        self.assertEqual((snap["chat"], snap["pending"], snap["activity"]), (False, False, ""))
        self.assertEqual(snap["count"], 0)
        self.assertEqual(snap["session"], aichat.snapshot_state()["active"])
        self.assertNotIn("messages", snap)                       # 轻量：不带消息正文
        self.assertEqual(ai.sort_brief()["running"], False)
        eid = next(e["id"] for e in inbox.list_entries() if e["file"] == "paper_text.pdf")
        _DIGEST_SLEEP[0] = 0.8
        ai.start_sort([eid], "full")

        def _slow_reply():
            time.sleep(1.0)
            return _reply("完")
        _SCRIPT.append(_slow_reply)
        aichat.send("在吗")
        time.sleep(0.2)
        live = aichat.activity_snapshot()
        self.assertTrue(live["chat"])
        self.assertEqual(live["activity"], "思考中…")
        self.assertEqual(live["count"], 1)                       # 用户消息已计入
        brief = ai.sort_brief()
        self.assertTrue(brief["running"])
        self.assertEqual((brief["done"], brief["total"]), (0, 1))
        self.assertIn(brief["stage"], ("提取文本", "归类判断", "撰写详解"))
        self.assertNotIn("jobs", brief)
        _wait_idle(lambda: _said("完"))
        self.assertFalse(aichat.activity_snapshot()["chat"])
        self.assertFalse(ai.sort_brief()["running"])
        self.assertEqual(ai.sort_brief()["done"], 1)

    def test_18_multiple_json_calls_execute_the_first_tool(self):
        first = {"tool": "list_dir", "args": {"path": "_文献收件箱"}, "say": "先看目录"}
        second = {"tool": "list_inbox", "args": {}, "say": "再看条目"}
        raw = json.dumps(first, ensure_ascii=False) + "\n" + json.dumps(second, ensure_ascii=False)
        with mock.patch.object(ai, "chat", return_value=raw):
            out = aichat._llm_json([])
        self.assertEqual(out, first)                       # 第二个调用等首个工具结果回来后再决策

    def test_19_dsml_tool_call_is_translated_to_json_protocol(self):
        raw = ('<｜｜DSML｜｜ calls><｜｜DSML｜｜ invoke name="read_pdf">'
               '<｜｜DSML｜｜ parameter name="rel" string="true">_文献收件箱/paper.pdf</｜｜DSML｜｜ parameter>'
               '<｜｜DSML｜｜ parameter name="pages" string="false">2</｜｜DSML｜｜ parameter>'
               '</｜｜DSML｜｜ invoke></｜｜DSML｜｜ calls>')
        with mock.patch.object(ai, "chat", return_value=raw):
            out = aichat._llm_json([])
        self.assertEqual(out["tool"], "read_pdf")
        self.assertEqual(out["args"], {"rel": "_文献收件箱/paper.pdf", "pages": 2})
        empty = '<｜｜DSML｜｜ invoke name="list_topics">\n</｜｜DSML｜｜ invoke>'
        self.assertEqual(aichat._dsml_call(empty)["args"], {})

    def test_20_deepseek_nested_and_string_arguments_are_normalized(self):
        nested = aichat._agent_out({"tool": "list_dir", "args": {"args": {"path": "_文献收件箱"}, "say": "看目录"}})
        self.assertEqual(nested["args"], {"path": "_文献收件箱"})
        self.assertEqual(nested["say"], "看目录")
        string = aichat._agent_out({"tool": "read_pdf", "args": '{"rel":"a.pdf","pages":2}'})
        self.assertEqual(string["args"], {"rel": "a.pdf", "pages": 2})

    def test_21_empty_reply_does_not_end_a_half_finished_turn(self):
        _SCRIPT.extend([_reply(""), _call("list_inbox"), _reply("继续做完并汇报")])
        aichat.send("测试空回复")
        _wait_idle(lambda: _said("继续做完并汇报"))
        self.assertEqual(len(_SEEN), 3)
        self.assertIn("空回复，不能据此结束任务", _SEEN[1][-1]["content"])
        self.assertFalse(_said("（空回复）"))

    def test_22_transient_empty_api_content_is_retried_once(self):
        with mock.patch.object(ai, "chat", side_effect=[RuntimeError("API 返回了空内容"), _call("list_inbox")]) as call:
            out = aichat._llm_json([])
        self.assertEqual(out["tool"], "list_inbox")
        self.assertEqual(call.call_count, 2)


# ================================================================ Agent SDK harness（2026-11-24）

class AgentHarnessTests(_Base):
    """SDK 版 harness 的离线覆盖：工具注册、消息还原、审批与停止、依赖缺失兜底。

    不打桩模型、不发网络请求——真实模型的行为由 _build\\e2e_ai_real.py 验。
    """

    def setUp(self):
        super().setUp()
        _reset_inbox_fixture()
        from backend.domain import agent_tools
        self.at = agent_tools
        agent_tools.build_tools()

    def test_01_all_tools_registered_with_schema(self):
        self.assertTrue(self.at.sdk_ready()[0], "构建环境缺 openai-agents：%s" % self.at.sdk_ready()[1])
        tools = self.at.build_tools()
        self.assertEqual(len(tools), 35)
        names = {t.name for t in tools}
        for expected in ("search_library", "search_evidence", "search_online", "fetch_paper",
                         "watch_add", "watch_list", "watch_run", "list_topics", "list_inbox",
                         "read_pdf", "read_file",
                         "pool_add", "pool_list", "pool_mark", "search_requests",
                         "list_dir", "refs_lookup", "sort_status", "wait", "initialize" and "sort_inbox",
                         "set_hint", "add_doi", "create_topic", "move_path", "write_file", "edit_file",
                         "append_file", "make_dir", "trash_path", "undo_moves", "list_tasks",
                         "add_task", "update_task", "toggle_task", "remove_task"):
            self.assertIn(expected, names)
        for t in tools:
            self.assertTrue(t.description and len(t.description) > 8, "%s 缺工具描述" % t.name)
        # 写操作必须与系统提示词里的【写操作】标记一致（审批就靠这个标记驱动）
        for n, meta in self.at.TOOL_META.items():
            self.assertIn(n, names)
            self.assertIsInstance(meta["write"], bool)
        self.assertGreater(sum(1 for m in self.at.TOOL_META.values() if m["write"]), 10)

    def test_02_unknown_tool_is_not_in_registry(self):
        names = {t.name for t in self.at.TOOLS}
        self.assertNotIn("delete_file", names)       # 没有永久删除
        self.assertNotIn("run_shell", names)         # 不给 shell
        self.assertIn("trash_path", names)           # 只有回收站

    def test_03_assistant_history_is_not_json_wrapped(self):
        """历史里的助手答复必须是纯文本——再包一层 {"reply": …} 会让模型以为要吐 JSON。"""
        pair = aichat._msg_pair({"role": "assistant", "content": "已完成，共 3 篇", "ts": "2026-11-24 10:00"})
        self.assertEqual(pair[0]["role"], "assistant")
        self.assertEqual(pair[0]["content"], "已完成，共 3 篇")
        self.assertNotIn('"reply"', pair[0]["content"])

    def test_04_tool_history_is_fact_not_fake_pair(self):
        """工具卡还原成一条事实陈述，不能伪造 assistant tool_calls（ID 对不上会 400）。"""
        pair = aichat._msg_pair({"role": "tool", "name": "read_file", "args": {"path": "a.md"},
                                 "ok": True, "result": "正文", "ts": "2026-11-24 10:00"})
        self.assertEqual(len(pair), 1)
        self.assertEqual(pair[0]["role"], "user")
        self.assertIn("read_file", pair[0]["content"])
        self.assertIn("成功", pair[0]["content"])
        self.assertNotIn("tool_calls", pair[0])

    def test_05_past_records_are_timestamped(self):
        pair = aichat._msg_pair({"role": "user", "content": "继续", "ts": "2026-11-20 15:55"},
                                since="2026-11-24 16:00")
        self.assertIn("历史记录 11-20 15:55", pair[0]["content"])
        fresh = aichat._msg_pair({"role": "user", "content": "继续", "ts": "2026-11-24 16:00"},
                                 since="2026-11-24 16:00")
        self.assertNotIn("历史记录", fresh[0]["content"])

    def test_06_rejected_write_needs_no_execution(self):
        """审批拒绝：工具返回拒绝文案，且实现函数一次都没跑（护栏靠这层兜底）。"""
        import asyncio
        calls = []
        rt = self.at.Runtime(is_stopped=lambda: False, approver=_deny,
                             emit=calls.append, activity=lambda t: None)

        class _Ctx:
            context = rt

        with mock.patch.object(self.at, "impl_set_hint", side_effect=lambda **kw: calls.append(("EXEC", kw))):
            out = asyncio.run(self.at._exec(_Ctx(), "set_hint", True,
                                            self.at.impl_set_hint, say="设提示", id="x", hint="y"))
        self.assertEqual(out, "用户拒绝了这次操作")
        self.assertFalse([c for c in calls if isinstance(c, tuple) and c[0] == "EXEC"])
        self.assertEqual(calls[-1]["approved"], False)

    def test_07_stop_before_write_propagates(self):
        """停止信号必须中断回合（BaseException 派生，SDK 不会把它当工具错误回填）。"""
        import asyncio
        rt = self.at.Runtime(is_stopped=lambda: True, approver=_allow,
                             emit=lambda m: None, activity=lambda t: None)

        class _Ctx:
            context = rt

        with self.assertRaises(self.at.StopRequested):
            asyncio.run(self.at._exec(_Ctx(), "write_file", True,
                                      self.at.ailib.write_file, say="写", rel="我的笔记/x.md", content="y"))

    def test_08_tool_failure_is_fed_back_not_raised(self):
        """工具失败要回填成结果让模型自己修，而不是炸掉整个回合。"""
        import asyncio
        events = []
        rt = self.at.Runtime(is_stopped=lambda: False, approver=_allow,
                             emit=events.append, activity=lambda t: None)

        class _Ctx:
            context = rt

        out = asyncio.run(self.at._exec(_Ctx(), "read_file", False, self.at.ailib.read_file,
                                        say="读", rel="不存在的.md"))
        self.assertIn("执行失败", out)
        self.assertEqual(events[-1]["ok"], False)

    def test_09_system_prompt_lists_every_registered_tool(self):
        prompt = aichat._system_prompt()
        for name in self.at.TOOL_META:
            self.assertIn(name, prompt, "系统提示词漏了工具 %s" % name)
        self.assertNotIn("工具协议（严格 JSON", prompt)   # 旧协议段已移除
        self.assertIn("检索要节制", prompt)

    def test_10_activity_and_snapshot_stay_threadsafe(self):
        snap = aichat.snapshot_state()
        self.assertIn("messages", snap)
        self.assertIn("commands", snap)
        for c in snap["commands"]:
            self.assertTrue(c["name"].startswith("/"))
        act = aichat.activity_snapshot()
        self.assertIn("chat", act)
        self.assertIn("pending", act)


# ================================================================ 证据检索（第 3 期）

class EvidenceTests(_Base):
    """证据层：切块、分词、目录过滤、术语映射、出处格式。

    纯函数为主，不依赖真实库内容——只有一个用例需要索引，库为空时自动跳过。"""

    def test_01_tokenize_mixes_cjk_and_latin(self):
        from backend.domain import evidence
        t = evidence.tokenize("石英声速 sound velocity")
        self.assertIn("石英", t)
        self.assertIn("声速", t)
        self.assertIn("sound", t)
        self.assertIn("velocity", t)
        # 连续中文按 bigram 切；整段只有一个字时保留单字
        self.assertIn("测得", evidence.tokenize("测得的"))
        self.assertEqual(evidence.tokenize("的"), ["的"])
        self.assertEqual(evidence.tokenize(""), [])

    def test_02_chunks_carry_page_and_respect_size(self):
        from backend.domain import evidence
        pages = ["\n".join(["这是一段关于冲击波与稀疏波互相作用的说明文字。"] * 40),
                 "第二页内容，讨论 Hugoniot 曲线上的声速定义与测量方法。"]
        ch = evidence.chunks_for_pages(pages)
        self.assertTrue(ch)
        self.assertEqual(ch[0]["page"], 1)
        self.assertEqual(ch[-1]["page"], 2)
        for c in ch:
            self.assertLessEqual(len(c["text"]), evidence.CHUNK_MAX)
            self.assertGreaterEqual(len(c["text"]), 30)

    def test_03_toc_blocks_are_dropped(self):
        from backend.domain import evidence
        # 点线型目录
        toc = "2.2 侧向卸载法：测量原理与几何反演 " + "." * 40 + " 12"
        self.assertTrue(evidence._is_toc(toc))
        # Work 导出的点空格型目录——曾漏网，把「温稠密物质 电导率」top1 占掉
        self.assertTrue(evidence._is_toc("4.6 小结 " + ". " * 30))
        self.assertTrue(evidence._is_toc("Table of Contents " + "x" * 30))
        self.assertFalse(evidence._is_toc("我们测得石英的声速为 6.1 km/s，误差约 3%。"))

    def test_04_glossary_expands_chinese_query_to_english(self):
        from backend.domain import evidence
        self.assertIn("quartz", evidence._BUILTIN_GLOSSARY["石英"])
        self.assertIn("sound velocity", evidence._BUILTIN_GLOSSARY["声速"])
        # 内置词不会重复进 gloss（省内存、也便于检查），这里用内置里没有的术语
        docs = [{"text": "我们用探针测了电导率（conductivity），结果偏大。"},
                {"text": "另一组也给出电导率（conductivity）随温度上升。"}]
        g = evidence.learn_glossary(docs)
        # 键是 2 字（与查询切分一致）：查「电导率」会切成「电导」「导率」，两格都得能映射
        self.assertIn("电导", g)
        self.assertIn("导率", g)
        self.assertIn("conductivity", g["电导"])

    def test_05_format_hits_and_empty_message(self):
        from backend.domain import evidence
        hits = [{"rel": "文献PDF/00_声速测量/Li 2018 - 石英.pdf", "file": "Li 2018 - 石英.pdf",
                 "page": 3, "text": "sound velocity along the Hugoniot", "score": 24.2}]
        out = evidence.format_hits(hits, head="头")
        self.assertIn("第 3 页", out)
        self.assertIn("Li 2018 - 石英.pdf", out)
        empty = evidence.format_hits([])
        self.assertIn("这是结论，不是失败", empty)

    def test_06_lookup_requires_query(self):
        from backend.domain import evidence
        with self.assertRaises(ValueError):
            evidence.lookup("  ")

    def test_07_prompt_demands_evidence_and_citations(self):
        prompt = aichat._system_prompt()
        self.assertIn("2c", prompt)
        self.assertIn("search_evidence", prompt)
        self.assertIn("第 N 页", prompt)
        self.assertIn("不许自己拼", prompt)

    def test_08_evidence_gap_only_fires_on_missing_citation(self):
        """查了证据却没写出处 → 打回；写了出处 → 放行；只读之外有写操作 → 不打回。"""
        since = "2026-11-24 17:00"
        card = {"role": "tool", "name": "search_evidence", "ts": since, "ok": True,
                "result": "〔证据 1｜24.9 分｜第 13 页〕文献PDF/00_声速测量/Li 2018 - 石英.pdf\n正文片段"}
        with mock.patch.object(aichat, "_turn_tools", return_value=[card]):
            self.assertIsNotNone(aichat._evidence_gap(since, "石英声速大约 6 km/s。"))
            self.assertIsNone(aichat._evidence_gap(since, "见《Li 2018 - 石英.pdf》第 13 页：约 6 km/s。"))
            self.assertIsNone(aichat._evidence_gap(since, "该文第 13 页给出声速数据。"))
        write_card = dict(card, name="write_file")
        with mock.patch.object(aichat, "_turn_tools", return_value=[card, write_card]):
            self.assertIsNone(aichat._evidence_gap(since, "已写入，未附出处。"))
        with mock.patch.object(aichat, "_turn_tools", return_value=[]):
            self.assertIsNone(aichat._evidence_gap(since, "没有调用工具"))

    def test_09_readonly_turn_guard(self):
        """空回复重跑只允许在只读回合：动过写操作就绝不整体重跑。"""
        t = "2026-11-24 17:00"
        cards = [{"role": "tool", "name": "search_evidence", "ts": t},
                 {"role": "tool", "name": "read_pdf", "ts": t}]
        with mock.patch.object(aichat, "_turn_tools", return_value=cards):
            self.assertTrue(aichat._readonly_turn(t))
        with mock.patch.object(aichat, "_turn_tools",
                              return_value=cards + [{"role": "tool", "name": "write_file", "ts": t}]):
            self.assertFalse(aichat._readonly_turn(t))
        with mock.patch.object(aichat, "_turn_tools", return_value=[]):
            self.assertTrue(aichat._readonly_turn(t))


# ================================================================ 库外文献（第 4 期）

class LiteratureTests(_Base):
    """在线文献层：噪声过滤、重排、时间窗口、每日摘要。全部离线打桩，不联网。"""

    def test_01_peer_review_records_are_dropped(self):
        from backend.domain import literature as L
        rec = {"type": "peer-review", "title": 'Review for "Decoupling Shape Retention"'}
        self.assertTrue(L._is_noise(rec))
        self.assertTrue(L._is_noise({"type": "journal-article", "title": "Review for \"X\""}))
        self.assertTrue(L._is_noise({"type": "journal-article", "title": "short"}))
        self.assertFalse(L._is_noise(
            {"type": "journal-article",
             "title": "Sound Velocity and Melting of CaSiO3 Under Shock Compression"}))

    def test_02_rerank_prefers_rare_term_hits(self):
        from backend.domain import literature as L
        recs = [
            {"title": "A correction method for measuring sound source volume velocity",
             "abstract": "", "cites": 0},
            {"title": "Sound Velocity in Nerve Membranes", "abstract": "", "cites": 9},
            {"title": "Shock Hugoniot of Quartz and Sound Velocity along the Release",
             "abstract": "", "cites": 1},
        ]
        out = L._rerank(recs, "shock Hugoniot sound velocity")
        self.assertIn("Hugoniot", out[0]["title"])     # 稀有词命中者必须排到最前
        self.assertEqual(len(out), 3)

    def test_03_format_records_has_doi_and_venue(self):
        from backend.domain import literature as L
        txt = L.format_records([{
            "source": "crossref", "title": "Determination of shock Hugoniot",
            "authors": "X Zhang、Y Xiao", "journal": "AIP Advances", "year": "2026",
            "doi": "10.1063/5.0352604", "cites": 3, "abstract": "abstract text"}], head="头")
        self.assertIn("10.1063/5.0352604", txt)
        self.assertIn("AIP Advances", txt)
        self.assertIn("[1]", txt)
        self.assertIn("这是结论", L.format_records([]) + "这是结论")   # 空列表不抛错

    def test_04_digest_render_and_idempotent_day(self):
        from backend.domain import literature as L
        txt = L.render_digest([{
            "watch": {"name": "冲击声速", "query": "shock Hugoniot", "days": 7},
            "records": [{"title": "T1", "year": "2026", "journal": "J1",
                         "doi": "10.1/x", "authors": "A B"}], "error": ""}])
        self.assertIn("# 每日文献检索", txt)
        self.assertIn("冲击声速", txt)
        self.assertIn("10.1/x", txt)
        # 空订阅：run_daily 不该联网
        with mock.patch.object(L, "watches", return_value=[]):
            r = L.run_daily()
            self.assertEqual(r["ran"], 0)

    def test_05_watch_crud_roundtrip(self):
        from backend.domain import literature as L
        items = []
        with mock.patch.object(L, "watches", side_effect=lambda: list(items)), \
             mock.patch.object(L, "save_watches", side_effect=lambda x: items.clear() or items.extend(x)):
            w = L.add_watch("shock hugoniot", days=7, name="测试")
            self.assertTrue(w["id"])
            self.assertEqual(items[0]["query"], "shock hugoniot")
            self.assertTrue(L.remove_watch(w["id"]))
            self.assertEqual(items, [])

    def test_06_prompt_knows_online_and_watch(self):
        prompt = aichat._system_prompt()
        for k in ("search_online", "fetch_paper", "watch_add"):
            self.assertIn(k, prompt)

    def test_07_europepmc_normalizes_records(self):
        """Europe PMC：零 key 的第三源，字段要归一化到统一形状，且 OA 标记要保住。"""
        from backend.domain import literature as L
        fake = {"hitCount": 2, "resultList": {"result": [
            {"id": "123", "source": "MED", "pmcid": "PMC123", "doi": "10.1126/sciadv.x",
             "title": "Kinetic hindrance of phase transformations",
             "authorString": "A B, C D.", "journalTitle": "Sci Adv", "pubYear": "2026",
             "citedByCount": 3, "isOpenAccess": "Y", "hasPDF": "Y",
             "abstractText": "<h4>Abstract</h4>Shock induced."},
        ]}}
        with mock.patch.object(L, "_get_json", return_value=fake):
            recs = L.europepmc_search("hugoniot", days=200, limit=3)
        self.assertEqual(len(recs), 1)
        r = recs[0]
        self.assertEqual(r["source"], "epmc")
        self.assertEqual(r["doi"], "10.1126/sciadv.x")
        self.assertTrue(r["oa"])
        self.assertEqual(r["authors"], "A B, C D")
        self.assertNotIn("<h4>", r["abstract"])          # 摘要要剥标签
        txt = L.format_records(recs)
        self.assertIn("OA", txt)

    def test_08_oa_pdf_prefers_pmc(self):
        """全文三通道：arXiv 直接构造；PMC 有编号走 Europe PMC；否则再问 Unpaywall。"""
        from backend.domain import literature as L
        self.assertEqual(L.oa_pdf(arxiv_id="1801.00000"),
                         "https://arxiv.org/pdf/1801.00000")
        with mock.patch.object(L, "epmc_meta_by_doi", return_value={"pmcid": "PMC123"}):
            u = L.oa_pdf("10.1/x")
            self.assertIn("PMC123", u)
            self.assertTrue(u.endswith("/fullTextPDF"))
        with mock.patch.object(L, "epmc_meta_by_doi", return_value={}), \
             mock.patch.object(L, "_get_json", return_value={"best_oa_location": {}}):
            self.assertEqual(L.oa_pdf("10.1/x"), "")   # 无 OA 就该老实返回空


    def test_09_openalex_normalizes_and_restores_abstract(self):
        """OpenAlex：摘要存的是「词→位置」倒排索引，必须按位置拼回去；被引数要保住。"""
        from backend.domain import literature as L
        fake = {"meta": {"count": 2}, "results": [
            {"id": "https://openalex.org/W1",
             "doi": "https://doi.org/10.1103/PhysRev.74.328",
             "display_name": "Relativistic Rankine-Hugoniot Equations",
             "publication_year": 1948, "cited_by_count": 648,
             "authorships": [{"author": {"display_name": "A Taub"}}],
             "primary_location": {"source": {"display_name": "Physical Review"}},
             "abstract_inverted_index": {"Shock": [0], "waves": [1], "are": [2]},
             "topics": [{"display_name": "Shock physics"}]},
            {"id": "https://openalex.org/W2", "display_name": "T2",
             "publication_year": 2026, "cited_by_count": 5, "doi": None,
             "authorships": [], "primary_location": {}, "topics": []},
        ]}
        with mock.patch.object(L, "openalex_key", return_value="k"), \
             mock.patch.object(L, "_get_json", return_value=fake):
            recs = L.openalex_search("hugoniot", limit=5, sort="cited")
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0]["doi"], "10.1103/PhysRev.74.328")   # 去掉 https://doi.org/ 前缀
        self.assertEqual(recs[0]["abstract"], "Shock waves are")
        self.assertEqual(recs[0]["journal"], "Physical Review")
        self.assertEqual(recs[0]["cites"], 648)
        self.assertEqual(recs[0]["source"], "openalex")
        self.assertGreaterEqual(recs[0]["cites"], recs[1]["cites"])  # cited 模式必须降序
        self.assertIn("Re", L.format_records(recs))                  # 不抛错即可

    def test_10_openalex_without_key_says_so(self):
        """没配置 key 时不能假装查过——要直接报错，让上层提示用户。"""
        from backend.domain import literature as L
        with mock.patch.object(L, "openalex_key", return_value=""):
            with self.assertRaises(RuntimeError):
                L.openalex_search("hugoniot")

    def test_11_openalex_uses_title_abstract_filter(self):
        """必须用 title_and_abstract.search：用 search= 是全文检索，会把 FLASH/GRB 捞进来。"""
        from backend.domain import literature as L
        seen = {}

        def fake(url, params=None, timeout=0):
            seen.update(params or {})
            return {"meta": {"count": 0}, "results": []}
        with mock.patch.object(L, "openalex_key", return_value="k"), \
             mock.patch.object(L, "_get_json", side_effect=fake):
            L.openalex_search("shock, hugoniot: sound velocity", days=30, limit=5)
        self.assertNotIn("search", seen)
        self.assertIn("title_and_abstract.search:", seen.get("filter", ""))
        self.assertNotIn(",", seen["filter"].split(":", 1)[1].split(",")[0])  # 查询词里的逗号要清掉
        self.assertIn("from_publication_date:", seen.get("filter", ""))
        self.assertEqual(seen.get("api_key"), "k")

    def test_12_merge_keeps_cites_from_openalex(self):
        """同一篇先被 Crossref 命中（无被引数）、又被 OpenAlex 命中：去重后要补上被引数。"""
        from backend.domain import agent_tools as A
        from backend.domain import literature as L
        cr = [{"source": "crossref", "title": "Shock Hugoniot of Quartz",
               "doi": "10.1/x", "cites": 0, "abstract": ""}]
        oa = [{"source": "openalex", "title": "Shock Hugoniot of Quartz",
               "doi": "10.1/x", "cites": 77, "abstract": "full abstract"}]
        with mock.patch.object(L, "crossref_search", return_value=cr), \
             mock.patch.object(L, "arxiv_search", return_value=[]), \
             mock.patch.object(L, "europepmc_search", return_value=[]), \
             mock.patch.object(L, "openalex_search", return_value=oa):
            out = A.impl_search_online(query="shock hugoniot quartz", limit=3)
        self.assertEqual(out.count("Shock Hugoniot of Quartz"), 1)   # 去重
        self.assertIn("被引 77", out)                                # 被引数没丢
        self.assertIn("OpenAlex", out)                               # 头部说明四源


    def test_13_arxiv_uses_https_and_filters_by_days(self):
        """arXiv 走 http 会被 301，urllib 跟随后变 400（curl/PowerShell 不暴露）。
        另外每日追踪必须按 published 卡窗口，否则旧预印本会冒充新文献。"""
        from backend.domain import literature as L
        self.assertTrue(L.ARXIV.startswith("https://"))
        xml = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
               '<entry><id>http://arxiv.org/abs/2401.00001v1</id><title>Old shock Hugoniot</title>'
               '<published>2024-01-01T00:00:00Z</published><summary>old</summary></entry>'
               '<entry><id>http://arxiv.org/abs/2611.00002v1</id><title>New shock Hugoniot</title>'
               '<published>' + __import__("time").strftime("%Y-%m-%dT00:00:00Z") + '</published>'
               '<summary>new</summary></entry></feed>')
        with mock.patch.object(L, "_get", return_value=xml.encode()):
            a = L.arxiv_search("shock hugoniot", limit=5)
            b = L.arxiv_search("shock hugoniot", limit=5, days=30)
        self.assertEqual(len(a), 2)                      # 不限时间两条都要
        self.assertEqual([r["title"] for r in b], ["New shock Hugoniot"])   # 近 30 天只剩新的
        self.assertEqual(b[0]["arxiv"], "2611.00002v1")

    def test_14_digest_keeps_records_when_one_source_fails(self):
        """单个源抽风（Europe PMC 503）不能把整条订阅的候选吞掉，只加一句注。"""
        from backend.domain import literature as L
        txt = L.render_digest([{
            "watch": {"name": "冲击声速", "query": "shock hugoniot", "days": 7},
            "records": [{"title": "T1", "year": "2026", "journal": "J1",
                         "doi": "10.1/x", "source": "openalex", "cites": 5}],
            "error": "epmc: HTTP Error 503"}])
        self.assertIn("T1", txt)                 # 结果还在
        self.assertIn("部分源失败", txt)          # 但要说明
        self.assertIn("被引 5", txt)
        self.assertIn("OpenAlex", txt)           # 来源要标出来

    def test_15_arxiv_hits_without_date_are_kept(self):
        """arXiv 有些条目没 published，不该被日期窗口误杀。"""
        from backend.domain import literature as L
        xml = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
               '<entry><id>http://arxiv.org/abs/2601.00003v1</id><title>No date entry</title>'
               '<summary>x</summary></entry></feed>')
        with mock.patch.object(L, "_get", return_value=xml.encode()):
            recs = L.arxiv_search("hugoniot", limit=3, days=30)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["year"], "")


    def test_16_repository_venue_is_demoted_and_labelled(self):
        """OpenAlex 把 Zenodo/DOAJ 当期刊来源，结果「研究数据集」会顶在正经期刊前面。
        要降权，并且不能把 Zenodo 当成期刊名显示。"""
        from backend.domain import literature as L
        recs = [
            {"title": "Shock Hugoniot data set", "venue_type": "repository",
             "journal": "Zenodo (CERN European Organization for Nuclear Research)", "cites": 1},
            {"title": "Shock Hugoniot of quartz", "journal": "Physical Review B", "cites": 1},
        ]
        out = L._rerank(recs, "shock hugoniot")
        self.assertIn("Physical Review", out[0]["journal"])       # 正经期刊排前面
        self.assertEqual(L._venue(recs[0]), "预印/仓储（Zenodo）")
        self.assertEqual(L._venue(recs[1]), "Physical Review B")
        txt = L.format_records([recs[0]])
        self.assertIn("预印/仓储", txt)
        self.assertNotIn("CERN", txt)


    def test_17_pool_entry_shape(self):
        """检索记录 → 池条目：DOI 要有 doi: 前缀式 id、cite 带作者/期刊、主题与重要度要判出来。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        e = L._to_pool_entry({"source": "crossref", "title": "Shock Hugoniot of Quartz",
                              "authors": "A B、C D", "journal": "Physical Review B",
                              "year": "2026", "doi": "10.1/x", "cites": 7,
                              "abstract": "sound velocity of shocked quartz"},
                             query="shock hugoniot quartz")
        self.assertEqual(e["title"], "Shock Hugoniot of Quartz")
        self.assertEqual(e["doi"], "10.1/x")
        self.assertEqual(e["url"], "https://doi.org/10.1/x")
        self.assertIn("Physical Review B", e["cite"])
        self.assertIn("被引 7", e["cite"])
        self.assertIn("Crossref", e["note"])
        self.assertIn("shock hugoniot quartz", e["req"])   # 检索式单独存 req，不进 note
        self.assertNotIn("shock hugoniot quartz", e["note"])
        self.assertTrue(e["added"])
        self.assertEqual(D._pool_id(e), "doi:10.1/x")
        self.assertTrue(e["theme"])                       # 命中主题规则（声速/冲击波）
        self.assertIsInstance(e["imp"], int)
        # arXiv 没有 DOI，要走 arXiv 链接
        e2 = L._to_pool_entry({"source": "arxiv", "title": "T", "arxiv": "2611.00001",
                               "abstract": "a"})
        self.assertEqual(e2["url"], "https://arxiv.org/abs/2611.00001")
        self.assertEqual(D._pool_id(e2), "url:https://arxiv.org/abs/2611.00001")

    def test_18_pool_add_is_idempotent_and_keeps_feedback(self):
        """重复检索不能重复灌池，更不能把用户打的星冲掉。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        recs = [{"source": "crossref", "title": "Shock Hugoniot of Quartz", "doi": "10.1/x",
                 "authors": "A B", "journal": "PRB", "year": "2026", "abstract": "x"},
                {"source": "crossref", "title": "Sound Velocity in MgO", "doi": "10.1/y",
                 "authors": "C D", "journal": "PRL", "year": "2026", "abstract": "y"},
                {"source": "crossref", "title": "", "doi": "", "url": "", "abstract": ""}]
        n1 = L.pool_add(recs, query="shock", req="冲击声速")
        self.assertEqual(n1, 2)                         # 空标题/空链接的丢掉
        n2 = L.pool_add(recs, query="shock", req="冲击声速")
        self.assertEqual(n2, 0)                         # 第二次全重复
        D.update_pool_entry("doi:10.1/x", {"relevance": 5})
        L.pool_add(recs, query="shock", req="冲击声速")
        e = [x for x in D.load().get("pool", []) if x.get("id") == "doi:10.1/x"][0]
        self.assertEqual(e["rele"], 5)                  # 反馈没被冲掉
        self.assertEqual(e["status"], "pending")

    def test_19_mute_words_learns_from_low_ratings(self):
        """低分条目标题里反复出现的词要能反推成「跑偏词」，但检索式自己的词不能被封杀。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        pool = [
            {"id": "doi:1", "title": "Shock Hugoniot in Cosmology Expansion", "rele": 1},
            {"id": "doi:2", "title": "Cosmology Shock Hugoniot Revisited", "rele": 2},
            {"id": "doi:3", "title": "Cosmology Shock Wave in Early Universe", "rele": 1},
            {"id": "doi:4", "title": "Shock Hugoniot of Quartz", "rele": 4},
        ]
        with mock.patch.object(D, "load", return_value={"pool": pool}):
            muted = L.mute_words("shock hugoniot sound velocity")
        self.assertIn("cosmology", muted)
        self.assertNotIn("hugoniot", muted)            # 检索式要的词不能剔
        self.assertNotIn("shock", muted)
        # 低分条目不足 3 条时不该开学习
        with mock.patch.object(D, "load", return_value={"pool": pool[:1]}):
            self.assertEqual(L.mute_words("shock hugoniot"), [])
        kept = L._apply_mute([{"title": "Cosmology shock"}, {"title": "Shock Hugoniot of Fe"}],
                             ["cosmology"])
        self.assertEqual(len(kept), 1)

    def test_20_days_from_text(self):
        """检索需求的自然语言要能抠出时间窗口，抠不到给默认。"""
        from backend.domain import literature as L
        self.assertEqual(L.days_from_text("最近两周的 MgO 声速文章"), 14)
        self.assertEqual(L.days_from_text("近 30 天的冲击波文献"), 30)
        self.assertEqual(L.days_from_text("last 3 weeks shock"), 21)
        self.assertEqual(L.days_from_text("过去一个月"), 30)
        self.assertEqual(L.days_from_text("帮我找 MgO 声速"), 30)     # 默认
        self.assertEqual(L.days_from_text("近 999 天"), 365)          # 上限

    def test_21_run_daily_reads_search_requests_and_fills_pool(self):
        """速记里「检索需求」要驱动每日任务，结果落池——旧版就是这条链。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        recs = [{"source": "openalex", "title": "Sound Velocity and Melting of CaSiO3",
                 "doi": "10.1029/2026jb034415", "authors": "Ye Wu", "journal": "JGR",
                 "year": "2026", "abstract": "shock sound velocity", "cites": 1}]
        reqs = [{"ts": "2026-11-24 20:10", "text": "MgO sound velocity shock 最近两周"}]
        with mock.patch.object(L, "watches", return_value=[]), \
             mock.patch.object(L, "search_requests", return_value=reqs), \
             mock.patch.object(L, "run_watch", return_value={
                 "watch": {"id": "req:1", "name": "x", "query": reqs[0]["text"]},
                 "records": recs, "error": "", "muted": []}), \
             mock.patch.object(L, "digest_dir", return_value=_ROOT):
            r = L.run_daily()
        self.assertEqual(r["ran"], 1)
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["pool_added"], 1)
        e = [x for x in D.load().get("pool", []) if x.get("id") == "doi:10.1029/2026jb034415"]
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["kind"], "search")
        self.assertIn("MgO", e[0]["req"])              # 记住是哪条需求搜出来的

    def test_23_is_query_like_separates_tasks_from_queries(self):
        """检索需求里混着「长期检索线」「建主题」「整理入库」这种作业指令，
        当 query 直接丢给 Crossref 只会跑偏，必须交给 AI 处理。"""
        from backend.domain import literature as L
        ok = ["MgO sound velocity shock 最近两周",
              "VISAR spatial resolution sound velocity",
              "double shock impedance matching"]
        task = ["【长期检索线｜奠基与高被引经典】检索最新文献之外，同时纳入各主题的高被引文献",
                "新增一个主题用于检索 double shock 相关的文献，帮我整理入库",
                "这个里面是我写的文章，需要把 X射线照相列为一个新的主题",
                "帮我检索一下石英的原子液体和分子液体转变的点，把相关文章和结论告诉我。",
                "深度展开网络超快 VISAR 速度场重建"]
        for t in ok:
            self.assertTrue(L.is_query_like(t), t)
        for t in task:
            self.assertFalse(L.is_query_like(t), t)

    def test_24_daily_skips_task_like_requests(self):
        """长指令不自动跑，但要在返回值里报出来，别让用户以为被吞了。"""
        from backend.domain import literature as L
        reqs = [{"ts": "1", "text": "【长期检索线】不透明度相关：extFPMD 计算、光谱方法"},
                {"ts": "2", "text": "新增一个主题用于检索 double shock 相关的文献，帮我整理入库"}]
        with mock.patch.object(L, "watches", return_value=[]), \
             mock.patch.object(L, "search_requests", return_value=reqs), \
             mock.patch.object(L, "digest_dir", return_value=_ROOT):
            r = L.run_daily()
        self.assertEqual(r["ran"], 0)
        self.assertEqual(r["need_ai"], 2)
        self.assertIn("作业指令", r["msg"])

    def test_22_pool_mark_writes_back(self):
        """AI 代用户标记（打星/DOI 错/下载失败/批注）要落在同一份池数据上。"""
        from backend.domain import agent_tools as A
        from backend.domain import data as D
        from backend.domain import literature as L
        L.pool_add([{"source": "crossref", "title": "Shock Hugoniot of Quartz", "doi": "10.1/z",
                     "abstract": "a"}], query="q")
        out = A.impl_pool_mark(pid="doi:10.1/z", relevance=2, dl_fail="1",
                               comment="机构订不上")
        self.assertIn("已更新", out)
        e = [x for x in D.load().get("pool", []) if x.get("id") == "doi:10.1/z"][0]
        self.assertEqual(e["rele"], 2)
        self.assertTrue(e["dl_fail"])
        self.assertEqual(e["comment"], "机构订不上")
        txt = A.impl_pool_list(scope="fail")
        self.assertIn("Shock Hugoniot of Quartz", txt)
        self.assertIn("下载失败", txt)

    # ------------------------------------------------ 0.9.6：归档 + 一键取全文

    def test_25_pool_archive_stale_spares_feedback(self):
        """长期不打分的候选要能归档，但已评分 / 刚进来的 / 数据本身都不能动。"""
        from datetime import datetime, timedelta

        from backend.domain import data as D
        from backend.domain import literature as L
        L.pool_add([
            {"source": "crossref", "title": "Untouched Old Candidate", "doi": "10.9/arc1"},
            {"source": "crossref", "title": "Rated Old Candidate", "doi": "10.9/arc2"},
            {"source": "crossref", "title": "Fresh Candidate", "doi": "10.9/arc3"},
        ], query="q")
        D.update_pool_entry("doi:10.9/arc2", {"relevance": 4})
        old = (datetime.now() - timedelta(days=120)).strftime("%Y-%m-%d")
        with D._lock:
            doc = D.load()
            for e in doc["pool"]:
                if e["id"] in ("doi:10.9/arc1", "doi:10.9/arc2"):
                    e["added"] = old
            D._save_locked(doc)

        res = D.archive_stale(90)
        self.assertGreaterEqual(res["archived"], 1)
        self.assertEqual(res["days"], 90)
        e1 = D.get_pool_entry("doi:10.9/arc1")
        self.assertTrue(e1.get("archived"))               # 老 + 未评分 → 归档
        self.assertEqual(e1["archived_by"], "stale:90d")
        self.assertEqual(e1["rele"], 0)                   # 归档不动评分
        self.assertEqual(e1["status"], "pending")         # 也不是「已下载」
        self.assertTrue(D.get_pool_entry("doi:10.9/arc2").get("archived") is None)  # 已评分不动
        self.assertTrue(D.get_pool_entry("doi:10.9/arc3").get("archived") is None)  # 今天的更不动
        # 已下载 / 已标下载失败的也不该被归档盖掉
        D.update_pool_entry("doi:10.9/arc3", {"dl_fail": True})
        with D._lock:
            doc = D.load()
            for e in doc["pool"]:
                if e["id"] == "doi:10.9/arc3":
                    e["added"] = old
            D._save_locked(doc)
        D.archive_stale(90)
        self.assertFalse(D.get_pool_entry("doi:10.9/arc3").get("archived"))

    def test_26_pool_unarchive_roundtrip(self):
        """归档只打标记，要能单条撤销，也要能一键全部撤销。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        L.pool_add([{"source": "crossref", "title": "Archivable", "doi": "10.9/arc4"}],
                   query="q")
        D.update_pool_entry("doi:10.9/arc4", {"archived": True, "archived_by": "manual"})
        self.assertTrue(D.get_pool_entry("doi:10.9/arc4").get("archived"))
        D.update_pool_entry("doi:10.9/arc4", {"archived": False})
        self.assertNotIn("archived", D.get_pool_entry("doi:10.9/arc4"))
        self.assertNotIn("archived_ts", D.get_pool_entry("doi:10.9/arc4"))
        D.update_pool_entry("doi:10.9/arc4", {"archived": True})
        self.assertGreaterEqual(D.unarchive_all()["unarchived"], 1)
        self.assertNotIn("archived", D.get_pool_entry("doi:10.9/arc4"))

    def test_27_entry_ids_parses_arxiv_and_epmc(self):
        """池条目的 DOI/URL 里要能抠出 arXiv id 与 Europe PMC 源号，否则取全文中途就断了。"""
        from backend.domain import literature as L
        e = L.entry_ids({"doi": "10.48550/arXiv.2611.01234",
                         "url": "https://doi.org/10.48550/arXiv.2611.01234"})
        self.assertEqual(e["arxiv"], "2611.01234")
        e = L.entry_ids({"url": "https://arxiv.org/abs/2411.09876v2"})
        self.assertEqual(e["arxiv"], "2411.09876")        # 带版本号也要认
        e = L.entry_ids({"url": "https://europepmc.org/article/MED/38123456",
                         "doi": "10.1/x"})
        self.assertEqual(e["epmc_src"], "MED")
        self.assertEqual(e["epmc_id"], "38123456")
        e = L.entry_ids({"url": "https://doi.org/10.1/y"})
        self.assertEqual(e["arxiv"], "")
        self.assertEqual(e["epmc_src"], "")

    def test_28_fetch_entry_pdf_guards(self):
        """取全文的三道前置：查无条目、已入库、没有可用标识——都要就地拦住，不打网络。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        with self.assertRaises(ValueError) as cm:
            L.fetch_entry_pdf("doi:10.9/not-exist")
        self.assertIn("池里没有这条", str(cm.exception))

        L.pool_add([{"source": "crossref", "title": "Already In", "doi": "10.9/arc5"}],
                   query="q")
        D.update_pool_entry("doi:10.9/arc5", {"status": "downloaded", "file": "x.pdf"})
        r = L.fetch_entry_pdf("doi:10.9/arc5")
        self.assertTrue(r["already"])
        self.assertIn("x.pdf", r["message"])

        L.pool_add([{"source": "crossref", "title": "No Ident",
                     "url": "https://example.org/no-ident"}], query="q")
        with self.assertRaises(ValueError) as cm2:
            L.fetch_entry_pdf("url:https://example.org/no-ident")
        self.assertIn("没有 DOI", str(cm2.exception))

    def test_29_download_bytes_rejects_html(self):
        """出版社付费墙回的是 200 的 HTML 错误页——不能当 PDF 存进库。"""
        from backend.domain import literature as L

        class _Resp:
            def __init__(self, data):
                self.data = data

            def read(self, n=-1):
                chunk, self.data = self.data[:n], self.data[n:]
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        pdf = b"%PDF-1.4\n" + b"x" * 40000
        with mock.patch.object(L.urllib.request, "urlopen", return_value=_Resp(pdf)):
            self.assertTrue(L.download_bytes("https://example.org/a.pdf").startswith(b"%PDF"))
        with mock.patch.object(L.urllib.request, "urlopen",
                               return_value=_Resp(b"<html>paywall</html>" * 1200)):
            with self.assertRaises(ValueError) as cm:
                L.download_bytes("https://example.org/a.pdf")
            self.assertIn("不是 PDF", str(cm.exception))
        with mock.patch.object(L.urllib.request, "urlopen",
                               return_value=_Resp(b"%PDF-1.4\n" + b"x" * 5000)):
            with self.assertRaises(ValueError) as cm2:
                L.download_bytes("https://example.org/short.pdf")
            self.assertIn("文件过小", str(cm2.exception))

    def test_30_receive_bytes_shares_intake_path(self):
        """取全文字节流必须走和拖拽入库同一条链：落 _待分类 + 建题录 + 按 DOI 核销池条目。"""
        from backend.domain import data as D
        from backend.domain import intake
        from backend.domain import literature as L
        blob = (_FIX / "paper_text.pdf").read_bytes()
        self.assertTrue(blob.startswith(b"%PDF"))
        L.pool_add([{"source": "crossref", "title": "Shock Hugoniot of Quartz",
                     "doi": "10.9/arc6"}], query="q")
        with mock.patch.object(refs, "pdf_extract",
                               return_value={"doi": "10.9/arc6", "arxiv": ""}):
            r = intake.receive_bytes(blob, "从池下载的论文.pdf")
        self.assertTrue(r["file"].endswith(".pdf"))
        self.assertTrue((_LIB / "文献PDF" / "_待分类" / r["file"]).is_file())
        self.assertEqual(D.get_pool_entry("doi:10.9/arc6")["status"], "downloaded")
        self.assertEqual(D.get_pool_entry("doi:10.9/arc6")["file"], r["file"])
        self.assertIn("文献PDF", r["path"].replace("\\", "/"))
        with self.assertRaises(ValueError):
            intake.receive_bytes(b"<html/>" * 3000, "假的.pdf")

    def test_36_urlguard_allows_proxy_fake_ip(self):
        """代理 fake-ip（198.18/15）必须放行，真实内网仍然拦。

        2026-11-25 实测：开着 Clash 时 api.crossref.org 解析成 198.18.0.118，
        urlguard 判成「内网/保留地址」，refs.crossref 全线失败 —— 所有入库文献
        的题录都补不全（citekey 退化成标题首词）。
        """
        from backend import urlguard
        self.assertFalse(urlguard._bad_ip("198.18.0.118"))
        self.assertFalse(urlguard._bad_ip("198.19.255.254"))
        for ip in ("192.168.1.1", "10.0.0.5", "127.0.0.1",
                   "169.254.1.1", "100.64.0.1", "0.0.0.0"):
            self.assertTrue(urlguard._bad_ip(ip), "%s 应被拒绝" % ip)

    def test_37_paywalled_error_is_not_reported_as_missing_id(self):
        """有 DOI 但查不到 OA，不能报「没有 DOI / arXiv / PMC 标识」。

        这句话会让人以为池条目缺字段去修数据，而真实原因是付费墙。
        """
        from backend.domain import literature as L
        L.pool_add([{"source": "crossref", "title": "Paywalled Paper",
                     "doi": "10.1063/1.4955245"}], query="q")
        with mock.patch.object(L, "oa_pdf", return_value=""):
            with self.assertRaises(ValueError) as cm:
                L.fetch_entry_pdf("doi:10.1063/1.4955245")
        msg = str(cm.exception)
        self.assertIn("有 DOI", msg)
        self.assertNotIn("没有 DOI", msg)

    def test_38_safe_name_keeps_title_with_slash(self):
        """标题里的 `/` 不能被当成路径切分（2026-11-25 批量取全文踩到）。

        旧实现先 basename 再替换非法字符，于是
        「温稠密物质电子密度响应综述（RPA/局域场修正/TDDFT/PIMC）」
        入库后只剩「PIMC）.pdf」；「碳五相（金刚石/BC8/液体）」只剩「液体）.pdf」。
        真路径仍须取末段；长名截断必须保住 .pdf。
        """
        from backend.domain import intake
        title = "温稠密物质电子密度响应综述（RPA/局域场修正/TDDFT/PIMC）"
        for fn in (intake._safe_name(title), refs._safe_pdf_name(title)):
            self.assertIn("温稠密物质", fn)
            self.assertIn("PIMC", fn)
            self.assertNotIn("/", fn)
            self.assertTrue(fn.endswith(".pdf"))
        for fn in (intake._safe_name(r"D:\tmp\a.pdf"), refs._safe_pdf_name("dir/a.pdf")):
            self.assertEqual(fn, "a.pdf")
        long_name = intake._safe_name("碳" * 200)
        self.assertTrue(long_name.endswith(".pdf"))
        self.assertLessEqual(len(long_name), 150)
        self.assertGreater(len(long_name), 100)

    def test_39_atomic_write_survives_concurrent_writers(self):
        """并发写同一份 JSON：tmp 名不能撞，失败不能留残骸。

        2026-11-25 事故：桌面主进程与批量脚本同时写 userdata.json，
        固定名 .tmp 互相覆盖，os.replace 报 [WinError 5] 拒绝访问。
        """
        from backend.domain import data as D
        from concurrent.futures import ThreadPoolExecutor
        target = str(Path(D.DATA_DIR) / "_probe_atomic.json")
        errors = []

        def w(i):
            try:
                D.atomic_write_text(target, json.dumps({"i": i}, ensure_ascii=False))
            except Exception as ex:      # noqa: BLE001 —— 收集所有异常用于断言
                errors.append(repr(ex))

        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(w, range(48)))
        self.assertEqual(errors, [])
        self.assertIn("i", json.loads(Path(target).read_text(encoding="utf-8")))
        leftovers = [f for f in os.listdir(D.DATA_DIR) if f.startswith("_probe_atomic.json.tmp")]
        self.assertEqual(leftovers, [], "临时文件必须自行清理")
        os.remove(target)

    def test_35_known_doi_backfills_title_record(self):
        """预印本首页抽不出出版社 DOI：池页带来的 known_doi 必须进题录。

        2026-11-24 实测踩到：OSHR/arXiv 预印本首页只有报告号与 arXiv 号，pdf_extract
        返回空，题录就没 DOI，citekey 退化成标题首词（characterizing / shock）。
        """
        from backend.domain import data as D
        from backend.domain import intake
        from backend.domain import literature as L
        blob = (_FIX / "paper_text.pdf").read_bytes()
        L.pool_add([{"source": "crossref", "title": "Precompressed Materials EOS",
                     "doi": "10.1063/1.5060732"}], query="q")
        with mock.patch.object(refs, "pdf_extract", return_value={}):
            r = intake.receive_bytes(blob, "预印本没有 DOI.pdf", online=False,
                                     known_doi="10.1063/1.5060732")
        rec = refs.load()["files"][r["file"]]
        self.assertEqual(rec.get("doi"), "10.1063/1.5060732")
        self.assertEqual(r.get("doi"), "10.1063/1.5060732")
        # pool 也被这条 known_doi 核销掉，两处不能各用一套
        self.assertEqual(D.get_pool_entry("doi:10.1063/1.5060732")["status"], "downloaded")

    def test_31_fetch_entry_pdf_settles_arxiv_entry(self):
        """arXiv 候选没有 DOI——下载完必须按 arXiv 号核销，否则会一直赖在「池中」。"""
        from backend.domain import data as D
        from backend.domain import literature as L
        blob = (_FIX / "paper_text.pdf").read_bytes()
        L.pool_add([{"source": "arxiv", "title": "Shock Sound Velocity Preprint",
                     "arxiv": "2611.99999", "abstract": "a"}], query="q")
        pid = "url:https://arxiv.org/abs/2611.99999"
        self.assertEqual(D.get_pool_entry(pid)["status"], "pending")
        with mock.patch.object(L, "download_bytes", return_value=blob), \
             mock.patch.object(refs, "pdf_extract", return_value={"doi": "", "arxiv": ""}):
            r = L.fetch_entry_pdf(pid)
        self.assertTrue(r["ok"])
        self.assertEqual(r["open_source"], "arXiv")        # 第一通道就该命中
        self.assertTrue((_LIB / "文献PDF" / "_待分类" / r["file"]).is_file())
        e = D.get_pool_entry(pid)
        self.assertEqual(e["status"], "downloaded")
        self.assertEqual(e["file"], r["file"])             # 「已入库」要能显示文件名

    def test_32_watch_sources_run_concurrently(self):
        """四源必须并发：串行时 Europe PMC 一次 20 秒超时就能把整条订阅拖到 20–35 秒。"""
        from backend.domain import literature as L

        def _slow(tag):
            def _f(*a, **kw):
                time.sleep(0.35)
                return [{"title": "T %s" % tag, "doi": "10.9/" + tag}]
            return _f

        def _boom(*a, **kw):
            raise RuntimeError("503 Service Unavailable")

        w = {"id": "w-test", "name": "x", "query": "shock hugoniot", "days": 7,
             "source": "all"}
        with mock.patch.object(L, "crossref_search", side_effect=_slow("c")), \
             mock.patch.object(L, "arxiv_search", side_effect=_slow("a")), \
             mock.patch.object(L, "europepmc_search", side_effect=_slow("e")), \
             mock.patch.object(L, "openalex_key", return_value="key"), \
             mock.patch.object(L, "openalex_search", side_effect=_slow("o")):
            t0 = time.time()
            r = L.run_watch(dict(w))
            dt = time.time() - t0
        self.assertEqual(len(r["records"]), 4)             # 四源结果一条不少
        self.assertLess(dt, 1.0)                           # 串行要 1.4s，并发约 0.35s

        # 单源 503 只影响自己，另外两源照常返回，错误记在 error 里
        with mock.patch.object(L, "crossref_search", side_effect=_slow("c")), \
             mock.patch.object(L, "arxiv_search", side_effect=_slow("a")), \
             mock.patch.object(L, "europepmc_search", side_effect=_boom), \
             mock.patch.object(L, "openalex_key", return_value=""):
            r2 = L.run_watch(dict(w))
        self.assertEqual(len(r2["records"]), 2)
        self.assertIn("epmc", r2["error"])

        # 单源订阅不该被塞进别的源
        with mock.patch.object(L, "crossref_search", side_effect=_slow("c")), \
             mock.patch.object(L, "arxiv_search", side_effect=_boom), \
             mock.patch.object(L, "europepmc_search", side_effect=_boom), \
             mock.patch.object(L, "openalex_key", return_value=""):
            r3 = L.run_watch(dict(w, source="crossref"))
        self.assertEqual(len(r3["records"]), 1)
        self.assertEqual(r3["error"], "")

    def test_33_apply_bounds_cuts_or_semantics_noise(self):
        """Crossref 是 OR 语义：命中一个通用词就召回。must / must_all / drop 是硬闸门。"""
        from backend.domain import literature as L
        recs = [
            {"title": "VISAR measurement of shock velocity", "abstract": ""},
            {"title": "Nyheter i GOLD 2026 visar vagen", "abstract": ""},
            {"title": "Corneal opacity in familial plasma cholesterol", "abstract": ""},
            {"title": "Dense plasma opacity via multiple scattering", "abstract": ""},
            {"title": "Radiation hydrodynamics of star-disc collisions", "abstract": ""},
        ]
        # 单词 must 挡不住同形词（visar 在瑞典语里是「显示」）——这正是要配 drop 的原因
        self.assertEqual(len(L._apply_bounds(recs, must=["visar"])), 2)
        self.assertEqual(len(L._apply_bounds(recs, must=["visar"], drop=["nyheter"])), 1)
        kept = L._apply_bounds(recs, must_all=["opacity", "plasma"],
                               drop=["corneal", "cholesterol"])
        self.assertEqual([r["title"] for r in kept],
                         ["Dense plasma opacity via multiple scattering"])
        self.assertEqual(len(L._apply_bounds(recs, drop=["star", "stellar"])), 4)
        self.assertEqual(len(L._apply_bounds(recs)), 5)        # 不传约束就原样返回

    def test_34_add_watch_persists_sort_and_zero_days(self):
        """days=0 = 不卡时间窗（挖经典）；sort=cited 必须落盘，否则下次读回来丢掉。"""
        from backend.domain import literature as L
        w = L.add_watch("ext-FPMD", days=0, name="t34", sort="cited",
                        must=["ext-fpmd"], drop=["ext js"])
        self.assertEqual(w["days"], 0)
        self.assertEqual(w["sort"], "cited")
        self.assertEqual(w["must"], ["ext-fpmd"])
        got = [x for x in L.watches() if x["id"] == w["id"]][0]
        self.assertEqual(got["sort"], "cited")
        self.assertEqual(got["days"], 0)
        self.assertTrue(L.remove_watch(w["id"]))


async def _deny(rt, name, args, say=""):
    return False


async def _allow(rt, name, args, say=""):
    return True


def _clean():
    try:
        _TMP.cleanup()
    except Exception:
        pass


if __name__ == "__main__":
    import atexit
    atexit.register(_clean)
    unittest.main(verbosity=2)
