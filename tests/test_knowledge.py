from __future__ import annotations

import json
import unittest

from aichatexport.knowledge import _merge_topics, _normalize_summary, _rule_summary
from aichatexport.knowledge.outline import TITLE_LIMIT, build_all


class FakeClient:
    """按需返回预设 JSON，其余情况返回 None 模拟调用失败。"""

    def __init__(self, payload: dict | None):
        self.payload = payload
        self.prompts: list[str] = []

    def chat_json(self, system: str, user: str):
        self.prompts.append(user)
        return self.payload, json.dumps(self.payload, ensure_ascii=False)


def _entry(conv_id: str, title: str, topics: list[str], points: list[str]):
    return {
        "conv_id": conv_id,
        "title": title,
        "source": "ima_pc",
        "summary": f"{title} 的摘要",
        "points": points,
        "steps": [],
        "pitfalls": [],
        "topics": topics,
        "degraded": False,
    }


class NormalizeSummaryTest(unittest.TestCase):
    def test_clamps_and_dedupes(self):
        data = _normalize_summary(
            {
                "summary": "x" * 300,
                "points": ["要点一", "要点一", "要点二"],
                "steps": ["第一步"],
                "pitfalls": [],
                "topics": ["主题甲"],
            }
        )
        self.assertLessEqual(len(data["summary"]), 200)
        self.assertEqual(data["points"], ["要点一", "要点二"])
        self.assertEqual(data["topics"], ["主题甲"])

    def test_rule_summary_uses_assistant_only(self):
        data = _rule_summary(
            "会话",
            [
                {"role": "user", "content": "用户提问不算知识点"},
                {"role": "assistant", "content": "第一条结论。补充说明。"},
            ],
        )
        self.assertEqual(len(data["points"]), 1)
        self.assertIn("第一条结论", data["points"][0])
        self.assertNotIn("用户提问", data["summary"])


class MergeTopicsTest(unittest.TestCase):
    def test_single_conversation_keeps_points(self):
        topics = _merge_topics([_entry("c1", "甲", ["调价"], ["要点 A"])], client=None)
        self.assertEqual(len(topics), 1)
        self.assertEqual(topics[0]["name"], "调价")
        self.assertEqual(topics[0]["points"][0]["conv_ids"], ["c1"])

    def test_cross_conversation_merge_maps_sources(self):
        entries = [
            _entry("c1", "甲", ["调价"], ["调价走审批", "调价留痕"]),
            _entry("c2", "乙", ["调价"], ["调价需同步库存"]),
        ]
        client = FakeClient(
            {
                "summary": "调价需审批并同步库存",
                "points": [
                    {"text": "调价走审批并同步库存", "sources": [0, 2]},
                    {"text": "非法来源", "sources": [99]},
                ],
            }
        )
        topics = _merge_topics(entries, client)
        self.assertEqual(len(topics), 1)
        topic = topics[0]
        self.assertEqual(topic["summary"], "调价需审批并同步库存")
        self.assertEqual(len(topic["points"]), 2)
        self.assertEqual(topic["points"][0]["text"], "调价走审批并同步库存")
        # 来源编号映射回会话，越界编号被丢弃
        self.assertEqual(topic["points"][0]["conv_ids"], ["c1", "c2"])
        self.assertEqual(topic["points"][1]["conv_ids"], [])

    def test_merge_falls_back_when_llm_fails(self):
        entries = [
            _entry("c1", "甲", ["调价"], ["同一个要点"]),
            _entry("c2", "乙", ["调价"], ["同一个要点", "另一个要点"]),
        ]
        topics = _merge_topics(entries, FakeClient(None))
        self.assertEqual(len(topics[0]["points"]), 2)


class OutlineTest(unittest.TestCase):
    def test_titles_and_refs(self):
        long_name = "很长的主题名称" * 5
        kb = {
            "counts": {"conversations": 1, "topics": 1, "points": 1},
            "conversations": [{"conv_id": "c1", "title": "甲", "summary": "", "points": ["p"]}],
            "topics": [
                {
                    "name": long_name,
                    "summary": "s",
                    "points": [{"text": "p" * 100, "conv_ids": ["c1"]}],
                    "conversation_ids": ["c1"],
                }
            ],
        }
        outlines = build_all(kb)
        titles = []

        def walk(node):
            titles.append(node["title"])
            for child in node.get("children") or []:
                walk(child)

        walk(outlines["topic"])
        self.assertTrue(all(len(t) <= TITLE_LIMIT for t in titles))
        self.assertEqual(outlines["conversation"]["children"][0]["refs"], [{"conv_id": "c1"}])


if __name__ == "__main__":
    unittest.main()
