from __future__ import annotations

import unittest

from unittest import mock

from aichatexport.harvest import orchestrator
from aichatexport.harvest.localcache import _qwen_sidebar_conversations
from aichatexport.harvest.qwenweb import _record_text


class DoubaoAutoSkipTest(unittest.TestCase):
    """豆包在线通道不可用：auto 模式应跳过 cdp，只尝试本地缓存。"""

    def test_auto_skips_cdp_when_online_unsupported(self):
        calls = []

        def fake_run_stage(stage, *args, **kwargs):
            calls.append(stage)
            from aichatexport.harvest.sink import HarvestReport

            return HarvestReport(product="doubao", method=stage)

        info = mock.Mock()
        info.cdp_open = True
        info.running = False
        info.to_dict.return_value = {}
        with mock.patch("aichatexport.harvest.orchestrator.detect_product", return_value=info), \
             mock.patch("aichatexport.harvest.orchestrator._run_stage", side_effect=fake_run_stage):
            orchestrator.run("doubao", mode="auto", data_root="D:/tmp/data")
        self.assertNotIn("cdp", calls)
        self.assertIn("cache", calls)


class QwenCdpDispatchTest(unittest.TestCase):
    """千问的 cdp 通道应走桌面端 CDP，而不是依赖 cacheKey 的通用通道。"""

    def test_cdp_uses_desktop_port(self):
        sentinel = object()
        with mock.patch("aichatexport.harvest.qwenweb.harvest", return_value=sentinel) as fake:
            result = orchestrator._run_stage(
                "cdp", "qwen", "D:/tmp/data", None, None, 10, None, None
            )
        self.assertIs(result, sentinel)
        kwargs = fake.call_args.kwargs
        self.assertEqual(kwargs["cdp_url"], "http://127.0.0.1:9225")
        self.assertEqual(fake.call_args.args[0], "qwen")

    def test_cdp_other_product_uses_generic(self):
        sentinel = object()
        with mock.patch("aichatexport.harvest.cdp.harvest", return_value=sentinel) as fake:
            result = orchestrator._run_stage(
                "cdp", "yuanbao", "D:/tmp/data", None, None, 10, None, None
            )
        self.assertIs(result, sentinel)
        self.assertEqual(fake.call_args.args[0], "yuanbao")


class QwenSidebarCacheTest(unittest.TestCase):
    """千问桌面端首页会话列表（Local Storage）的解析。"""

    def test_parse_first_page_sessions(self):
        text = (
            '{"value":{"items":['
            '{"sessionId":"abc123","summary":"古风视频提示词","createTime":1795614239597,'
            '"updatedTime":1795616168557},'
            '{"sessionId":"","summary":"无 id 被丢弃"},'
            '{"summary":"也没有 id"}'
            ']}}'
        )
        convs = _qwen_sidebar_conversations(text)
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv["conv_id"], "abc123")
        self.assertEqual(conv["title"], "古风视频提示词")
        self.assertEqual(conv["created_at"], 1795614239597)
        self.assertEqual(conv["updated_at"], 1795616168557)
        self.assertEqual(conv["message_count"], 0)
        self.assertTrue(conv["partial"])
        self.assertEqual(conv["source"], "qwen_pc")

    def test_empty_payload(self):
        self.assertEqual(_qwen_sidebar_conversations(""), [])
        self.assertEqual(_qwen_sidebar_conversations('{"value":{"items":[]}}'), [])


class QwenTextTest(unittest.TestCase):
    def test_extracts_user_and_iframe_answer(self):
        record = {
            "req_id": "r1",
            "request_messages": [
                {"mime_type": "image/url", "content": ""},
                {"mime_type": "text/plain", "content": "帮我解这道题"},
            ],
            "response_messages": [
                {"mime_type": "signal/post"},
                {"mime_type": "multi_load/iframe", "content": "解题思路\n\n答案"},
            ],
        }
        user, answer = _record_text(record)
        self.assertEqual(user, "帮我解这道题")
        self.assertEqual(answer, "解题思路\n\n答案")

    def test_prefers_text_answer(self):
        record = {
            "request_messages": [{"mime_type": "text/plain", "content": "问题"}],
            "response_messages": [
                {"mime_type": "multi_load/iframe", "content": "卡片"},
                {"mime_type": "text/markdown", "content": "正式回答"},
            ],
        }
        _user, answer = _record_text(record)
        self.assertEqual(answer, "正式回答")

    def test_empty_record(self):
        self.assertEqual(_record_text({}), ("", ""))


if __name__ == "__main__":
    unittest.main()
