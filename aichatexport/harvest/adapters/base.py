"""适配器协议与通用字段解析。

上层（harvest/normalize）只依赖 Adapter 协议，新增产品只需补一份 yaml
和少量的内容抽取钩子（方案书 8.1）。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Protocol
from urllib.parse import urlencode

from ...config import absolute

_MISSING = object()


def get_path(obj: Any, path: str | None, default: Any = None) -> Any:
    """支持 a.b.0.c 形式；任一层缺失返回 default。"""
    if not path:
        return default
    current = obj
    for part in str(path).split("."):
        if current is None:
            return default
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return default
        elif isinstance(current, dict):
            current = current.get(part, _MISSING)
            if current is _MISSING:
                return default
        else:
            return default
    return default if current is None else current


def pick(obj: Any, paths: Iterable[str], default: Any = None) -> Any:
    """按候选路径顺序取第一个非空值，兼容不同版本字段改名。"""
    for path in paths:
        value = get_path(obj, path, _MISSING)
        if value is not _MISSING and value not in ("", None, [], {}):
            return value
    return default


_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def normalize_ts(value: Any) -> int | None:
    """统一到秒级 epoch。

    方案书没有定义单位，而实际接口里秒/毫秒/微秒/ISO 字符串都可能出现，
    这里按数量级判定，避免 1755000000 与 1755000000000 混在一个库里。
    """
    if value in (None, "", 0, "0"):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        if _ISO_RE.match(text):
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return int(dt.timestamp())
            except ValueError:
                return None
        if text.isdigit():
            number = float(text)
        else:
            try:
                return int(float(text))
            except ValueError:
                return None
    if number <= 0:
        return None
    if number > 1e17:  # 纳秒
        return int(number / 1e9)
    if number > 1e14:  # 微秒
        return int(number / 1e6)
    if number > 1e11:  # 毫秒
        return int(number / 1e3)
    return int(number)


_STOP_ROLES = {"", "none", "null"}


def normalize_role(value: Any, mapping: dict[str, str] | None = None) -> str:
    mapping = {str(k).lower(): v for k, v in (mapping or {}).items()}
    key = str(value).strip().lower() if value is not None else ""
    if key in mapping:
        return mapping[key]
    if key in {"user", "human", "提问", "用户"}:
        return "user"
    if key in {"assistant", "ai", "bot", "model", "回答", "助手"}:
        return "assistant"
    if key in {"system", "系统"}:
        return "system"
    if key in {"tool", "function", "工具"}:
        return "tool"
    if key in _STOP_ROLES:
        return "assistant"
    return "user"


def stringify_content(value: Any) -> tuple[str, str]:
    """把多形态的 content 压成 (纯文本, content_type)。

    不同产品可能返回：
    - 纯字符串
    - {"text": "..."} / {"content": "..."} / {"value": "..."}
    - {"type": "code", "code": "..."} / card / image / file
    - [{"type": "text", "text": "..."}, ...]
    """
    if value is None:
        return "", "text"
    if isinstance(value, str):
        return value, ("markdown" if _looks_markdown(value) else "text")
    if isinstance(value, list):
        chunks: list[str] = []
        kinds: list[str] = []
        for part in value:
            text, kind = stringify_content(part)
            if text:
                chunks.append(text)
            kinds.append(kind)
        kind = kinds[0] if len(set(kinds)) == 1 else "mixed"
        return "".join(chunks), kind
    if isinstance(value, dict):
        kind = str(value.get("type") or value.get("content_type") or "").lower()
        if kind in {"code", "code_block"}:
            code = pick(value, ["code", "text", "content", "value"], "")
            lang = pick(value, ["language", "lang"], "")
            return f"```{lang}\n{code}\n```", "code"
        if kind in {"image", "img", "picture"}:
            url = pick(value, ["url", "src", "image_url"], "")
            return f"![image]({url})" if url else "", "image"
        if kind in {"file", "attachment"}:
            name = pick(value, ["file_name", "name", "title"], "file")
            url = pick(value, ["url", "download_url", "src"], "")
            return f"[{name}]({url})" if url else f"[{name}]", "file"
        for key in ("text", "content", "value", "answer", "query"):
            inner = value.get(key)
            if isinstance(inner, (str, list, dict)):
                text, sub_kind = stringify_content(inner)
                if text:
                    return text, (kind or sub_kind)
        return "", kind or "card"
    return str(value), "text"


def _looks_markdown(text: str) -> bool:
    return bool(re.search(r"(^#{1,6} |^\s*[-*] |\*\*.+?\*\*|```)", text, re.M))


class Adapter(Protocol):
    product: str

    def list_url(self, cursor: Any, limit: int) -> str: ...
    def parse_list(self, payload: Any, limit: int) -> "PageResult": ...
    def detail_url(self, conv_id: str, offset: int, limit: int) -> str: ...
    def parse_detail(self, payload: Any, limit: int) -> "DetailPage": ...
    def conversation_record(self, item: dict[str, Any]) -> dict[str, Any]: ...
    def message_record(self, item: dict[str, Any], conv_id: str, seq: int) -> dict[str, Any]: ...


@dataclass
class PageResult:
    items: list[dict[str, Any]]
    next_cursor: Any = None
    has_more: bool | None = None
    total: int | None = None
    exhausted: bool = False


@dataclass
class DetailPage:
    messages: list[dict[str, Any]] = field(default_factory=list)
    has_more: bool | None = None
    total: int | None = None


def parse_total(payload: Any, path: str | None) -> int | None:
    value = get_path(payload, path)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def load_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None


def build_query(params: dict[str, Any] | None) -> str:
    if not params:
        return ""
    clean = {k: v for k, v in params.items() if v is not None}
    return urlencode(clean)


def make_url(base_url: str, path: str, params: dict[str, Any] | None) -> str:
    url = absolute(base_url, path)
    query = build_query(params)
    if query:
        url += ("&" if "?" in url else "?") + query
    return url


def now_ts() -> int:
    return int(time.time())
