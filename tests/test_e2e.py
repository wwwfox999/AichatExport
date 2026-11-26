from __future__ import annotations

import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aichatexport.config import DataLayout
from aichatexport.harvest.leveldb_read import (
    crc32c,
    decode_chromium_string,
    iter_entries,
    iter_wal,
    read_varint,
)
from aichatexport.harvest.sink import StageWriter
from aichatexport.knowledge import build as build_knowledge
from aichatexport.mindmap import generate
from aichatexport.normalize import normalize
from aichatexport.verify import verify

CONVS = [
    {
        "conv_id": "c1",
        "title": "Python 数据存储选型",
        "messages": [
            ("m1", "user", "我们准备用 Python 写一个本地工具，数据库应该怎么选？"),
            ("m2", "assistant", "本地单文件优先考虑 SQLite，Python 通过 sqlite3 直接访问，零部署。"),
            ("m3", "user", "那如果数据量很大呢？"),
            ("m4", "assistant", "数据量大可以换 PostgreSQL，但要额外部署服务。"),
        ],
    },
    {
        "conv_id": "c2",
        "title": "浏览器自动化方案",
        "messages": [
            ("n1", "user", "想抓自己的聊天记录，用 Playwright 连 CDP 可行吗？"),
            ("n2", "assistant", "可以，Playwright 通过 connect_over_cdp 连接已开调试端口的客户端，复用真实登录态。"),
            ("n3", "user", "签名怎么处理？"),
            ("n4", "assistant", "不要逆向签名，直接复用客户端发出的请求头模板即可。"),
        ],
    },
    {
        "conv_id": "c3",
        "title": "知识汇总与脑图",
        "messages": [
            ("p1", "user", "知识汇总用什么存储？"),
            ("p2", "assistant", "汇总结果存成 knowledge.json，主题和要点都能回溯到会话。"),
            ("p3", "user", "脑图怎么生成？"),
            ("p4", "assistant", "把主题与要点转成层级大纲，再渲染成 HTML 或 XMind。"),
        ],
    },
]


def _seed(layout: DataLayout) -> None:
    writer = StageWriter(layout.staging, "yuanbao")
    for index, conv in enumerate(CONVS):
        writer.write_conversation(
            {
                "schema_version": "1.0",
                "source": "yuanbao_pc",
                "conv_id": conv["conv_id"],
                "title": conv["title"],
                "created_at": 1755000000 + index * 1000,
                "updated_at": 1755000500 + index * 1000,
                "message_count": len(conv["messages"]),
                "model": "test",
                "collect_method": "cdp",
            }
        )
        rows = []
        for seq, (msg_id, role, content) in enumerate(conv["messages"]):
            rows.append(
                {
                    "schema_version": "1.0",
                    "source": "yuanbao_pc",
                    "conv_id": conv["conv_id"],
                    "msg_id": msg_id,
                    "role": role,
                    "content_type": "text",
                    "content": content,
                    "content_md": "",
                    "ts": 1755000000 + index * 1000 + seq * 10,
                    "seq": seq,
                    "refs": [],
                    "attachments": [],
                    "edited": False,
                    "collect_method": "cdp",
                    "raw": {},
                }
            )
        writer.write_messages(conv["conv_id"], rows)
    writer.compact()


class EndToEndTest(unittest.TestCase):
    @mock.patch.dict(os.environ, {"AI_MEMORY_LLM_DISABLE": "1"})  # 单测不访问外部模型
    def test_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = DataLayout(Path(tmp)).ensure()
            _seed(layout)

            report = normalize(layout.root)
            self.assertEqual(report.conversations, 3)
            self.assertEqual(report.messages, 12)

            kb = build_knowledge(layout.root)
            self.assertEqual(kb["counts"]["conversations"], 3)
            self.assertGreaterEqual(kb["counts"]["topics"], 1)
            self.assertGreater(kb["counts"]["points"], 0)
            self.assertTrue(kb["degraded"])  # 临时目录没有 LLM 配置

            mind = generate(layout.root, formats=["html", "md", "mm", "xmind"])
            self.assertEqual(len(mind["files"]), 4)  # 主题视图 × 4 格式
            for path in mind["files"]:
                self.assertTrue(Path(path).is_file(), path)

            result = verify(layout.root, idempotent_check=True)
            self.assertTrue(result["ok"], [r for r in result["results"] if not r["ok"]])

            # 重复汇总，主题与要点应一致
            again = build_knowledge(layout.root)
            self.assertEqual(again["topics"], kb["topics"])
            self.assertEqual(again["counts"], kb["counts"])

            # 每条要点都能回到会话
            conv_ids = {c["conv_id"] for c in kb["conversations"]}
            for topic in kb["topics"]:
                for point in topic["points"]:
                    self.assertTrue(point["conv_ids"])
                    self.assertTrue(set(point["conv_ids"]) <= conv_ids)

            # 脑图大纲可读
            outline = mind["outline"]["topic"]
            self.assertEqual(outline["title"], "我的知识库")
            self.assertTrue(outline.get("children"))


class LevelDBTest(unittest.TestCase):
    @staticmethod
    def _varint(value: int) -> bytes:
        out = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            if value:
                out.append(byte | 0x80)
            else:
                out.append(byte)
                break
        return bytes(out)

    def _write_batch(self, entries):
        payload = struct.pack("<QI", 7, len(entries))
        for kind, key, value in entries:
            payload += bytes([kind]) + self._varint(len(key)) + key
            if kind:
                payload += self._varint(len(value)) + value
        return payload

    def test_wal_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            payload = self._write_batch(
                [
                    (1, b"_https://a.com\x00token", b"\x00" + "令牌".encode("utf-16-le")),
                    (1, b"conv", "会话".encode("utf-16-le")),
                ]
            )
            header = struct.pack("<IHB", crc32c(payload + b"\x01"), len(payload), 1)
            (directory / "000001.log").write_bytes(header + payload)

            rows = list(iter_wal(directory / "000001.log"))
            self.assertEqual(len(rows), 2)
            keys = [r[0] for r in rows]
            self.assertIn(b"conv", keys)

            entries = iter_entries(directory)
            self.assertIn(b"conv", entries)
            self.assertEqual(decode_chromium_string(entries[b"conv"]), "会话")

    def test_varint(self):
        encoded = self._varint(300)
        value, pos = read_varint(encoded, 0)
        self.assertEqual(value, 300)
        self.assertEqual(pos, len(encoded))

    def test_decode_prefixes(self):
        self.assertEqual(decode_chromium_string(b"\x01hello"), "hello")
        self.assertEqual(decode_chromium_string("中文".encode("utf-16-le")), "中文")
        self.assertEqual(decode_chromium_string(b""), "")


if __name__ == "__main__":
    unittest.main()
