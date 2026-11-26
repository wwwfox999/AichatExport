from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from aichatexport.knowledge.outline import (
    MAX_CHILDREN,
    MAX_DEPTH,
    TITLE_LIMIT,
    build_all,
    limit_tree,
)
from aichatexport.mindmap.render import to_freemind, to_html, to_markdown, write_xmind
from aichatexport.mindmap.summarize import MAX_DEPTH as LLM_MAX_DEPTH, summarize_outline


class _StubClient:
    """只回放固定 JSON 的假客户端，避免单测访问外部模型。"""

    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def chat_json(self, system: str, user: str):
        self.calls += 1
        return self.payload, ""


def _depth(node: dict, depth: int = 1) -> int:
    children = node.get("children") or []
    if not children:
        return depth
    return max(_depth(c, depth + 1) for c in children)


def _titles(node: dict, out: list[str]) -> None:
    out.append(node.get("title") or "")
    for child in node.get("children") or []:
        _titles(child, out)


class OutlineTest(unittest.TestCase):
    def setUp(self):
        self.knowledge = {
            "counts": {"conversations": 1, "topics": 1, "points": 2},
            "conversations": [
                {
                    "conv_id": "c1",
                    "title": "工具选型",
                    "source": "ima_pc",
                    "summary": "选 SQLite 做本地存储",
                    "points": ["SQLite 足够", "Python 内置支持"],
                    "steps": [],
                    "pitfalls": [],
                }
            ],
            "topics": [
                {
                    "name": "本地存储",
                    "summary": "用 SQLite 即可",
                    "points": [
                        {"text": "SQLite 足够", "conv_ids": ["c1"]},
                        {"text": "Python 内置支持", "conv_ids": ["c1"]},
                    ],
                    "conversation_ids": ["c1"],
                }
            ],
        }

    def test_constraints(self):
        outlines = build_all(self.knowledge)
        self.assertEqual(set(outlines), {"topic", "conversation"})
        for view, outline in outlines.items():
            self.assertLessEqual(_depth(outline), MAX_DEPTH, view)
            titles: list[str] = []
            _titles(outline, titles)
            self.assertTrue(all(len(t) <= TITLE_LIMIT for t in titles), view)
            self.assertLessEqual(len(outline.get("children") or []), MAX_CHILDREN)
        topic = outlines["topic"]
        self.assertEqual(topic["title"], "我的知识库")
        self.assertEqual(topic["children"][0]["title"], "本地存储")

    def test_refs_traceable(self):
        outlines = build_all(self.knowledge)
        refs: list[dict] = []

        def collect(node):
            refs.extend(node.get("refs") or [])
            for child in node.get("children") or []:
                collect(child)

        collect(outlines["topic"])
        self.assertTrue(any(r.get("conv_id") == "c1" for r in refs))

    def test_limit_tree(self):
        deep = {"title": "r", "children": [{"title": str(i), "children": [{"title": "x", "children": [{"title": "y", "children": [{"title": "z"}]}]}]} for i in range(10)]}
        limited = limit_tree(deep)
        self.assertLessEqual(len(limited["children"]), MAX_CHILDREN)
        self.assertLessEqual(_depth(limited), MAX_DEPTH)


class SummarizeTest(unittest.TestCase):
    def setUp(self):
        self.knowledge = {
            "counts": {"topics": 1, "points": 2},
            "topics": [
                {
                    "name": "本地存储",
                    "summary": "用 SQLite 即可",
                    "points": [
                        {"text": "SQLite 足够", "conv_ids": ["c1"]},
                        {"text": "Python 内置支持", "conv_ids": ["c1"]},
                    ],
                    "conversation_ids": ["c1"],
                }
            ],
        }

    def test_outline_from_llm(self):
        payload = {
            "title": "知识库",
            "summary": "",
            "children": [
                {
                    "title": "存储选型",
                    "summary": "选轻量本地库",
                    "points": [1, 2],
                    "children": [{"title": "内置支持", "points": [2]}],
                }
            ],
        }
        client = _StubClient(payload)
        outline = summarize_outline(self.knowledge, client)
        self.assertIsNotNone(outline)
        self.assertEqual(client.calls, 1)
        self.assertEqual(outline["title"], "知识库")
        self.assertEqual(outline["summary"], "1 个主题 · 2 条要点")
        topic = outline["children"][0]
        self.assertEqual([r["conv_id"] for r in topic["refs"]], ["c1"])  # 同会话去重
        self.assertEqual(topic["children"][0]["refs"], [{"conv_id": "c1"}])

    def test_invalid_payload_falls_back(self):
        self.assertIsNone(summarize_outline(self.knowledge, _StubClient("不是 JSON")))
        self.assertIsNone(summarize_outline(self.knowledge, _StubClient({"title": "空"})))

    def test_depth_limited(self):
        deep = {"title": "1", "children": []}
        node = deep
        for level in range(2, 6):
            child = {"title": str(level), "children": []}
            node["children"].append(child)
            node = child
        outline = summarize_outline(self.knowledge, _StubClient(deep))
        self.assertIsNotNone(outline)
        self.assertLessEqual(_depth(outline), LLM_MAX_DEPTH)


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.outline = {
            "title": "根节点",
            "summary": "概要",
            "children": [
                {"title": "分支", "summary": "子概要", "refs": [{"conv_id": "c1", "msg_id": "m1"}], "children": [{"title": "叶子"}]}
            ],
        }

    def test_markdown(self):
        text = to_markdown(self.outline)
        self.assertIn("# 根节点", text)
        self.assertIn("## 分支", text)
        self.assertIn("c1/m1", text)

    def test_freemind(self):
        xml = to_freemind(self.outline)
        self.assertIn("<map version=\"1.0.1\">", xml)
        self.assertIn('TEXT="根节点（概要）"', xml)

    def test_xmind(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_xmind(self.outline, Path(tmp) / "m.xmind", "测试")
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                self.assertEqual(names, {"content.json", "metadata.json", "manifest.json"})
                content = json.loads(zf.read("content.json"))
                self.assertEqual(content[0]["title"], "测试")
                self.assertEqual(content[0]["rootTopic"]["title"], "根节点")
                child = content[0]["rootTopic"]["children"]["attached"][0]
                self.assertEqual(child["title"], "分支")
                self.assertEqual(child["notes"]["plain"]["content"], "子概要")

    def test_html_has_no_placeholders(self):
        page = to_html(self.outline, "测试脑图")
        self.assertIn("测试脑图", page)
        self.assertNotIn("{title}", page)
        self.assertNotIn("{{", page)
        self.assertIn("const outline =", page)


if __name__ == "__main__":
    unittest.main()
