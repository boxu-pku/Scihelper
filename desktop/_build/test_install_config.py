"""安装版路径与 frozen 启动命令的隔离测试（不触碰真实文献库）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import tomllib
import unittest
import uuid
from pathlib import Path
from unittest import mock

from backend import config, platform
from backend.domain import ai as ai_domain
from backend.routers import ai as ai_router


class InstallConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="litlib config 测试 ")
        self.root = Path(self.tmp.name)
        self.old_config_dir = os.environ.get("LITLIB_CONFIG_DIR")
        os.environ["LITLIB_CONFIG_DIR"] = str(self.root / "用户配置")
        config._config_cache = None

    def tearDown(self):
        if self.old_config_dir is None:
            os.environ.pop("LITLIB_CONFIG_DIR", None)
        else:
            os.environ["LITLIB_CONFIG_DIR"] = self.old_config_dir
        config._config_cache = None
        self.tmp.cleanup()

    def test_existing_library_and_metadata_follow_root(self):
        lib = self.root / "已有 文献库"
        for marker in config.LIBRARY_MARKERS:
            (lib / marker).mkdir(parents=True)
        saved = config.save_library_root(lib)
        self.assertEqual(saved, lib.resolve())
        self.assertEqual(config.library_root(), lib.resolve())
        self.assertEqual(config.data_dir(), lib.resolve() / "文献库浏览器" / "data")
        saved_toml = tomllib.loads(config.user_config_file().read_text(encoding="utf-8"))
        self.assertEqual(saved_toml["paths"]["library_root"], str(lib.resolve()))

    def test_create_empty_library(self):
        lib = config.prepare_library(self.root / "新文献库", create=True)
        self.assertTrue(config.valid_library_root(lib))
        self.assertTrue((lib / "文献库浏览器" / "data").is_dir())

    def test_nonempty_directory_is_not_converted(self):
        lib = self.root / "普通文件夹"
        lib.mkdir()
        (lib / "重要文件.txt").write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            config.prepare_library(lib, create=True)
        self.assertEqual((lib / "重要文件.txt").read_text(encoding="utf-8"), "keep")
        self.assertFalse((lib / "文献PDF").exists())

    def test_invalid_existing_library_is_rejected(self):
        lib = self.root / "缺少笔记目录"
        (lib / "文献PDF").mkdir(parents=True)
        with self.assertRaises(ValueError):
            config.prepare_library(lib)

    def _write_user_toml(self, text: str) -> None:
        path = config.user_config_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        config._config_cache = None

    def test_legacy_ai_config_migrates_without_touching_file(self):
        deepseek_key = uuid.uuid4().hex
        config._write_user_config("paths", {"library_root": "D:/keep"})
        config._write_user_config("ai", {
            "base_url": "https://api.deepseek.com/v1", "api_key": deepseek_key,
            "model": "deepseek-flash", "timeout_s": 456, "default_depth": "light",
        })
        original = config.user_config_file().read_text(encoding="utf-8")
        cfg = config.ai_cfg()
        self.assertEqual(cfg["model"], "deepseek-flash")
        self.assertEqual(cfg["profile_id"], "deepseek")
        self.assertEqual(cfg["timeout_s"], 456)
        self.assertEqual(cfg["default_depth"], "light")
        self.assertEqual(config.user_config_file().read_text(encoding="utf-8"), original)
        public = ai_domain.masked_cfg()
        self.assertNotIn(deepseek_key, str(public))
        self.assertNotIn("profiles_json", public)
        self.assertEqual(public["profiles"][0]["models"], ["deepseek-flash"])

    def test_ai_profiles_preserve_vendors_keys_and_models(self):
        deepseek_key, zhipu_key, pay_key = (uuid.uuid4().hex for _ in range(3))
        config.save_ai_cfg({"profile_id": "deepseek", "vendor": "DeepSeek", "label": "DeepSeek",
                            "base_url": "https://api.deepseek.com/v1", "api_key": deepseek_key,
                            "model": "deepseek-flash", "models": ["deepseek-flash", "deepseek-v4-pro"]})
        config.save_ai_cfg({"profile_id": "zhipu-coding", "vendor": "智谱 GLM", "label": "Coding 订阅",
                            "base_url": "https://open.bigmodel.cn/api/coding/paas/v4",
                            "api_key": zhipu_key, "model": "glm-5.3-flash"})
        config.save_ai_cfg({"profile_id": "zhipu-pay", "vendor": "智谱 GLM", "label": "按量付费",
                            "base_url": "https://open.bigmodel.cn/api/paas/v4",
                            "api_key": pay_key, "model": "glm-4.6"})
        self.assertEqual(len(config.ai_profiles()), 3)
        cfg = config.select_ai_model("deepseek", "deepseek-v4-pro")
        self.assertEqual((cfg["base_url"], cfg["api_key"], cfg["model"]),
                         ("https://api.deepseek.com/v1", deepseek_key, "deepseek-v4-pro"))
        zhipu = next(p for p in config.ai_profiles() if p["id"] == "zhipu-coding")
        self.assertEqual((zhipu["api_key"], zhipu["model"]), (zhipu_key, "glm-5.3-flash"))
        config.save_ai_cfg({"profile_id": "deepseek", "api_key": ""})
        deepseek = next(p for p in config.ai_profiles() if p["id"] == "deepseek")
        self.assertEqual(deepseek["api_key"], deepseek_key)
        public = ai_domain.masked_cfg()
        self.assertNotIn(zhipu_key, str(public))
        self.assertNotIn(deepseek_key, str(public))

    def test_ai_model_catalog_is_merged_and_roundtrips_toml(self):
        test_key = uuid.uuid4().hex
        config.save_ai_cfg({"profile_id": "deepseek", "base_url": "https://api.deepseek.com/v1",
                            "api_key": test_key, "model": "deepseek-flash"})
        config.remember_ai_models(["deepseek-v4-pro", "deepseek-flash"])
        config.remember_ai_models([])
        config.select_ai_model("deepseek", "deepseek-v4-pro")
        raw = tomllib.loads(config.user_config_file().read_text(encoding="utf-8"))
        self.assertEqual(raw["ai"]["model"], "deepseek-v4-pro")
        self.assertEqual(raw["ai"]["active_profile_id"], "deepseek")
        profile = config.ai_profiles()[0]
        self.assertEqual(profile["models"], ["deepseek-flash", "deepseek-v4-pro"])
        self.assertEqual(json.loads(raw["ai"]["profiles_json"])[0]["api_key"], test_key)

    def test_corrupt_ai_catalog_is_never_overwritten(self):
        original = ('[ai]\nprofiles_json = "{not-json"\nactive_profile_id = "deepseek"\n'
                    'base_url = "https://api.deepseek.com/v1"\nmodel = "deepseek-flash"\n')
        self._write_user_toml(original)
        with self.assertRaises(ValueError):
            config.ai_cfg()
        with self.assertRaises(ValueError):
            config.save_ai_cfg({"model": "other"})
        self.assertEqual(config.user_config_file().read_text(encoding="utf-8"), original)

    def test_ai_switch_is_blocked_while_tasks_run(self):
        with mock.patch.object(ai_router.aichat, "snapshot_state", return_value={"running": True}):
            with self.assertRaisesRegex(ValueError, "完成或停止"):
                ai_router._ensure_config_idle()
        with mock.patch.object(ai_router.aichat, "snapshot_state", return_value={}), \
                mock.patch.object(ai_router.ai, "sort_brief", return_value={"running": True}):
            with self.assertRaisesRegex(ValueError, "批次正在运行"):
                ai_router._ensure_config_idle()

    def test_url_guard_uses_the_same_config_snapshot(self):
        with mock.patch("backend.urlguard.check") as guard:
            ai_domain._check_url("http://127.0.0.1:11434/v1/chat/completions", {"allow_local": True})
            guard.assert_not_called()

    def test_frozen_float_command_has_no_python_script(self):
        with mock.patch.object(config, "FROZEN", True):
            command = platform.launcher_command("--float")
            self.assertEqual(command[0], sys.executable)
            self.assertEqual(command[1:], ["--float"])
            self.assertNotIn("launcher.py", command)


if __name__ == "__main__":
    unittest.main()
