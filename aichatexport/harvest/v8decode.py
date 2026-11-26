"""最小 V8 ValueSerializer 反序列化器。

为什么需要自己写：
 - Chromium 的 IndexedDB / Local Storage 里存的是 V8 序列化二进制，
   不是 JSON，也不是 UTF-16 明文；
 - `v8serialize` 在 Python 3.13 / Windows 上不一定装得上，而 L2 是方案书的兜底层，
   不能依赖一个装不上的包。

支持的标签集合覆盖 IndexedDB 缓存里实际出现的类型：
object / array / sparse array / string(latin1, utf16, utf8) / int32 / uint32 /
double / bool / null / undefined / date / map / set / regexp / arraybuffer / 引用。
遇到不支持的标签（BigInt / Wasm / 类型化数组视图）会抛 V8Error，上层退回到文本扫描。

格式参考 v8/src/objects/value-serializer.cc 的 Tag 枚举。
"""

from __future__ import annotations

import struct
from typing import Any

_VERSION_MAX = 32


class V8Error(RuntimeError):
    pass


class _Reader:
    def __init__(self, data: bytes, pos: int = 0, two_byte_in_chars: bool = False):
        self.data = data
        self.pos = pos
        # 不同 V8 版本对 two-byte string 的长度定义不同：字节数 vs 字符数
        self.two_byte_in_chars = two_byte_in_chars
        # V8 的反向引用表：所有 string / object / array 等按创建顺序占一个 id
        self.refs: list[Any] = []

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise V8Error("越界")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise V8Error("截断")
        chunk = self.data[self.pos : self.pos + size]
        self.pos += size
        return chunk

    def varint(self) -> int:
        result = 0
        shift = 0
        while True:
            byte = self.byte()
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return result
            shift += 7
            if shift > 63:
                raise V8Error("varint 过长")

    def zigzag(self) -> int:
        value = self.varint()
        return (value >> 1) ^ -(value & 1)

    def add_ref(self, value: Any) -> Any:
        self.refs.append(value)
        return value

    # ------------------------------------------------------------------
    def read_value(self) -> Any:
        tag = chr(self.byte())
        if tag in {" ", "?", "\x00"}:  # padding（新版本会用 0x00 对齐）/ verify object count
            if tag == "?":
                self.varint()
            return self.read_value()
        if tag == "T":
            return self.add_ref(True)
        if tag == "F":
            return self.add_ref(False)
        if tag == "_" or tag == "0":
            return self.add_ref(None)
        if tag == "I":
            return self.add_ref(self.zigzag())
        if tag == "U":
            return self.add_ref(self.varint())
        if tag == "N":
            return self.add_ref(struct.unpack("<d", self.take(8))[0])
        if tag == "D":
            return self.add_ref(struct.unpack("<d", self.take(8))[0])
        if tag in {'"', "S", "c"}:
            return self.add_ref(self._read_string(tag))
        if tag == "^":
            index = self.varint()
            if 0 <= index < len(self.refs):
                return self.refs[index]
            raise V8Error(f"无效引用 {index}")
        if tag == "o":
            obj: dict[str, Any] = {}
            self.add_ref(obj)
            while True:
                peek = self._peek()
                if peek == "{":
                    self.pos += 1
                    self.varint()  # numProperties
                    return obj
                key = self.read_value()
                if not isinstance(key, str):
                    key = str(key)
                obj[key] = self.read_value()
        if tag == "A":
            # 稠密数组：length + 元素 + 若干属性 + '$' + numProperties + length
            length = self.varint()
            if length > 5_000_000:
                raise V8Error("数组长度异常")
            arr: list[Any] = []
            self.add_ref(arr)
            for _ in range(length):
                arr.append(self.read_value())
            while True:
                peek = self._peek()
                if peek == "$":
                    self.pos += 1
                    self.varint()  # numProperties
                    self.varint()  # length
                    return arr
                key = self.read_value()
                value = self.read_value()
                if isinstance(key, str):
                    arr.append({key: value})
                else:
                    arr.append(value)
        if tag == "a":
            # 稀疏数组：length + key/value 对 + '@' + numProperties + length
            length = self.varint()
            arr = [None] * min(length, 1_000_000)
            self.add_ref(arr)
            while True:
                peek = self._peek()
                if peek == "@":
                    self.pos += 1
                    self.varint()
                    self.varint()
                    return arr
                index = self.read_value()
                value = self.read_value()
                if isinstance(index, int) and 0 <= index < len(arr):
                    arr[index] = value
        if tag == "@":
            size = self.varint()
            count = self.varint()
            arr = [None] * size
            self.add_ref(arr)
            for _ in range(count):
                index = self.varint()
                value = self.read_value()
                if 0 <= index < size:
                    arr[index] = value
            return arr
        if tag == "B":
            size = self.varint()
            return self.add_ref(self.take(size))
        if tag == ";":  # Map: 键值对直到 ':'
            out: dict[Any, Any] = {}
            self.add_ref(out)
            while True:
                if self._peek() == ":":
                    self.pos += 1
                    self.varint()
                    return out
                key = self.read_value()
                out[key if isinstance(key, (str, int, float, bool, type(None))) else str(key)] = self.read_value()
        if tag == "'":  # Set: 元素直到 ','
            out_list: list[Any] = []
            self.add_ref(out_list)
            while True:
                if self._peek() == ",":
                    self.pos += 1
                    self.varint()
                    return out_list
                out_list.append(self.read_value())
        if tag == "-":
            return self.add_ref(None)
        if tag in {"y", "x"}:
            return self.add_ref(tag == "y")
        if tag == "n":
            return self.add_ref(struct.unpack("<d", self.take(8))[0])
        if tag == "s":  # String object
            length = self.varint()
            return self.add_ref(self.take(length).decode("utf-8", "ignore"))
        if tag == "R":  # RegExp: 字符串 + flags
            pattern = self.read_value()
            try:
                self.varint()
            except V8Error:
                pass
            return self.add_ref(pattern)
        if tag == "r":  # Error
            try:
                message = self.read_value()
            except V8Error:
                message = "error"
            return self.add_ref({"__error__": message})
        raise V8Error(f"不支持的标签 {tag!r}")

    def _peek(self) -> str:
        if self.pos >= len(self.data):
            raise V8Error("截断")
        return chr(self.data[self.pos])

    def _read_string(self, tag: str) -> str:
        length = self.varint()
        if length > len(self.data) * 2 + 16:
            raise V8Error("字符串长度异常")
        if tag == "c":
            size = length * 2 if self.two_byte_in_chars else length
            return self.take(size).decode("utf-16-le", "ignore")
        raw = self.take(length)
        if tag == "S":
            return raw.decode("utf-8", "ignore")
        return raw.decode("latin-1")


def _candidates(data: bytes, head: int = 96, limit: int = 8) -> list[int]:
    positions = [0]
    for index, byte in enumerate(data[:head]):
        if byte == 0xFF and index not in positions:
            positions.append(index)
    return positions[:limit]


def loads(data: bytes) -> Any:
    """尝试从二进制中定位并解析 V8 序列化起始位置。"""
    if not data:
        raise V8Error("空数据")
    last_error: Exception | None = None
    for offset in _candidates(data):
        for in_chars in (False, True):
            try:
                reader = _Reader(data, offset, two_byte_in_chars=in_chars)
                if reader.byte() != 0xFF:
                    break
                version = reader.varint()
                if version > _VERSION_MAX:
                    break
                value = reader.read_value()
                if isinstance(value, (dict, list)):
                    return value
            except (V8Error, IndexError, struct.error, UnicodeDecodeError) as exc:
                last_error = exc
                continue
    raise V8Error(f"无法解析 V8 数据: {last_error}")
