"""安装版路径与 frozen 启动命令的隔离测试（不触碰真实文献库）。"""
from __future__ import annotations

import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from backend import config, platform_win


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

    def test_frozen_float_command_has_no_python_script(self):
        with mock.patch.object(config, "FROZEN", True):
            command = platform_win.launcher_command("--float")
            self.assertEqual(command[0], platform_win.sys.executable)
            self.assertEqual(command[1:], ["--float"])
            self.assertNotIn("launcher.py", command)


if __name__ == "__main__":
    unittest.main()
