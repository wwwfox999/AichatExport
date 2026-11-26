from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from aichatexport.config import DataLayout
from aichatexport.harvest.sink import StageWriter
from aichatexport.normalize import load_jsonl, normalize


def _msg(conv_id, msg_id, role, content, ts, method, seq=0):
    return {
        "schema_version": "1.0",
        "source": "yuanbao_pc",
        "conv_id": conv_id,
        "msg_id": msg_id,
        "role": role,
        "content_type": "text",
        "content": content,
        "content_md": "",
        "ts": ts,
        "seq": seq,
        "refs": [],
        "attachments": [],
        "edited": False,
        "collect_method": method,
        "raw": {},
    }


class NormalizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.layout = DataLayout(Path(self.tmp.name)).ensure()
        self._seed()

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        cdp = StageWriter(self.layout.staging, "yuanbao")
        cdp.write_conversation(
            {
                "schema_version": "1.0",
                "source": "yuanbao_pc",
                "conv_id": "c1",
                "title": "测试会话",
                "created_at": 100,
                "updated_at": 300,
                "message_count": 3,
                "model": "x",
                "collect_method": "cdp",
            }
        )
        cdp.write_messages(
            "c1",
            [
                _msg("c1", "m1", "user", "第一个问题 <search>ignored</search>", 100, "cdp", 0),
                _msg("c1", "m2", "assistant", "中间回答", None, "cdp", 1),
                _msg("c1", "m3", "user", "最后一个问题", 300, "cdp", 2),
            ],
        )
        # 另一个来源：cache 的同一条消息，正文更短且优先级低
        cache = StageWriter(self.layout.staging, "yuanbao_cache")
        cache.write_messages(
            "c1",
            [_msg("c1", "m2", "assistant", "短", None, "cache", 1)],
        )
        cache.write_conversation(
            {
                "schema_version": "1.0",
                "source": "yuanbao_pc",
                "conv_id": "c2",
                "title": "",
                "created_at": None,
                "updated_at": None,
                "message_count": 1,
                "collect_method": "cache",
                "partial": True,
            }
        )
        cache.write_messages("c2", [_msg("c2", "x1", "user", "只有缓存的问题内容", None, "cache", 0)])

    def test_merge_priority_and_cleaning(self):
        report = normalize(self.layout.root)
        self.assertEqual(report.conversations, 2)
        self.assertEqual(report.messages, 4)

        messages = load_jsonl(self.layout.out / "messages.jsonl")
        m2 = next(m for m in messages if m["msg_id"] == "m2")
        self.assertEqual(m2["content"], "中间回答")
        self.assertEqual(m2["collect_method"], "cdp")

        m1 = next(m for m in messages if m["msg_id"] == "m1")
        self.assertNotIn("<search>", m1["content"])
        self.assertEqual(m1["content"], "第一个问题")

        convs = {c["conv_id"]: c for c in load_jsonl(self.layout.out / "conversations.jsonl")}
        self.assertEqual(convs["c1"]["message_count"], 3)
        self.assertEqual(convs["c2"]["title"], "只有缓存的问题内容"[:30])
        self.assertTrue(convs["c2"]["partial"])

    def test_ts_interpolation(self):
        normalize(self.layout.root)
        messages = load_jsonl(self.layout.out / "messages.jsonl")
        m2 = next(m for m in messages if m["msg_id"] == "m2")
        self.assertEqual(m2["ts"], 200)
        self.assertTrue(m2["ts_estimated"])

    def test_seq_is_contiguous(self):
        normalize(self.layout.root)
        messages = load_jsonl(self.layout.out / "messages.jsonl")
        seqs = [m["seq"] for m in messages if m["conv_id"] == "c1"]
        self.assertEqual(seqs, [0, 1, 2])

    def test_idempotent(self):
        normalize(self.layout.root)
        paths = [
            self.layout.out / "conversations.jsonl",
            self.layout.out / "messages.jsonl",
            self.layout.out / "attachments.jsonl",
        ]
        before = [hashlib.sha1(p.read_bytes()).hexdigest() for p in paths]
        normalize(self.layout.root)
        after = [hashlib.sha1(p.read_bytes()).hexdigest() for p in paths]
        self.assertEqual(before, after)

    def test_manifest_written(self):
        normalize(self.layout.root)
        manifest = json.loads((self.layout.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["counts"]["messages"], 4)
        self.assertIn("coverage", manifest)

    def test_only_selected_product(self):
        report = normalize(self.layout.root, products=["yuanbao"])
        self.assertEqual(report.conversations, 1)
        self.assertEqual(report.messages, 3)
        convs = load_jsonl(self.layout.out / "conversations.jsonl")
        self.assertEqual([c["conv_id"] for c in convs], ["c1"])

    def test_missing_product_warns(self):
        report = normalize(self.layout.root, products=["qwen"])
        self.assertEqual(report.conversations, 0)
        self.assertTrue(any("qwen" in w for w in report.warnings))

    def test_zero_records_skip_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = DataLayout(Path(tmp)).ensure()
            empties = [
                layout.out / "conversations.jsonl",
                layout.out / "messages.jsonl",
                layout.out / "attachments.jsonl",
            ]
            for path in empties:
                path.write_text("", encoding="utf-8")
            manifest = layout.out / "manifest.json"
            manifest.write_text(
                json.dumps({"counts": {"conversations": 0, "messages": 0, "attachments": 0}}),
                encoding="utf-8",
            )

            report = normalize(layout.root)

            self.assertEqual((report.conversations, report.messages, report.attachments), (0, 0, 0))
            self.assertTrue(any("没有可归一化的数据" in w for w in report.warnings))
            for path in empties + [manifest]:
                self.assertFalse(path.exists(), f"{path.name} 应被删除")


class RichTextTest(unittest.TestCase):
    def test_internal_markers(self):
        from aichatexport.normalize.rich_text import strip_internal_markers

        self.assertEqual(strip_internal_markers("正文[](@mark_underline=1)结尾"), "正文结尾")
        self.assertEqual(strip_internal_markers("<search>忽略</search>保留"), "保留")
        self.assertEqual(strip_internal_markers("[[内部标记]]可见"), "可见")


if __name__ == "__main__":
    unittest.main()
