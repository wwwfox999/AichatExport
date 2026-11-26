from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aichatexport.config import DataLayout
from aichatexport.export import export_markdown, safe_filename
from aichatexport.normalize import normalize
from tests.test_e2e import _seed


class MarkdownExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.layout = DataLayout(Path(self.tmp.name) / "data").ensure()
        _seed(self.layout)
        normalize(self.layout.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_export_files_and_content(self):
        result = export_markdown(self.layout.root)
        self.assertEqual(result["conversations"], 3)
        self.assertEqual(result["messages"], 12)
        self.assertTrue(Path(result["index"]).is_file())
        self.assertEqual(len(result["files"]), 3)

        files = [Path(p) for p in result["files"]]
        combined = "\n".join(p.read_text(encoding="utf-8") for p in files)
        self.assertIn("# Python 数据存储选型", combined)
        self.assertIn("## 用户", combined)
        self.assertIn("## 助手", combined)
        self.assertIn("会话 ID：", combined)

        index = Path(result["index"]).read_text(encoding="utf-8")
        self.assertIn("| # | 标题 | 消息 | 更新时间 | 文件 |", index)
        self.assertIn("[打开](<", index)

    def test_export_is_idempotent_and_cleans_stale(self):
        first = export_markdown(self.layout.root)
        target = Path(first["out_dir"])
        (target / "stale.md").write_text("旧文件", encoding="utf-8")
        second = export_markdown(self.layout.root)
        self.assertEqual(first["conversations"], second["conversations"])
        self.assertFalse((target / "stale.md").exists())
        self.assertEqual(len(list(target.glob("*.md"))), len(first["files"]) + 1)  # +index.md

    def test_safe_filename(self):
        self.assertEqual(safe_filename('a/b:c*d?"e'), "a_b_c_d_e")
        self.assertEqual(safe_filename("   "), "未命名")

    def test_requires_normalized_data(self):
        empty = DataLayout(Path(self.tmp.name) / "empty").ensure()
        with self.assertRaises(FileNotFoundError):
            export_markdown(empty.root)


if __name__ == "__main__":
    unittest.main()
