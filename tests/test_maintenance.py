from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from aichatexport.maintenance import CleanError, DataCleaner

CONFIG_YAML = """
product: {product}
display_name: {product}
api:
  base_url: https://example.com
  list:
    path: null
  detail:
    path: null
"""


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class DataCleanerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "data"
        self.config = base / "config"
        self.config.mkdir()
        for product in ("yuanbao", "qwen"):
            (self.config / f"{product}.yaml").write_text(
                CONFIG_YAML.format(product=product), encoding="utf-8"
            )

        write_jsonl(
            self.root / "out" / "conversations.jsonl",
            [
                {"conv_id": "y1", "source": "yuanbao_pc", "title": "元宝会话"},
                {"conv_id": "q1", "source": "qwen_pc", "title": "千问会话"},
            ],
        )
        write_jsonl(
            self.root / "out" / "messages.jsonl",
            [
                {"conv_id": "y1", "msg_id": "y1_1", "source": "yuanbao_pc", "role": "user", "content": "元宝"},
                {"conv_id": "y1", "msg_id": "y1_2", "source": "yuanbao_pc", "role": "assistant", "content": "回答"},
                {"conv_id": "q1", "msg_id": "q1_1", "source": "qwen_pc", "role": "user", "content": "千问"},
            ],
        )
        (self.root / "graph").mkdir(parents=True, exist_ok=True)
        for name in ("graph.json", "entities.jsonl", "edges.jsonl", "topics.json", "db.sqlite", "extract-state.json"):
            (self.root / "graph" / name).write_text("{}", encoding="utf-8")
        (self.root / "out" / "manifest.json").write_text("{}", encoding="utf-8")
        (self.root / "out" / "knowledge" / "knowledge.json").parent.mkdir(parents=True)
        (self.root / "out" / "knowledge" / "knowledge.json").write_text("{}", encoding="utf-8")
        (self.root / "out" / "mindmap" / "topic.html").parent.mkdir(parents=True)
        (self.root / "out" / "mindmap" / "topic.html").write_text("<html></html>", encoding="utf-8")
        (self.root / "out" / "markdown" / "y1.md").parent.mkdir(parents=True)
        (self.root / "out" / "markdown" / "y1.md").write_text("# y1", encoding="utf-8")

        (self.root / "staging" / "yuanbao").mkdir(parents=True)
        (self.root / "staging" / "yuanbao" / "conversations.jsonl").write_text("{}", encoding="utf-8")
        (self.root / "state" / "yuanbao-last-report.json").parent.mkdir(parents=True)
        (self.root / "state" / "yuanbao-last-report.json").write_text("{}", encoding="utf-8")
        (self.root / "cache" / "yuanbao-snapshot").mkdir(parents=True)
        (self.root / "cache" / "pw-qwen").mkdir(parents=True)
        (self.root / "cache" / "pw-qwen" / "Cookies").write_text("x", encoding="utf-8")
        (self.root / "llm.local.json").write_text("{}", encoding="utf-8")
        self.cleaner = DataCleaner(self.root, self.config)

    def tearDown(self):
        self.tmp.cleanup()

    def test_product_stats(self):
        stats = {item["product"]: item for item in self.cleaner.product_stats()}
        self.assertEqual(stats["yuanbao"]["conversations"], 1)
        self.assertEqual(stats["yuanbao"]["messages"], 2)
        self.assertEqual(stats["qwen"]["messages"], 1)
        self.assertTrue(stats["yuanbao"]["staged"])

    def test_delete_product_keeps_other_rows(self):
        result = self.cleaner.delete_product("yuanbao")
        self.assertEqual(result["conversations"], 1)
        self.assertEqual(result["messages"], 2)

        convs = read_jsonl(self.root / "out" / "conversations.jsonl")
        self.assertEqual([c["conv_id"] for c in convs], ["q1"])
        msgs = read_jsonl(self.root / "out" / "messages.jsonl")
        self.assertEqual([m["conv_id"] for m in msgs], ["q1"])

        self.assertFalse((self.root / "staging" / "yuanbao").exists())
        self.assertFalse((self.root / "state" / "yuanbao-last-report.json").exists())
        self.assertFalse((self.root / "cache" / "yuanbao-snapshot").exists())
        # 派生汇总与脑图失效，必须重建
        self.assertFalse((self.root / "out" / "knowledge").exists())
        self.assertFalse((self.root / "out" / "mindmap").exists())
        self.assertFalse((self.root / "out" / "markdown").exists())
        # 其他客户端的登录态保留
        self.assertTrue((self.root / "cache" / "pw-qwen" / "Cookies").exists())

    def test_delete_file_guards(self):
        target = self.root / "out" / "manifest.json"
        result = self.cleaner.delete_file("out/manifest.json")
        self.assertEqual(result["removed_files"], 1)
        self.assertFalse(target.exists())

        with self.assertRaises(CleanError):
            self.cleaner.delete_file("../data/out/manifest.json")
        with self.assertRaises(CleanError):
            self.cleaner.delete_file("llm.local.json")
        with self.assertRaises(CleanError):
            self.cleaner.delete_file("out")
        with self.assertRaises(CleanError):
            self.cleaner.delete_file("out/missing.json")

    def test_clear_knowledge(self):
        result = self.cleaner.clear_knowledge()
        self.assertGreater(result["removed_files"], 0)
        self.assertFalse((self.root / "out" / "knowledge").exists())
        self.assertFalse((self.root / "out" / "mindmap").exists())
        # 对话数据保留
        self.assertTrue((self.root / "out" / "conversations.jsonl").exists())
        self.assertTrue((self.root / "out" / "markdown" / "y1.md").exists())

    def test_reset_all_keeps_login_and_llm(self):
        self.cleaner.reset_all()
        for name in ("staging", "state", "raw", "out", "graph"):
            self.assertFalse((self.root / name).exists(), name)
        self.assertFalse((self.root / "cache" / "yuanbao-snapshot").exists())
        self.assertTrue((self.root / "cache" / "pw-qwen" / "Cookies").exists())
        self.assertTrue((self.root / "llm.local.json").exists())

    def test_unknown_product(self):
        with self.assertRaises(CleanError):
            self.cleaner.delete_product("nope")


if __name__ == "__main__":
    unittest.main()
