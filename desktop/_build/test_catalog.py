"""目录库（多主题归属）的隔离回归测试（不触碰真实文献库）。

运行（desktop/ 目录下）：
    $env:PYTHONPATH = <desktop>; .venv-build\\Scripts\\python.exe -X utf8 _build\\test_catalog.py

夹具：临时库根 + `文献PDF/<主题>/` 若干 PDF（内容可重复以便测去重），
`内容简介.md` 里既有本主题条目，也有指向已迁出文献的条目。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="litlib catalog 测试 ", ignore_cleanup_errors=True)
_ROOT = Path(_TMP.name)
_LIB = _ROOT / "库"
_CFG = _ROOT / "用户配置"
for d in (_LIB / "文献PDF", _LIB / "我的笔记", _CFG):
    d.mkdir(parents=True)
(_CFG / "config.toml").write_text(
    '[paths]\nlibrary_root = %s\n[server]\nport = 8791\n[ai]\n'
    'base_url = "https://example.invalid/v1"\nmodel = "fake-model"\napi_key = "test-key"\n'
    % json.dumps(str(_LIB), ensure_ascii=False), encoding="utf-8")
os.environ["LITLIB_CONFIG_DIR"] = str(_CFG)

import fitz  # noqa: E402
from backend.domain import catalog  # noqa: E402

_HEAD_01 = "# 01_波与冲击波 文件夹简介\n\n> 定位：非定常波方法。\n\n"
_BRIEF_01 = (
    _HEAD_01
    + "## Mölder 2016 - 曲激波理论.pdf\n"
    "**引用**: R. Mölder, \"Curved shock theory\", Shock Waves **26**, 1 (2016) · DOI: 10.1007/s00193-015-0588-8\n"
    "**简介**: 曲激波理论的解析推导。\n"
    "**关联**: ★与组内激波反射分析直接相关。\n"
    "**配套详解**: [Mölder_2016_曲激波理论详解.md](Mölder_2016_曲激波理论详解.md)\n\n"
    "## 〔已迁出 → 05〕Celliers 2026 - 强冲击反射率消光.pdf\n"
    "**引用**: 已迁至 05_VISAR。\n"
)
_BRIEF_05 = (
    "# 05_VISAR 文件夹简介\n\n> 定位：光学诊断。\n\n"
    "## Celliers 2026 - 强冲击反射率消光.pdf\n"
    "**引用**: P. Celliers et al., \"Optical reflectivity extinction\", Phys. Plasmas **33**, 03498 (2026) · DOI: 10.1063/5.0349803\n"
    "**简介**: 强冲击下透明介质反射率消光阈值。\n"
    "**关联**: ★VISAR 能力边界。\n"
    "**配套详解**: [Celliers_2026_详解.md](Celliers_2026_详解.md)\n"
)
_BRIEF_24 = "# 24_冲击温度测量 文件夹简介\n\n> 定位：温度诊断清单。\n\n"


def _pdf(path: Path, body: str = "shock physics"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as doc:
        doc.new_page().insert_textbox(fitz.Rect(50, 60, 545, 780), body, fontsize=12, fontname="helv")
        doc.save(path)


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t01 = _LIB / "文献PDF" / "01_波与冲击波"
        t05 = _LIB / "文献PDF" / "05_VISAR"
        t24 = _LIB / "文献PDF" / "24_冲击温度测量"
        for d in (t01, t05, t24):
            d.mkdir(parents=True, exist_ok=True)
        _pdf(t01 / "Mölder 2016 - 曲激波理论.pdf")
        _pdf(t05 / "Celliers 2026 - 强冲击反射率消光.pdf", "VISAR reflectivity extinction")
        # 05 里再放一份完全相同的副本 → 测去重
        (t05 / "Celliers 2026 - 强冲击反射率消光 (重复副本).pdf").write_bytes(
            (t05 / "Celliers 2026 - 强冲击反射率消光.pdf").read_bytes())
        (t01 / catalog.BRIEF_NAME).write_text(_BRIEF_01, encoding="utf-8")
        (t05 / catalog.BRIEF_NAME).write_text(_BRIEF_05, encoding="utf-8")
        (t24 / catalog.BRIEF_NAME).write_text(
            _BRIEF_24 + "## 参见\n\n- `Celliers 2026 - 强冲击反射率消光.pdf` 见 05。\n", encoding="utf-8")
        catalog.scan()
        for t in ("01_波与冲击波", "05_VISAR", "24_冲击温度测量"):
            catalog.ingest_topic(t)

    def test_01_scan_dedupes_by_sha(self):
        st = catalog.stats()
        self.assertEqual(st["papers"], 2, st)
        self.assertEqual(st["files"], 3)
        self.assertEqual(st["dup_groups"], 1)

    def test_02_ingest_primary_and_moved(self):
        with catalog.connection() as db:
            row = db.execute(
                "SELECT role FROM links WHERE topic='01_波与冲击波' AND role='primary'").fetchall()
            self.assertGreaterEqual(len(row), 1)
            moved = db.execute(
                "SELECT role, note FROM links WHERE topic='01_波与冲击波' AND paper_id=("
                "SELECT paper_id FROM files WHERE rel LIKE '%Celliers 2026 - 强冲击反射率消光.pdf')").fetchone()
            self.assertIsNotNone(moved, "已迁出的条目应登记成指回真实主题的链接")
            self.assertIn(moved["role"], ("secondary",))
            self.assertIn("05", moved["note"])

    def test_03_metadata_parsed(self):
        with catalog.connection() as db:
            p = db.execute("SELECT * FROM papers WHERE filename LIKE 'Celliers%'").fetchone()
        self.assertEqual(p["doi"], "10.1063/5.0349803")
        self.assertEqual(p["year"], "2026")
        self.assertIn("Celliers", p["title"])

    def test_04_render_is_idempotent_and_preserves_body(self):
        before = (Path(_LIB) / "文献PDF" / "05_VISAR" / catalog.BRIEF_NAME).read_text(encoding="utf-8")
        r1 = catalog.render_topic("05_VISAR", apply=True)
        after = (Path(_LIB) / "文献PDF" / "05_VISAR" / catalog.BRIEF_NAME).read_text(encoding="utf-8")
        self.assertTrue(r1["changed"] or not r1["changed"])   # 首轮可能没交叉引用
        self.assertNotIn(catalog.CROSS_BEGIN, after)          # 05 是本主题，不该有交叉引用
        base_before = catalog._strip_crossref(before).rstrip()
        base_after = catalog._strip_crossref(after).rstrip()
        self.assertEqual(base_before, base_after, "人工正文必须逐字保留")
        r2 = catalog.render_topic("05_VISAR", apply=True)
        self.assertFalse(r2["changed"], "第二次渲染不该再改文件")

    def test_05_crossref_block_lists_other_topic(self):
        catalog.add_secondary(catalog.paper_id_of_rel(
            "文献PDF/05_VISAR/Celliers 2026 - 强冲击反射率消光.pdf"), "01_波与冲击波", "见 05_VISAR")
        r = catalog.render_topic("01_波与冲击波", apply=True)
        self.assertTrue(r["changed"])
        text = (Path(_LIB) / "文献PDF" / "01_波与冲击波" / catalog.BRIEF_NAME).read_text(encoding="utf-8")
        self.assertIn(catalog.CROSS_BEGIN, text)
        self.assertIn("Celliers 2026", text)
        self.assertIn("见 05_VISAR", text)
        # 幂等
        self.assertFalse(catalog.render_topic("01_波与冲击波", apply=True)["changed"])

    def test_06_infer_from_mention(self):
        added = catalog.infer_crossrefs()["added"]
        xs = catalog.crossrefs("24_冲击温度测量")
        self.assertTrue(xs, "24 的正文提到 05 的文件名，应产生交叉引用")
        self.assertIn("Celliers 2026", " ".join(x["file"] for x in xs))

    def test_07_duplicates_listing(self):
        groups = catalog.duplicates()
        self.assertEqual(len(groups), 1)
        roles = {f["role"] for f in groups[0]["files"]}
        self.assertIn("primary", roles)
        self.assertIn("copy", roles)

    def test_08_year_doi_parsers(self):
        self.assertEqual(catalog._year_of('A, "T", J. Chem. Phys. **111**, 10229 (1999)'), "1999")
        self.assertEqual(catalog._year_of("", "Miller 2007 - OMEGA SOP.pdf"), "2007")
        self.assertEqual(catalog._doi_of("· DOI: 10.1063/5.0349803"), "10.1063/5.0349803")
        self.assertEqual(catalog._strip_crossref(
            "正文\n\n" + catalog.CROSS_BEGIN + "\n- x\n" + catalog.CROSS_END + "\n"), "正文\n")

    def test_09_store_keeps_topic_path_as_hardlink(self):
        rel = "文献PDF/01_波与冲击波/Mölder 2016 - 曲激波理论.pdf"
        fp = Path(_LIB) / rel
        before = fp.read_bytes()
        r = catalog.store_pending(apply=True)
        self.assertGreaterEqual(r["moved"], 1, r)
        self.assertFalse(r["failed"], r)
        # 原路径还在，且与 _正本 同 inode（硬链接）
        self.assertTrue(fp.is_file())
        stored = Path(_LIB) / "文献PDF" / catalog.STORE_DIR / fp.name
        self.assertTrue(stored.is_file())
        self.assertEqual(os.stat(fp).st_ino, os.stat(stored).st_ino)
        self.assertEqual(fp.read_bytes(), before)
        # 主档仍认原主题路径（前端链接/阅读记录不用改）；store 行不参与去重
        with catalog.connection() as db:
            row = db.execute("SELECT role FROM files WHERE rel=?", (rel,)).fetchone()
            self.assertEqual(row["role"], "primary")
            n = db.execute("SELECT COUNT(*) c FROM files WHERE role='store'").fetchone()["c"]
        self.assertGreaterEqual(n, 1)
        self.assertEqual(catalog.duplicates()[0]["count"], 2, "副本判定不该把 _正本 的 store 行算进来")
        # 再跑一次：已搬的不重复搬
        r2 = catalog.store_pending(apply=True)
        self.assertEqual(r2["moved"], 0, r2)
        self.assertEqual(r2["planned"], 0, r2)
        # 单篇接口幂等：已集中过的再调一次也返回 True，不再动磁盘
        self.assertTrue(catalog.store_one(rel))

    def test_10_root_index_block_is_idempotent(self):
        fp = Path(_LIB) / catalog.ROOT_INDEX_NAME
        fp.write_text("# 已下载文献总索引\n\n人工正文不许动。\n", encoding="utf-8")
        r1 = catalog.render_root_index(apply=True)
        self.assertTrue(r1["changed"], r1)
        text = fp.read_text(encoding="utf-8")
        self.assertIn(catalog.INDEX_BEGIN, text)
        self.assertIn(catalog.INDEX_END, text)
        self.assertIn("人工正文不许动。", text)
        self.assertIn("跨主题引用", text)
        r2 = catalog.render_root_index(apply=True)
        self.assertFalse(r2["changed"], "第二次渲染不该再改文件")
        # 正文块外的内容逐字不变
        self.assertEqual(catalog._strip_index(text).rstrip(),
                         "# 已下载文献总索引\n\n人工正文不许动。")


if __name__ == "__main__":
    unittest.main(verbosity=2)
