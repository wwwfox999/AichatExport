"""纯标准库 LevelDB 读取（L2 用）。

为什么不直接用 plyvel：
 1. Windows 上 plyvel 需要本地编译，很多人装不上；
 2. Chromium 的 IndexedDB / Local Storage 只需要"读快照"，不需要写；
 3. 方案书 3.5 的 L2 定位是"能捞多少捞多少"，读不了 .ldb 就等于没实现。

所以这里实现了：
 - WAL（.log）记录解析
 - SSTable（.ldb/.sst）块解析（含 snappy 解压、前缀压缩 key）
 - 两者按 sequence number 合并，得到某个 key 的最新值

只用 struct / zlib 级别的标准库。若装了 plyvel，上层可优先用它（见 localcache）。
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Iterator

LOG_BLOCK_SIZE = 32768
HEADER_SIZE = 7
MAGIC = 0xDB4775248B80FB57


def _make_crc_table() -> list[int]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
        table.append(crc)
    return table


_CRC_TABLE = _make_crc_table()


def crc32c(data: bytes, crc: int = 0) -> int:
    crc ^= 0xFFFFFFFF
    for byte in data:
        crc = (crc >> 8) ^ _CRC_TABLE[(crc ^ byte) & 0xFF]
    return crc ^ 0xFFFFFFFF


def read_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("varint 越界")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint 过长")


# --------------------------------------------------------------------- snappy
def snappy_decompress(data: bytes) -> bytes:
    pos = 0
    length, pos = read_varint(data, pos)
    out = bytearray()
    while pos < len(data):
        tag = data[pos]
        pos += 1
        kind = tag & 0x03
        if kind == 0:  # literal
            size = tag >> 2
            if size < 60:
                size += 1
            else:
                nbytes = size - 59
                if pos + nbytes > len(data):
                    raise ValueError("snappy literal 头损坏")
                size = int.from_bytes(data[pos : pos + nbytes], "little") + 1
                pos += nbytes
            if pos + size > len(data):
                raise ValueError("snappy literal 越界")
            out += data[pos : pos + size]
            pos += size
        else:
            if kind == 1:
                if pos >= len(data):
                    raise ValueError("snappy copy1 越界")
                size = ((tag >> 2) & 0x07) + 4
                offset = ((tag >> 5) << 8) | data[pos]
                pos += 1
            elif kind == 2:
                size = (tag >> 2) + 1
                offset = int.from_bytes(data[pos : pos + 2], "little")
                pos += 2
            else:
                size = (tag >> 2) + 1
                offset = int.from_bytes(data[pos : pos + 4], "little")
                pos += 4
            start = len(out) - offset
            if start < 0 or offset <= 0:
                raise ValueError("snappy copy offset 非法")
            for i in range(size):
                out.append(out[start + i])
    if length != len(out):
        raise ValueError("snappy 长度不匹配")
    return bytes(out)


# ------------------------------------------------------------------ WAL (.log)
def iter_wal(path: str | Path) -> Iterator[tuple[bytes, bytes]]:
    """逐条产出 WAL 中的 (key, value)。

    只读，不校验 CRC（损坏块直接跳过，L2 的目标是尽量多捞）。
    """
    data = Path(path).read_bytes()
    pos = 0
    pending = b""
    in_fragment = False
    while pos + HEADER_SIZE <= len(data):
        block_offset = pos % LOG_BLOCK_SIZE
        if LOG_BLOCK_SIZE - block_offset < HEADER_SIZE:
            pos += LOG_BLOCK_SIZE - block_offset
            continue
        _crc, length, record_type = struct.unpack("<IHB", data[pos : pos + HEADER_SIZE])
        pos += HEADER_SIZE
        if record_type == 0 and length == 0:
            pos += LOG_BLOCK_SIZE - (pos % LOG_BLOCK_SIZE or LOG_BLOCK_SIZE)
            continue
        if pos + length > len(data):
            break
        chunk = data[pos : pos + length]
        pos += length

        if record_type == 1:  # FULL
            yield from _split_wal_record(chunk)
            pending = b""
            in_fragment = False
        elif record_type == 2:  # FIRST
            pending = chunk
            in_fragment = True
        elif record_type == 3 and in_fragment:  # MIDDLE
            pending += chunk
        elif record_type == 4 and in_fragment:  # LAST
            pending += chunk
            yield from _split_wal_record(pending)
            pending = b""
            in_fragment = False
        else:
            pending = b""
            in_fragment = False


def _split_wal_record(record: bytes) -> Iterator[tuple[bytes, bytes]]:
    """LevelDB 的 write batch：seq(8) + count(4) + [type(1) + key + value] * n。

    type==0 是删除记录，只带 key，没有 value。
    """
    if len(record) < 12:
        return
    _seq, count = struct.unpack("<QI", record[:12])
    pos = 12
    for _ in range(count):
        if pos >= len(record):
            return
        kind = record[pos]
        pos += 1
        try:
            keylen, pos = read_varint(record, pos)
            key = record[pos : pos + keylen]
            pos += keylen
            if kind == 0:
                yield key, b""
                continue
            vallen, pos = read_varint(record, pos)
            value = record[pos : pos + vallen]
            pos += vallen
        except ValueError:
            return
        yield key, value


# ------------------------------------------------------------------ SSTable
def _iter_block(content: bytes) -> Iterator[tuple[bytes, bytes]]:
    if len(content) < 4:
        return
    num_restarts = struct.unpack("<I", content[-4:])[0]
    restart_offset = len(content) - 4 - num_restarts * 4
    if restart_offset < 0:
        return
    pos = 0
    key = b""
    while pos < restart_offset:
        try:
            shared, pos = read_varint(content, pos)
            non_shared, pos = read_varint(content, pos)
            value_len, pos = read_varint(content, pos)
        except ValueError:
            return
        if pos + non_shared + value_len > len(content):
            return
        key = key[:shared] + content[pos : pos + non_shared]
        pos += non_shared
        value = content[pos : pos + value_len]
        pos += value_len
        yield key, value


def _read_block(data: bytes, offset: int, size: int) -> bytes | None:
    if offset + size + 5 > len(data):
        return None
    raw = data[offset : offset + size]
    compression = data[offset + size]
    if compression == 1:
        try:
            return snappy_decompress(raw)
        except ValueError:
            return None
    return raw


def iter_sstable(path: str | Path) -> Iterator[tuple[bytes, bytes]]:
    blob = Path(path).read_bytes()
    if len(blob) < 48:
        return
    footer = blob[-48:]
    magic = struct.unpack("<Q", footer[-8:])[0]
    if magic != MAGIC:
        return
    try:
        meta_off, pos = read_varint(footer, 0)
        meta_size, pos = read_varint(footer, pos)
        index_off, pos = read_varint(footer, pos)
        index_size, pos = read_varint(footer, pos)
    except ValueError:
        return
    index_block = _read_block(blob, index_off, index_size)
    if index_block is None:
        return
    for _sep, handle in _iter_block(index_block):
        try:
            off, pos2 = read_varint(handle, 0)
            size, _ = read_varint(handle, pos2)
        except ValueError:
            continue
        block = _read_block(blob, off, size)
        if block is None:
            continue
        yield from _iter_block(block)


def _user_key(internal: bytes) -> bytes:
    return internal[:-8] if len(internal) > 8 else internal


def _seq_type(internal: bytes) -> tuple[int, int]:
    if len(internal) < 8:
        return 0, 1
    trailer = struct.unpack("<Q", internal[-8:])[0]
    return trailer >> 8, trailer & 0xFF


def iter_entries(directory: str | Path, include_deletions: bool = False) -> dict[bytes, bytes]:
    """合并目录内所有 .ldb/.sst 与 .log，返回每个 key 的最新值。"""
    directory = Path(directory)
    latest: dict[bytes, tuple[int, int, bytes]] = {}

    def upsert(user_key: bytes, seq: int, kind: int, value: bytes) -> None:
        current = latest.get(user_key)
        if current is None or seq >= current[0]:
            latest[user_key] = (seq, kind, value)

    for sst in sorted(list(directory.glob("*.ldb")) + list(directory.glob("*.sst"))):
        try:
            for internal, value in iter_sstable(sst):
                seq, kind = _seq_type(internal)
                upsert(_user_key(internal), seq, kind, value)
        except (OSError, ValueError, struct.error):
            continue

    for log in sorted(directory.glob("*.log")):
        try:
            for internal, value in iter_wal(log):
                seq, kind = _seq_type(internal)
                upsert(_user_key(internal), seq, kind, value)
        except (OSError, ValueError, struct.error):
            continue

    return {
        key: value
        for key, (seq, kind, value) in latest.items()
        if include_deletions or kind != 0
    }


# ------------------------------------------------------------------ decoding
def decode_chromium_string(value: bytes) -> str:
    """Chromium Local Storage 的 value 前 1 字节是编码标记（0=UTF-16LE, 1=Latin-1）。

    IndexedDB / 其它场景可能没有前缀，这里依次尝试。
    """
    if not value:
        return ""
    body = value
    if body[:1] in (b"\x00", b"\x01") and len(body) > 1:
        if body[0] == 0:
            return body[1:].decode("utf-16-le", "ignore")
        return body[1:].decode("latin-1", "ignore")
    for encoding in ("utf-16-le", "utf-8"):
        try:
            text = body.decode(encoding)
        except UnicodeDecodeError:
            continue
        printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
        if text and printable / len(text) > 0.85:
            return text
    return body.decode("utf-8", "ignore")


def extract_strings(data: bytes, min_len: int = 4) -> list[str]:
    """从二进制里抠出可读字符串（UTF-8 与 UTF-16LE 都试）。"""
    found: list[str] = []
    for encoding, step in (("utf-8", 1), ("utf-16-le", 2)):
        current: list[str] = []
        for i in range(0, len(data) - step + 1, step):
            try:
                ch = data[i : i + step].decode(encoding)
            except UnicodeDecodeError:
                ch = ""
            if ch and (ch.isprintable() or ch in "\r\n\t"):
                current.append(ch)
            else:
                if len(current) >= min_len:
                    found.append("".join(current))
                current = []
        if len(current) >= min_len:
            found.append("".join(current))
    return found
