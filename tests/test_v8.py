from __future__ import annotations

import unittest

from aichatexport.harvest.localcache import parse_cache_key
from aichatexport.harvest.v8decode import V8Error, loads


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | 0x80 if value else byte)
        if not value:
            return bytes(out)


def v8_string(text: str, two_byte: bool = False) -> bytes:
    if two_byte:
        raw = text.encode("utf-16-le")
        # 按 V8 新格式：长度是字节数；并在需要时插入 0x00 对齐填充
        return b"\x00" + b"c" + varint(len(raw)) + raw
    raw = text.encode("latin-1")
    return b'"' + varint(len(raw)) + raw


def v8_object(pairs) -> bytes:
    out = bytearray(b"o")
    for key, value in pairs:
        out += v8_string(key) + value
    out += b"{" + varint(len(pairs))
    return bytes(out)


def v8_array(items) -> bytes:
    out = bytearray(b"A" + varint(len(items)))
    for item in items:
        out += item
    out += b"$" + varint(0) + varint(len(items))
    return bytes(out)


def serialize(root: bytes) -> bytes:
    return b"\xff" + varint(16) + root


class V8DecodeTest(unittest.TestCase):
    def test_object_and_array(self):
        message = v8_object(
            [
                ("id", v8_string("m1")),
                ("speaker", v8_string("human")),
                ("speech", v8_string("帮我查一下 SMB 端口", two_byte=True)),
                ("createTime", b"I" + varint(20)),
            ]
        )
        payload = serialize(
            v8_object(
                [
                    ("cacheKey", v8_string("_/api/user/agent/conversation/v1/detail|abc|0|30")),
                    (
                        "data",
                        v8_object(
                            [
                                ("id", v8_string("abc")),
                                ("title", v8_string("测试会话", two_byte=True)),
                                ("convs", v8_array([message])),
                                ("hasMore", b"F"),
                            ]
                        ),
                    ),
                ]
            )
        )
        obj = loads(payload)
        self.assertEqual(obj["cacheKey"], "_/api/user/agent/conversation/v1/detail|abc|0|30")
        self.assertEqual(obj["data"]["title"], "测试会话")
        self.assertEqual(obj["data"]["convs"][0]["speech"], "帮我查一下 SMB 端口")
        self.assertEqual(obj["data"]["convs"][0]["createTime"], 10)  # zigzag(20) == 10
        self.assertIs(obj["data"]["hasMore"], False)

    def test_padding_is_skipped(self):
        payload = serialize(v8_object([("a", b"\x00\x00F")]))
        self.assertIs(loads(payload)["a"], False)

    def test_invalid_data_raises(self):
        with self.assertRaises(V8Error):
            loads(b"\x01\x02\x03\x04")
        with self.assertRaises(V8Error):
            loads(b"")

    def test_cache_key_parsing(self):
        pattern = r'^(?:_)?(?P<path>/api/[^|]+)\|(?P<conv>[^|]*)\|(?P<offset>\d+)\|(?P<limit>\d+)$'
        kind, conv, offset, limit = parse_cache_key("_/api/user/agent/conversation/v1/detail|abc|30|30", pattern)
        self.assertEqual((kind, conv, offset, limit), ("detail", "abc", 30, 30))
        kind, conv, _, _ = parse_cache_key("_/api/user/agent/conversation/v3/list|cursor|0|30", pattern)
        self.assertEqual(kind, "list")
        self.assertIsNone(parse_cache_key("not-a-cache-key", pattern)[0])


if __name__ == "__main__":
    unittest.main()
