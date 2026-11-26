from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aichatexport.llm import CONFIG_FILENAME, LLMConfig


class LLMConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {
            "AI_MEMORY_LLM_BASE_URL": "",
            "AI_MEMORY_LLM_API_KEY": "",
            "AI_MEMORY_LLM_MODEL": "",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, data):
        (self.root / CONFIG_FILENAME).write_text(json.dumps(data), encoding="utf-8")

    def test_from_file(self):
        self._write(
            {
                "base_url": "https://example.com/v1/",
                "api_key": "sk-test",
                "model": "hy4-flash",
                "timeout": 30,
            }
        )
        with mock.patch.dict(os.environ, self.env):
            cfg = LLMConfig.load(self.root)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.base_url, "https://example.com/v1")
        self.assertEqual(cfg.model, "hy4-flash")
        self.assertEqual(cfg.timeout, 30)

    def test_env_wins(self):
        self._write({"base_url": "https://file/v1", "api_key": "sk-file", "model": "m-file"})
        env = {
            "AI_MEMORY_LLM_BASE_URL": "https://env/v1",
            "AI_MEMORY_LLM_API_KEY": "sk-env",
            "AI_MEMORY_LLM_MODEL": "m-env",
        }
        with mock.patch.dict(os.environ, env):
            cfg = LLMConfig.load(self.root)
        self.assertEqual(cfg.base_url, "https://env/v1")
        self.assertEqual(cfg.model, "m-env")

    def test_incomplete_file_means_no_llm(self):
        self._write({"base_url": "https://example.com/v1", "api_key": "", "model": "x"})
        with mock.patch.dict(os.environ, self.env):
            for root in (self.root, self.root / "missing"):
                self.assertIsNone(LLMConfig.load(root))  # 没有内置密钥，缺字段即视为未配置

    def test_disable_switch(self):
        with mock.patch.dict(os.environ, {**self.env, "AI_MEMORY_LLM_DISABLE": "1"}):
            self.assertIsNone(LLMConfig.load(self.root))

    def test_load_with_source(self):
        from aichatexport.llm import load_with_source

        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(load_with_source(self.root)[1], "none")
        test_llm_file = {"base_url": "https://f/v1", "api_key": "sk-file", "model": "m"}
        self._write(test_llm_file)
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(load_with_source(self.root)[1], "file")
        env = {
            "AI_MEMORY_LLM_BASE_URL": "https://env/v1",
            "AI_MEMORY_LLM_API_KEY": "sk-env",
            "AI_MEMORY_LLM_MODEL": "m-env",
        }
        with mock.patch.dict(os.environ, env):
            self.assertEqual(load_with_source(self.root)[1], "env")

    def test_save_and_clear(self):
        from aichatexport.llm import clear_config, save_config

        cfg = save_config(self.root, "https://api.deepseek.com/v1/", "sk-1234567890", "deepseek-chat", 90)
        self.assertEqual(cfg.base_url, "https://api.deepseek.com/v1")
        with mock.patch.dict(os.environ, self.env):
            loaded = LLMConfig.load(self.root)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.model, "deepseek-chat")
        self.assertEqual(loaded.timeout, 90)
        # 留空 api_key 时保留已保存的密钥
        save_config(self.root, "https://api.deepseek.com/v1", "", "deepseek-chat")
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(LLMConfig.load(self.root).api_key, "sk-1234567890")
        self.assertTrue(clear_config(self.root))
        self.assertFalse(clear_config(self.root))
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNone(LLMConfig.load(self.root))

    def test_save_validation(self):
        from aichatexport.llm import save_config

        with self.assertRaises(ValueError):
            save_config(self.root, "", "sk-a", "m")
        with self.assertRaises(ValueError):
            save_config(self.root, "ftp://x", "sk-a", "m")
        with self.assertRaises(ValueError):
            save_config(self.root, "https://x/v1", "sk-a", "")
        with self.assertRaises(ValueError):
            save_config(self.root, "https://x/v1", "", "m")  # 没有已保存的 key
        with self.assertRaises(ValueError):
            save_config(self.root, "https://x/v1", "sk-a", "m", 2)

    def test_mask_key(self):
        from aichatexport.llm import mask_key

        self.assertEqual(mask_key(""), "")
        self.assertEqual(mask_key("short"), "*****")
        self.assertEqual(mask_key("sk-1234567890"), "sk-…7890")


if __name__ == "__main__":
    unittest.main()
