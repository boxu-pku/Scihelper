"""每日检索订阅/范围学习的隔离回归测试（不触碰真实订阅与文献库）。

运行（desktop/ 目录下）：
    $env:PYTHONPATH = <desktop>; .venv-build\\Scripts\\python.exe -X utf8 _build\\test_literature_scope.py
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.TemporaryDirectory(prefix="litlib daily 测试 ", ignore_cleanup_errors=True)
_ROOT = Path(_TMP.name)
_LIB = _ROOT / "库"
_CFG = _ROOT / "用户配置"
for d in (_LIB / "文献PDF" / "10_测试主题", _LIB / "我的笔记", _CFG):
    d.mkdir(parents=True)
(_CFG / "config.toml").write_text(
    '[paths]\nlibrary_root = %s\n[server]\nport = 8795\n'
    % json.dumps(str(_LIB), ensure_ascii=False), encoding="utf-8")
os.environ["LITLIB_CONFIG_DIR"] = str(_CFG)

from backend.domain import literature  # noqa: E402

_BRIEF = """# 10_测试主题 文件夹简介

## Li 2018 - 石英声速.pdf
**引用**: Mu Li et al., "Continuous Sound Velocity Measurements along the Shock Hugoniot Curve of Quartz", *Phys. Rev. Lett.* (2018)
**简介**: 线成像 VISAR 测石英声速。

## Shu 2021 - 水声速.pdf
**引用**: Hua Shu et al., "Measurement of the sound velocity of shock compressed water", *Sci. Rep.* (2021)

## Wicks 2024 - MgO 相变.pdf
**引用**: J. K. Wicks et al., "B1-B2 transition in shock-compressed MgO", *Sci. Adv.* (2024)
"""
(_LIB / "文献PDF" / "10_测试主题" / "内容简介.md").write_text(_BRIEF, encoding="utf-8")

_POOL = [
    {"title": "Sound velocity of polystyrene at high pressure", "req": "冲击声速", "rele": 5,
     "theme": "10_测试主题", "status": "in_pool", "doi": "10.1000/good1"},
    {"title": "Sound velocity and Hugoniot of liquid water", "req": "冲击声速", "rele": 4,
     "theme": "10_测试主题", "status": "downloaded", "doi": "10.1000/good2"},
    {"title": "Cosmic microwave background acoustic peaks", "req": "冲击声速", "rele": 1,
     "theme": "10_测试主题", "status": "in_pool", "doi": "10.1000/bad1"},
    {"title": "Cosmology with cosmic shear surveys", "req": "冲击声速", "rele": 2,
     "theme": "10_测试主题", "status": "in_pool", "doi": "10.1000/bad1b"},
    {"title": "Ocular lens opacity and cataract", "req": "不透明度计算", "rele": 1,
     "theme": "20_别处", "status": "in_pool", "doi": "10.1000/bad2"},
    {"title": "Unrelated paper without request", "rele": 5, "status": "in_pool"},
]


class DailyWatchTest(unittest.TestCase):
    def setUp(self):
        p = literature._watch_file()
        if p.exists():
            p.unlink()
        literature._SCOPE_CACHE.update({"key": None, "sets": [], "briefs": {}})
        self.load_patch = mock.patch("backend.domain.data.load",
                                     return_value={"pool": _POOL})
        self.load_patch.start()

    def tearDown(self):
        self.load_patch.stop()

    def test_upsert_defaults_and_clamp(self):
        w = literature.upsert_watch({"query": "shock hugoniot", "name": "声速",
                                     "days": 99999, "limit": 99, "topic": "10_测试主题"})
        self.assertEqual(w["days"], 3650)
        self.assertEqual(w["limit"], 30)
        self.assertTrue(w["enabled"])
        self.assertEqual(w["must"], [])
        w2 = literature.upsert_watch({"id": w["id"], "enabled": False,
                                      "must": "visar, sound velocity，visar"})
        self.assertEqual(literature.watches()[0]["enabled"], False)
        self.assertEqual(w2["must"], ["visar", "sound velocity"])
        self.assertFalse(literature.due_watches())

    def test_invalid_topic_rejected(self):
        with self.assertRaises(ValueError):
            literature.upsert_watch({"query": "x", "topic": "99_不存在"})

    def test_apply_scope_merges(self):
        w = literature.upsert_watch({"query": "shock hugoniot", "topic": "10_测试主题"})
        literature.apply_scope(w["id"], ["visar"], ["cosmic"])
        literature.apply_scope(w["id"], ["sound velocity"], ["cataract"])
        got = literature.watches()[0]
        self.assertEqual(got["must"], ["visar", "sound velocity"])
        self.assertEqual(got["drop"], ["cosmic", "cataract"])

    def test_scope_prefers_topic_and_pool_feedback(self):
        w = literature.upsert_watch({"query": "shock hugoniot quartz",
                                     "name": "冲击声速", "topic": "10_测试主题"})
        d = literature.scope_suggest(w["id"])
        pos = {x["term"] for x in d["positive"]}
        self.assertIn("sound velocity", pos)        # 主题英文标题里的高频短语
        self.assertTrue(d["topic_bound"])
        self.assertGreaterEqual(d["pool"]["good"], 2)
        neg = {x["term"] for x in d["negative"]}
        self.assertIn("cosmic", neg)                # 池内 ★1 的跑偏词
        self.assertNotIn("cataract", neg)           # 别的订阅的低分不污染本订阅

    def test_library_filter(self):
        idx = {"doi": {"10.1000/known"}, "arxiv": {"2201.00001"},
               "title": {literature._norm_title("Bausch 2026 - A known title")}}
        keep, n, sample = literature._filter_library([
            {"doi": "10.1000/known", "title": "x"},
            {"doi": "10.1000/new", "arxiv": "2201.00001", "title": "y"},
            {"doi": "10.1000/new2", "title": "Bausch 2026 - a known  title"},
            {"doi": "10.1000/new3", "title": "Brand new paper"},
        ], idx)
        self.assertEqual(n, 3)
        self.assertEqual(len(keep), 1)
        self.assertEqual(keep[0]["title"], "Brand new paper")
        self.assertEqual(len(sample), 3)

    def test_run_watch_filters_library_and_limits(self):
        w = literature.upsert_watch({"query": "shock hugoniot sound velocity",
                                     "name": "冲击声速", "limit": 2})
        fake = [{"doi": "10.1000/known", "title": "Already known sound velocity paper", "source": "crossref"},
                {"doi": "10.1000/new1", "title": "New sound velocity paper", "source": "crossref"},
                {"doi": "10.1000/new2", "title": "Another Hugoniot paper", "source": "crossref"},
                {"doi": "10.1000/new3", "title": "Third paper", "source": "crossref"}]
        with mock.patch.object(literature, "crossref_search", return_value=fake), \
             mock.patch.object(literature, "arxiv_search", return_value=[]), \
             mock.patch.object(literature, "europepmc_search", return_value=[]), \
             mock.patch.object(literature, "openalex_key", return_value=""), \
             mock.patch.object(literature, "_library_index",
                               return_value={"doi": {"10.1000/known"}, "arxiv": set(),
                                             "title": set()}):
            r = literature.run_watch(w)
        self.assertEqual(r["in_library"], 1)
        self.assertEqual(len(r["records"]), 2)
        self.assertTrue(r["watch"]["last_run"])

    def test_run_daily_skips_disabled(self):
        a = literature.upsert_watch({"query": "q1", "name": "启用"})
        b = literature.upsert_watch({"query": "q2", "name": "停用", "enabled": False})
        with mock.patch.object(literature, "run_watch",
                               return_value={"watch": {"id": a["id"], "last_run": "x"},
                                             "records": [], "error": "", "muted": [],
                                             "in_library": 0}), \
             mock.patch.object(literature, "pool_add", return_value=0), \
             mock.patch.object(literature, "search_requests", return_value=[]):
            r = literature.run_daily(force=True)
        self.assertEqual(r["ran"], 1)
        self.assertEqual(b["enabled"], False)

    def test_manual_run_upserts_report_section(self):
        w1 = literature.upsert_watch({"query": "q1", "name": "订阅甲", "days": 7})
        w2 = literature.upsert_watch({"query": "q2", "name": "订阅乙", "days": 7})
        p = literature.digest_dir() / (__import__("time").strftime("%Y-%m-%d") + ".md")
        base = literature.render_digest([
            {"watch": w1, "records": [], "error": "", "muted": [], "in_library": 0},
            {"watch": w2, "records": [], "error": "", "muted": [], "in_library": 0},
        ])
        p.write_text(base, encoding="utf-8")
        literature._upsert_report_section({
            "watch": w1, "records": [{"title": "New paper", "source": "crossref"}],
            "error": "", "muted": [], "in_library": 2})
        text = p.read_text(encoding="utf-8")
        self.assertIn("New paper", text)
        self.assertIn("已按文献库去重剔除 2 条", text)
        self.assertIn("## 订阅乙", text)             # 其他订阅段落保持
        self.assertEqual(text.count("## 订阅甲"), 1)  # 同名段落只保留一份
        self.assertIn("本次共 1 条候选", text)


class TitleCnTest(unittest.TestCase):
    """0.9.25：池条目中文标题（英文原文必须留着，中文只给眼睛看）。"""

    def test_translate_parses_markers(self):
        fake = "⟦1⟧ 冲击压缩下 NiO 的状态方程\n\n⟦2⟧ 巨行星与褐矮星内部的材料性质"
        with mock.patch("backend.domain.ai.chat", return_value=fake):
            out = literature.translate_titles(
                ["Equation of state of NiO studied by shock compression",
                 "Material properties for the interiors of massive giant planets"])
        self.assertEqual(out[0], "冲击压缩下 NiO 的状态方程")
        self.assertIn("褐矮星", out[1])

    def test_translate_survives_failure_and_skips_chinese(self):
        with mock.patch("backend.domain.ai.chat", side_effect=RuntimeError("额度不足")):
            out = literature.translate_titles(["English title here", "Another English one"])
        self.assertEqual(out, ["", ""])            # 失败只返回空串，绝不抛
        with mock.patch("backend.domain.ai.chat") as m:
            out = literature.translate_titles(["金刚石冲击熔化"])
        m.assert_not_called()                      # 已是中文不再花 token
        self.assertEqual(out, [""])

    def test_pool_entry_keeps_both_titles(self):
        e = literature._to_pool_entry({"title": "Equation of state of NiO",
                                       "doi": "10.1000/nio", "title_cn": "NiO 的状态方程"})
        self.assertEqual(e["title"], "Equation of state of NiO")   # 去重/核验靠它
        self.assertEqual(e["title_cn"], "NiO 的状态方程")

    def test_report_puts_chinese_first(self):
        rec = {"title": "Equation of state of NiO", "title_cn": "NiO 的状态方程",
               "source": "crossref", "year": 2026}
        lines = literature._render_watch_section(
            {"watch": {"name": "甲", "query": "q", "days": 7}, "records": [rec],
             "error": "", "muted": [], "in_library": 0})
        self.assertEqual(lines[1], "1. **NiO 的状态方程**")
        self.assertEqual(lines[2], "   Equation of state of NiO")   # 英文原文垫底可核对

    def test_unwrap_list_title(self):
        self.assertEqual(literature.unwrap_list_title("['A title']"), "A title")
        self.assertEqual(literature.unwrap_list_title('["B title"]'), "B title")
        self.assertEqual(literature.unwrap_list_title("Plain title"), "Plain title")


if __name__ == "__main__":
    unittest.main(verbosity=2)
