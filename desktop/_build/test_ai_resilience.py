"""LLM 调用韧性与梳理成本的隔离回归测试（2026-11-29）。

运行（desktop/ 目录下）：
    $env:PYTHONPATH = <desktop>; .venv-build\\Scripts\\python.exe -X utf8 _build\\test_ai_resilience.py

覆盖现场故障：整理收件箱时长时间无进展、最后报「已达到每周/每月使用上限」。
这里不打真实网络：_post_chat 与 config.ai_profiles 全部打桩。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.TemporaryDirectory(prefix="litlib ai resilience ")
_ROOT = Path(_TMP.name)
_LIB = _ROOT / "库"
_CFG = _ROOT / "cfg"
for d in (_LIB / "文献PDF", _LIB / "我的笔记", _CFG):
    d.mkdir(parents=True)
(_CFG / "config.toml").write_text(
    '[paths]\nlibrary_root = %s\n[ai]\nbase_url = "https://example.invalid/v1"\n'
    'model = "fake-model"\napi_key = "k"\n' % json.dumps(str(_LIB), ensure_ascii=False),
    encoding="utf-8")
os.environ["LITLIB_CONFIG_DIR"] = str(_CFG)

from backend.domain import ai  # noqa: E402

_PRIMARY = {"base_url": "https://example.invalid/v1", "api_key": "k1", "model": "primary",
            "allow_local": False, "timeout_s": 60, "profile_id": "p1"}
_ALT = {"id": "p2", "base_url": "https://alt.invalid/v1", "api_key": "k2", "model": "alt",
        "allow_local": False, "timeout_s": 60, "label": "备用档案"}


def _doc(text):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}


class ChatResilience(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.patches = [
            mock.patch.object(ai.config, "ai_cfg", return_value=dict(_PRIMARY)),
            mock.patch.object(ai.config, "ai_profiles", return_value=[]),
            mock.patch.object(ai.time, "sleep", side_effect=lambda s: self.sleeps.append(s)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_transient_retry_then_success(self):
        calls = []

        def fake(cfg, payload, timeout):
            calls.append(cfg["model"])
            if len(calls) < 3:
                err = ai.ApiTransientError("API 暂时不可用（HTTP 503）：busy")
                err.retry_after = 0
                raise err
            return _doc("好了")
        with mock.patch.object(ai, "_post_chat", side_effect=fake):
            out = ai.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(out, "好了")
        self.assertEqual(calls, ["primary", "primary", "primary"])
        self.assertEqual(self.sleeps, [2, 6])          # 两次退避

    def test_quota_switches_to_backup_profile(self):
        calls, fell = [], []

        def fake(cfg, payload, timeout):
            calls.append(cfg["model"])
            if cfg["model"] == "primary":
                raise ai.ApiQuotaError("额度/余额不足：您已达到每周/每月使用上限")
            return _doc("备用档案答的")
        with mock.patch.object(ai, "_post_chat", side_effect=fake), \
                mock.patch.object(ai.config, "ai_profiles", return_value=[_ALT]):
            out = ai.chat([{"role": "user", "content": "hi"}], on_fallback=fell.append)
        self.assertEqual(out, "备用档案答的")
        self.assertEqual(calls, ["primary", "alt"])    # 额度错不重试，直接换
        self.assertTrue(fell and "备用档案" in fell[0])

    def test_auth_error_fails_fast_without_retry(self):
        calls = []

        def fake(cfg, payload, timeout):
            calls.append(cfg["model"])
            raise RuntimeError("API 返回错误：401 Unauthorized")
        with mock.patch.object(ai, "_post_chat", side_effect=fake), \
                mock.patch.object(ai.config, "ai_profiles", return_value=[_ALT]):
            with self.assertRaises(RuntimeError):
                ai.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(calls, ["primary"])          # 配置错不换档案、不重试

    def test_all_profiles_quota_error_is_actionable(self):
        def fake(cfg, payload, timeout):
            raise ai.ApiQuotaError("额度/余额不足：上限")
        with mock.patch.object(ai, "_post_chat", side_effect=fake), \
                mock.patch.object(ai.config, "ai_profiles", return_value=[_ALT]):
            with self.assertRaises(ai.ApiQuotaError) as cm:
                ai.chat([{"role": "user", "content": "hi"}])
        self.assertIn("已尝试 2 个档案", str(cm.exception))
        self.assertIn("充值", str(cm.exception))


class RetryClass(unittest.TestCase):
    def test_quota_marked(self):
        self.assertTrue(ai._is_quota("您已达到每周/每月使用上限"))
        self.assertTrue(ai._is_quota("Insufficient quota"))
        self.assertFalse(ai._is_quota("401 Unauthorized"))

    def test_retryable(self):
        self.assertTrue(ai._retryable(ai.ApiQuotaError("上限")))
        self.assertTrue(ai._retryable(RuntimeError("连接失败：[Errno 111] refused")))
        self.assertFalse(ai._retryable(RuntimeError("API 返回错误：401 Unauthorized")))
        self.assertFalse(ai._retryable(RuntimeError("API 响应格式异常")))


class DigestCost(unittest.TestCase):
    def test_excerpt_caps_and_keeps_head_tail(self):
        text = "HEAD" + "x" * 80000 + "TAIL"
        with mock.patch.object(ai.config, "ai_cfg",
                               return_value={"digest_chars": 10000}):
            got = ai._digest_excerpt(text)
        self.assertLess(len(got), 10200)
        self.assertTrue(got.startswith("HEAD"))
        self.assertTrue(got.endswith("TAIL"))
        self.assertIn("中段略", got)

    def test_short_text_passthrough(self):
        with mock.patch.object(ai.config, "ai_cfg", return_value={"digest_chars": 10000}):
            self.assertEqual(ai._digest_excerpt("短正文"), "短正文")


class Preflight(unittest.TestCase):
    def test_empty_when_healthy(self):
        with mock.patch.object(ai, "balance", return_value={"ok": True, "available": True,
                                                           "balance": 20.0, "currency": "CNY"}):
            self.assertEqual(ai.preflight(), "")

    def test_low_balance_warns(self):
        with mock.patch.object(ai, "balance", return_value={"ok": True, "available": True,
                                                           "balance": 1.2, "currency": "CNY"}):
            msg = ai.preflight()
        self.assertIn("余额", msg)
        self.assertIn("使用上限", msg)

    def test_no_balance_on_other_vendor(self):
        with mock.patch.object(ai, "balance", return_value={"ok": False, "reason": "x"}):
            self.assertEqual(ai.preflight(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
