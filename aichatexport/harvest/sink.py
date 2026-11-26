"""落盘：原始响应、分阶段 JSONL、断点状态。

采集层的产物全部是 JSONL（方案书设计原则 1：采集与加工解耦）。
写入统一走 append_unique，避免重复跑同一条链路时把文件撑大。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

_SAFE = re.compile(r"[^0-9A-Za-z._-]+")


def safe_name(value: str, limit: int = 80) -> str:
    text = _SAFE.sub("_", str(value)).strip("_")
    return (text or "unknown")[:limit]


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def write_json_atomic(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, default=str)
        fh.write("\n")
    os.replace(tmp, path)


class JsonlAppender:
    """按主键去重的追加写入器。compact() 会把重复行重写掉。"""

    def __init__(self, path: str | Path, key: tuple[str, ...] = ("conv_id", "msg_id")):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.key = key
        self._seen: set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._seen.add(self._key(rec))

    def _key(self, rec: dict[str, Any]) -> str:
        parts = []
        for field in self.key:
            value = rec.get(field)
            if value is None and field == "msg_id":
                # 无 msg_id 时按方案书 4.4 生成稳定 ID
                parts.append(str(rec.get("seq", "")))
            else:
                parts.append(str(value))
        return "\x1f".join(parts)

    def __contains__(self, rec: dict[str, Any]) -> bool:
        return self._key(rec) in self._seen

    def write(self, rec: dict[str, Any]) -> bool:
        key = self._key(rec)
        if key in self._seen:
            return False
        self._seen.add(key)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(dumps(rec) + "\n")
        return True

    def write_many(self, recs: Iterable[dict[str, Any]]) -> int:
        return sum(1 for rec in recs if self.write(rec))

    def count(self) -> int:
        return len(self._seen)

    def compact(self) -> int:
        if not self.path.is_file():
            return 0
        rows: dict[str, dict[str, Any]] = {}
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                rows[self._key(rec)] = rec
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for rec in rows.values():
                fh.write(dumps(rec) + "\n")
        os.replace(tmp, self.path)
        self._seen = set(rows)
        return len(rows)


class RawStore:
    """原始响应落盘，便于换模型 / 换解析器后离线重放。"""

    def __init__(self, base: Path):
        self.base = Path(base)

    def save(self, kind: str, name: str, meta: dict[str, Any], body: Any) -> Path:
        path = self.base / kind / f"{safe_name(name)}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, {"meta": meta, "body": body})
        return path


class StageWriter:
    """staging/<product>/{conversations,messages,attachments}.jsonl"""

    def __init__(self, root: Path, product: str):
        self.dir = Path(root) / product
        self.dir.mkdir(parents=True, exist_ok=True)
        self.conversations = JsonlAppender(self.dir / "conversations.jsonl", ("conv_id",))
        self.messages = JsonlAppender(self.dir / "messages.jsonl", ("conv_id", "msg_id"))
        self.attachments = JsonlAppender(self.dir / "attachments.jsonl", ("conv_id", "att_id"))

    def write_conversation(self, rec: dict[str, Any]) -> bool:
        return self.conversations.write(rec)

    def write_messages(self, conv_id: str, recs: Iterable[dict[str, Any]]) -> int:
        return self.messages.write_many(recs)

    def write_attachments(self, conv_id: str, recs: Iterable[dict[str, Any]]) -> int:
        return self.attachments.write_many(recs)

    def compact(self) -> None:
        for writer in (self.conversations, self.messages, self.attachments):
            writer.compact()


def content_hash(*parts: Any) -> str:
    payload = "\x1f".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()
