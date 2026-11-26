from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from aichatexport.config import DataLayout, load_product_config
from aichatexport.harvest.adapters import get_adapter
from aichatexport.harvest.adapters.base import normalize_role, normalize_ts, stringify_content
from aichatexport.harvest.ratelimit import RateLimiter
from aichatexport.harvest.runner import HarvestRunner, Response, Transport


class TimestampTest(unittest.TestCase):
    def test_units(self):
        self.assertEqual(normalize_ts(1755000000), 1755000000)
        self.assertEqual(normalize_ts(1755000000000), 1755000000)
        self.assertEqual(normalize_ts(1755000000000000), 1755000000)
        self.assertEqual(normalize_ts("1755000000"), 1755000000)
        self.assertEqual(normalize_ts("2025-08-12T12:00:00Z"), 1755000000)
        self.assertIsNone(normalize_ts(None))
        self.assertIsNone(normalize_ts(0))
        self.assertIsNone(normalize_ts("不是时间"))

    def test_role(self):
        self.assertEqual(normalize_role(0, {"0": "user", "1": "assistant"}), "user")
        self.assertEqual(normalize_role(1, {"0": "user", "1": "assistant"}), "assistant")
        self.assertEqual(normalize_role("AI"), "assistant")
        self.assertEqual(normalize_role("工具"), "tool")
        self.assertEqual(normalize_role(None), "assistant")

    def test_content_shapes(self):
        text, kind = stringify_content("**加粗**")
        self.assertEqual(text, "**加粗**")
        self.assertEqual(kind, "markdown")

        text, kind = stringify_content([{"type": "text", "text": "你好"}, {"type": "code", "code": "print(1)", "language": "py"}])
        self.assertIn("你好", text)
        self.assertIn("```py", text)
        self.assertEqual(kind, "mixed")

        text, kind = stringify_content({"type": "image", "url": "https://a/b.png"})
        self.assertEqual(kind, "image")
        self.assertIn("https://a/b.png", text)

        text, kind = stringify_content({"content": {"text": "嵌套正文"}})
        self.assertEqual(text, "嵌套正文")

        text, kind = stringify_content(None)
        self.assertEqual((text, kind), ("", "text"))


class AdapterParseTest(unittest.TestCase):
    def setUp(self):
        self.adapter = get_adapter("yuanbao", load_product_config("yuanbao"))

    def test_urls(self):
        url = self.adapter.list_url(None, 30)
        self.assertIn("/api/user/agent/conversation/v3/list", url)
        self.assertIn("count=30", url)
        detail = self.adapter.detail_url("c1", 60, 30)
        self.assertIn("conv_id=c1", detail)
        self.assertIn("offset=60", detail)

    def test_parse_list(self):
        payload = {
            "data": {
                "conversations": [
                    {"conv_id": "c1", "title": "标题", "create_time": 1755000000000, "message_count": 3},
                ],
                "next_cursor": 30,
                "hasMore": True,
                "total": 90,
            }
        }
        page = self.adapter.parse_list(payload, 30)
        self.assertEqual(len(page.items), 1)
        self.assertEqual(page.next_cursor, 30)
        self.assertIs(page.has_more, True)
        self.assertEqual(page.total, 90)
        record = self.adapter.conversation_record(page.items[0])
        self.assertEqual(record["conv_id"], "c1")
        self.assertEqual(record["created_at"], 1755000000)

    def test_parse_detail_and_message(self):
        payload = {
            "data": {
                "convs": [
                    {"id": "m1", "speaker": "human", "speech": "问题", "createTime": 1755000000},
                    {
                        "id": "m2",
                        "speaker": "ai",
                        "speech": None,
                        "speechesV2": [{"content": [{"type": "text", "msg": "回答"}]}],
                        "createTime": 1755000010,
                    },
                ],
                "hasMore": False,
            }
        }
        page = self.adapter.parse_detail(payload, 30)
        records = [self.adapter.message_record(item, "c1", i) for i, item in enumerate(page.messages)]
        self.assertEqual([r["role"] for r in records], ["user", "assistant"])
        self.assertEqual(records[1]["content"], "回答")
        self.assertFalse(page.has_more)

    def test_missing_msg_id_is_stable(self):
        item = {"role": 0, "content": "没有 id 的消息", "create_time": 1755000000}
        first = self.adapter.message_record(item, "c1", 0)
        second = self.adapter.message_record(item, "c1", 0)
        self.assertEqual(first["msg_id"], second["msg_id"])
        self.assertTrue(first["msg_id_synthetic"])


class FakeTransport(Transport):
    name = "fake"

    def __init__(self, list_payloads, detail_payloads):
        self.list_payloads = list_payloads
        self.detail_payloads = detail_payloads
        self.list_calls = 0
        self.detail_calls = 0

    def request(self, method, url, params=None, body=None) -> Response:
        if "list" in url:
            index = self.list_calls
            self.list_calls += 1
            payload = self.list_payloads[min(index, len(self.list_payloads) - 1)]
        else:
            self.detail_calls += 1
            query = parse_qs(urlparse(url).query)
            conv_id = query.get("conv_id", [""])[0]
            offset = int(query.get("offset", ["0"])[0])
            pages = self.detail_payloads[conv_id]
            payload = pages.get(offset, {"data": {"messages": []}})
        return Response(status=200, payload=payload, text=json.dumps(payload), url=url)

    def close(self):
        return


class PagingTest(unittest.TestCase):
    def setUp(self):
        self.adapter = get_adapter("yuanbao", load_product_config("yuanbao"))
        self.tmp = tempfile.TemporaryDirectory()
        self.layout = DataLayout(Path(self.tmp.name)).ensure()

    def tearDown(self):
        self.tmp.cleanup()

    def _runner(self, transport):
        return HarvestRunner(
            self.adapter,
            transport,
            self.layout,
            limiter=RateLimiter(0),
            detail_limiter=RateLimiter(0),
        )

    def test_pagination_and_resume(self):
        list_pages = [
            {
                "data": {
                    "conversations": [{"conv_id": "c1", "title": "A", "message_count": 3}],
                    "next_cursor": 30,
                    "hasMore": True,
                }
            },
            {
                "data": {
                    "conversations": [{"conv_id": "c2", "title": "B", "message_count": 2}],
                    "next_cursor": None,
                    "hasMore": False,
                }
            },
        ]
        detail = {
            "c1": {
                0: {
                    "data": {
                        "convs": [
                            {"id": "m1", "speaker": "human", "speech": "q1"},
                            {"id": "m2", "speaker": "ai", "speech": "a1"},
                            {"id": "m3", "speaker": "human", "speech": "q2"},
                        ],
                        "hasMore": False,
                    }
                }
            },
            "c2": {
                0: {
                    "data": {
                        "convs": [
                            {"id": "n1", "speaker": "human", "speech": "q"},
                            {"id": "n2", "speaker": "ai", "speech": "a"},
                        ],
                        "hasMore": False,
                    }
                }
            },
        }
        transport = FakeTransport(list_pages, detail)
        report = self._runner(transport).run()
        self.assertEqual(report.conversations, 2)
        self.assertEqual(report.messages, 5)
        self.assertFalse(report.gaps)
        self.assertTrue((self.layout.staging / "yuanbao" / "messages.jsonl").is_file())

        # 第二次运行：全部命中断点，不应重复请求/写入
        transport2 = FakeTransport(list_pages, detail)
        report2 = self._runner(transport2).run()
        self.assertEqual(report2.messages, 0)

    def test_list_variants_merged(self):
        pages = [
            {"data": {"conversations": [{"conv_id": "c1", "title": "A", "message_count": 1}], "hasMore": False}},
            {"data": {"conversations": [{"conv_id": "c2", "title": "B", "message_count": 1}], "hasMore": False}},
        ]
        detail = {
            "c1": {0: {"data": {"convs": [{"id": "m1", "speaker": "human", "speech": "q"}], "hasMore": False}}},
            "c2": {0: {"data": {"convs": [{"id": "n1", "speaker": "ai", "speech": "a"}], "hasMore": False}}},
        }
        report = self._runner(FakeTransport(pages, detail)).run(
            variants=["/api/user/agent/conversation/list_im"]
        )
        self.assertEqual(report.conversations, 2)
        self.assertEqual(report.messages, 2)
        self.assertEqual(report.list_variants_done, ["/api/user/agent/conversation/list_im"])

    def test_no_infinite_loop_on_stuck_cursor(self):
        stuck = {
            "data": {
                "conversations": [{"conv_id": "c1", "title": "A", "message_count": 0}],
                "next_cursor": 0,
                "hasMore": True,
            }
        }
        transport = FakeTransport([stuck], {"c1": {}})
        report = self._runner(transport).run()
        self.assertEqual(report.conversations, 1)
        self.assertTrue(any("游标未前进" in note for note in report.notes))

    def test_desc_order_is_reversed(self):
        self.adapter.detail_sort = "desc"
        list_pages = [
            {
                "data": {
                    "conversations": [{"conv_id": "c1", "title": "A", "message_count": 3}],
                    "hasMore": False,
                }
            }
        ]
        detail = {
            "c1": {
                0: {
                    "data": {
                        "convs": [
                            {"id": "m3", "speaker": "human", "speech": "3", "createTime": 300},
                            {"id": "m2", "speaker": "ai", "speech": "2", "createTime": 200},
                            {"id": "m1", "speaker": "human", "speech": "1", "createTime": 100},
                        ],
                        "hasMore": False,
                    }
                }
            }
        }
        report = self._runner(FakeTransport(list_pages, detail)).run()
        self.assertEqual(report.messages, 3)
        rows = [json.loads(line) for line in (self.layout.staging / "yuanbao" / "messages.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["msg_id"] for r in rows], ["m1", "m2", "m3"])
        self.assertEqual([r["seq"] for r in rows], [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
