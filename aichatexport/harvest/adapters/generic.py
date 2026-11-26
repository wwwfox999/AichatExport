"""配置驱动的通用适配器。

接口路径、参数名、分页方式、字段位置都在 yaml 里，客户端升级后只改配置。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable

from ..sink import content_hash
from ...config import ConfigError
from .base import (
    _MISSING,
    DetailPage,
    PageResult,
    build_query,
    get_path,
    make_url,
    normalize_role,
    normalize_ts,
    now_ts,
    parse_total,
    pick,
    stringify_content,
)

_URL_RE = re.compile(r"https?://[^\s<>\"'）)】]+")


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    return None


def _format_value(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, str) and "{" in value:
        try:
            return value.format(**context)
        except (KeyError, IndexError):
            return value
    return value


def _get_any(payload: Any, spec: Any, default: Any = None) -> Any:
    """配置里可以写多个候选路径，兼容 has_more / hasMore 这类改名。"""
    if isinstance(spec, (list, tuple)):
        for path in spec:
            value = get_path(payload, path, _MISSING)
            if value is not _MISSING and value is not None:
                return value
        return default
    return get_path(payload, spec, default)


class GenericAdapter:
    product = "generic"

    def __init__(self, product: str, cfg: dict[str, Any]):
        self.product = product
        self.cfg = cfg
        api = cfg.get("api") or {}
        web = cfg.get("web") or {}
        self.base_url = str(api.get("base_url") or web.get("origin") or "").rstrip("/")
        self.list_spec: dict[str, Any] = api.get("list") or {}
        self.detail_spec: dict[str, Any] = api.get("detail") or {}
        self.role_map: dict[str, str] = cfg.get("role_map") or {}
        self.page_size = int(api.get("page_size") or self.detail_spec.get("page_size") or 30)
        self.detail_sort = str(self.detail_spec.get("sort") or "asc").lower()
        self.collect_method = "cdp"

    def _require_path(self, spec: dict[str, Any], name: str) -> str:
        path = spec.get("path")
        if not path:
            raise ConfigError(
                f"{self.product}: api.{name}.path 未配置。"
                f"先运行 `python -m aichatexport sniff --product {self.product}` "
                "抓取真实请求并回填配置（HTTP 采集需要它，本地缓存不需要）"
            )
        return str(path)

    # ---------------------------------------------------------------- urls
    def list_url(self, cursor: Any, limit: int, path: str | None = None) -> str:
        spec = self.list_spec
        path = path or self._require_path(spec, "list")
        context = {"cursor": "" if cursor is None else cursor, "limit": limit, "offset": cursor, "page": cursor}
        params = {k: _format_value(v, context) for k, v in (spec.get("params") or {}).items()}
        path = str(path).format(**context)
        return make_url(self.base_url, path, params)

    def detail_url(self, conv_id: str, offset: int, limit: int) -> str:
        spec = self.detail_spec
        path = self._require_path(spec, "detail")
        context = {"conv_id": conv_id, "offset": offset, "limit": limit, "cursor": offset}
        params = {k: _format_value(v, context) for k, v in (spec.get("params") or {}).items()}
        path = path.format(**context)
        return make_url(self.base_url, path, params)

    def list_query(self, cursor: Any, limit: int) -> str:
        return build_query({"cursor": cursor, "count": limit})

    # -------------------------------------------------------------- parsing
    def parse_list(self, payload: Any, limit: int) -> PageResult:
        resp = self.list_spec.get("response") or {}
        items = _get_any(payload, resp.get("items")) or []
        if isinstance(items, dict):
            items = list(items.values())
        if not isinstance(items, list):
            items = []
        items = [x for x in items if isinstance(x, dict)]
        next_cursor = _get_any(payload, resp.get("next_cursor"))
        has_more = _as_bool(_get_any(payload, resp.get("has_more")))
        total = None
        if isinstance(resp.get("total"), (list, tuple)):
            for path in resp["total"]:
                total = parse_total(payload, path)
                if total is not None:
                    break
        else:
            total = parse_total(payload, resp.get("total"))
        return PageResult(items=items, next_cursor=next_cursor, has_more=has_more, total=total)

    def parse_detail(self, payload: Any, limit: int) -> DetailPage:
        resp = self.detail_spec.get("response") or {}
        items = _get_any(payload, resp.get("items")) or []
        if not isinstance(items, list):
            items = []
        items = [x for x in items if isinstance(x, dict)]
        has_more = _as_bool(_get_any(payload, resp.get("has_more")))
        total = None
        if isinstance(resp.get("total"), (list, tuple)):
            for path in resp["total"]:
                total = parse_total(payload, path)
                if total is not None:
                    break
        else:
            total = parse_total(payload, resp.get("total"))
        return DetailPage(messages=items, has_more=has_more, total=total)

    # ------------------------------------------------------------- records
    def conversation_record(self, item: dict[str, Any]) -> dict[str, Any]:
        fields = self.cfg.get("fields", {}).get("conversation") or {}
        conv_id = pick(item, fields.get("conv_id", ["id", "conv_id", "conversation_id"]))
        if conv_id is None:
            conv_id = content_hash("conv", item.get("title"), item.get("created_at"))[:16]
        created = normalize_ts(pick(item, fields.get("created_at", ["created_at", "create_time"])))
        updated = normalize_ts(pick(item, fields.get("updated_at", ["updated_at", "update_time"]))) or created
        return {
            "schema_version": "1.0",
            "source": f"{self.product}_pc",
            "conv_id": str(conv_id),
            "title": str(pick(item, fields.get("title", ["title", "name", "conv_title"]), "未命名会话")),
            "created_at": created,
            "updated_at": updated,
            "message_count": _int_or_none(pick(item, fields.get("message_count", ["message_count", "msg_count"]))),
            "model": pick(item, fields.get("model", ["model", "model_name"]), None),
            "is_deleted": bool(pick(item, fields.get("is_deleted", ["is_deleted"]), False)),
            "collect_method": self.collect_method,
            "collect_at": now_ts(),
            "raw": safe_raw({k: v for k, v in item.items() if k != "messages"}),
        }

    def message_record(self, item: dict[str, Any], conv_id: str, seq: int) -> dict[str, Any]:
        fields = self.cfg.get("fields", {}).get("message") or {}
        msg_id = pick(item, fields.get("msg_id", ["msg_id", "id", "message_id"]))
        role_raw = pick(item, fields.get("role", ["role", "sender", "from"]), "user")
        role = normalize_role(role_raw, self.role_map)
        raw_content = pick(item, fields.get("content", ["content", "text", "message"]), "")
        text, content_type = stringify_content(raw_content)
        text, content_type = self.content_hook(item, text, content_type)
        ts = normalize_ts(pick(item, fields.get("ts", ["ts", "create_time", "created_at", "time"])))
        if not msg_id:
            msg_id = content_hash(conv_id, role, ts, text)[:16]
            synthetic = True
        else:
            synthetic = False
        refs = self.refs_from(item, text)
        parent = pick(item, fields.get("parent_id", ["parent_id", "parent_msg_id"]), None)
        return {
            "schema_version": "1.0",
            "source": f"{self.product}_pc",
            "conv_id": conv_id,
            "msg_id": str(msg_id),
            "parent_id": str(parent) if parent else None,
            "role": role,
            "content_type": content_type,
            "content": text,
            "content_md": text if content_type in {"markdown", "code"} else "",
            "ts": ts,
            "seq": seq,
            "refs": refs,
            "attachments": [
                {"att_id": a["att_id"], "name": a["name"], "url": a["url"]}
                for a in self.attachments_from(item, conv_id, str(msg_id))
            ],
            "edited": bool(pick(item, fields.get("edited", ["edited", "is_edited"]), False)),
            "msg_id_synthetic": synthetic,
            "raw": safe_raw(item),
        }

    def content_hook(self, item: dict[str, Any], text: str, content_type: str) -> tuple[str, str]:
        """产品特化：默认原样返回。"""
        return text, content_type

    def refs_from(self, item: dict[str, Any], text: str) -> list[dict[str, Any]]:
        """默认只收正文里的 URL；产品有引用块时覆盖此方法。"""
        return [{"type": "url", "url": u} for u in _URL_RE.findall(text)[:20]]

    def attachments_from(self, item: dict[str, Any], conv_id: str, msg_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for block in iter_blocks(item.get("content")):
            if not isinstance(block, dict):
                continue
            kind = str(block.get("type") or "").lower()
            if kind not in {"image", "img", "picture", "file", "attachment"}:
                continue
            url = pick(block, ["url", "src", "image_url", "download_url"], "")
            if not url:
                continue
            out.append(
                {
                    "schema_version": "1.0",
                    "source": f"{self.product}_pc",
                    "conv_id": conv_id,
                    "msg_id": msg_id,
                    "att_id": hashlib.sha1(url.encode("utf-8")).hexdigest()[:16],
                    "kind": "image" if kind in {"image", "img", "picture"} else "file",
                    "name": pick(block, ["file_name", "name", "title"], ""),
                    "url": url,
                    "local_path": None,
                    "sha256": None,
                    "collect_method": self.collect_method,
                }
            )
        return out


def iter_blocks(value: Any, depth: int = 0) -> Iterable[Any]:
    if depth > 3:
        return
    if isinstance(value, list):
        for item in value:
            yield from iter_blocks(item, depth + 1)
    elif isinstance(value, dict):
        yield value
        for key in ("content", "blocks", "items", "parts", "data"):
            if key in value:
                yield from iter_blocks(value[key], depth + 1)


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def safe_raw(value: Any, depth: int = 3, seen: set[int] | None = None) -> Any:
    """保留原始字段用于回溯，但裁剪深度并打断循环引用。

    V8 反序列化出来的对象可能自引用（doubao 的会话对象就有），
    直接 json.dumps 会抛 Circular reference。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if depth < 0:
        return "<deep>"
    seen = seen if seen is not None else set()
    if id(value) in seen:
        return "<ref>"
    seen = seen | {id(value)}
    if isinstance(value, dict):
        return {str(k): safe_raw(v, depth - 1, seen) for k, v in list(value.items())[:60]}
    if isinstance(value, (list, tuple)):
        return [safe_raw(v, depth - 1, seen) for v in list(value)[:60]]
    return str(value)[:200]
