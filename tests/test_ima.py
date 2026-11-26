from __future__ import annotations

import unittest

from aichatexport.harvest.imaim import _answer_text, _msg_text


class ImaAnswerTest(unittest.TestCase):
    def test_nested_json_uses_text_field(self):
        raw = '{"Text":"第一段\\n\\n第二段"}'
        self.assertEqual(_answer_text(raw), "第一段\n\n第二段")

    def test_plain_text_passthrough(self):
        self.assertEqual(_answer_text("直接文本"), "直接文本")

    def test_empty_answer(self):
        self.assertEqual(_answer_text(None), "")

    def test_msg_text_extracts_question_and_answer(self):
        item = {
            "qa_msg": {
                "msg_seq_id": "abc",
                "create_ts": "1795140263961",
                "question": {"text": "问题"},
                "format_answer": {"answer": '{"Text":"回答"}'},
            }
        }
        q, a, seq_id, ts = _msg_text(item)
        self.assertEqual(q, "问题")
        self.assertEqual(a, "回答")
        self.assertEqual(seq_id, "abc")
        self.assertIsNotNone(ts)

    def test_msg_text_falls_back_to_processed_text(self):
        item = {"qa_msg": {"question": {"processed_text": "处理后的问题"}}}
        q, _a, seq_id, _ts = _msg_text(item)
        self.assertEqual(q, "处理后的问题")
        self.assertTrue(seq_id)


if __name__ == "__main__":
    unittest.main()
