"""L2：本地缓存（离线兜底 + 补历史残留，方案书 3.5）。

实现上的两个关键点：
 1. 必须整目录快照后解析：客户端运行中 LevelDB 有 LOCK，直接读会拿到撕裂数据。
 2. 不依赖 plyvel：用 leveldb_read 里的纯标准库实现读 .log + .ldb。

元宝把接口响应按 `cacheKey = 接口路径|参数` 缓存，因此能还原出分页响应；
豆包的正文在 Local Storage 的 UTF-16 字符串里，只能做尽力而为的提取。
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..config import DataLayout, load_product_config
from .adapters import get_adapter
from .adapters.base import get_path, normalize_ts, stringify_content
from .detect import detect_product, is_process_running
from .leveldb_read import decode_chromium_string, iter_entries
from .runner import HarvestReport
from .sink import StageWriter, content_hash, write_json_atomic

_COPY_ITEMS = ("Local Storage", "IndexedDB", "Network", "Cookies", "Local State", "Last Version")


@dataclass
class Snapshot:
    source: Path
    dest: Path
    warnings: list[str] = field(default_factory=list)

    def path(self, *parts: str) -> Path:
        return self.dest.joinpath(*parts)


def snapshot_profile(profile: str | Path, dest: str | Path, clean: bool = True) -> Snapshot:
    profile = Path(profile)
    dest = Path(dest)
    if clean and dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    for name in _COPY_ITEMS:
        src = profile / name
        if not src.exists():
            continue
        target = dest / name
        try:
            if src.is_dir():
                shutil.copytree(src, target, dirs_exist_ok=True, ignore_dangling_symlinks=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
        except (OSError, shutil.Error) as exc:
            warnings.append(f"复制 {name} 失败: {exc}")

    # 有的版本把 Local State 放在 profile 的上一层
    parent_state = profile.parent / "Local State"
    if parent_state.is_file() and not (dest / "Local State").is_file():
        try:
            shutil.copy2(parent_state, dest / "Local State")
        except OSError as exc:
            warnings.append(f"复制 Local State 失败: {exc}")
    return Snapshot(profile, dest, warnings)


# ------------------------------------------------------------------ storage
def read_local_storage(profile_or_snapshot: str | Path) -> dict[str, str]:
    base = Path(profile_or_snapshot)
    for candidate in (base / "Local Storage" / "leveldb", base / "Local Storage"):
        if candidate.is_dir():
            base = candidate
            break
    else:
        return {}

    entries = iter_entries(base)
    out: dict[str, str] = {}
    for raw_key, raw_value in entries.items():
        key = raw_key.decode("utf-8", "ignore")
        if "\x00" in key:
            _origin, _, key = key.partition("\x00")
        if not key:
            continue
        out[key] = decode_chromium_string(raw_value)
    return out


def read_indexeddb(profile_or_snapshot: str | Path, patterns: Iterable[str] = ()) -> list[tuple[bytes, bytes, str]]:
    base = Path(profile_or_snapshot) / "IndexedDB"
    if not base.is_dir():
        return []
    dirs = [p for p in base.iterdir() if p.is_dir()]
    if patterns:
        selected = []
        for pattern in patterns:
            selected.extend(base.glob(pattern))
        dirs = sorted({p for p in selected if p.is_dir()}) or dirs

    out: list[tuple[bytes, bytes, str]] = []
    for directory in dirs:
        try:
            entries = iter_entries(directory)
        except (OSError, ValueError):
            continue
        for key, value in entries.items():
            out.append((key, value, directory.name))
    return out


# ------------------------------------------------------------- payload 提取
def _try_v8(value: bytes) -> Any:
    """IndexedDB 的值是 V8 序列化二进制，优先用自带的解码器。"""
    try:
        from .v8decode import V8Error, loads as v8_loads
    except ImportError:  # pragma: no cover
        v8_loads = None
        V8Error = Exception  # type: ignore

    if v8_loads is not None:
        try:
            return v8_loads(value)
        except V8Error:
            pass
    try:
        import v8serialize  # type: ignore
    except ImportError:
        return None
    for offset in (1, 0):  # IndexedDB 值前面可能有 1 字节版本号
        try:
            return v8serialize.loads(value[offset:])
        except Exception:
            continue
    return None


def parse_cache_key(key: str, pattern: str | None) -> tuple[str | None, str | None, int, int]:
    """从 `_/api/.../detail|<conv>|0|30` 这类 cacheKey 里取分页信息。"""
    if not key:
        return None, None, 0, 0
    match = re.search(pattern, key) if pattern else None
    if match:
        groups = match.groupdict()
        path = groups.get("path") or key
        kind = "detail" if "detail" in path else ("list" if "list" in path else None)
        return kind, groups.get("conv") or None, int(groups.get("offset") or 0), int(groups.get("limit") or 30)
    if re.search(r"/detail\|", key):
        parts = key.split("|")
        if len(parts) >= 4:
            return "detail", parts[1] or None, int(parts[2] or 0), int(parts[3] or 30)
    if re.search(r"/conversation/(?:v3/list|list_im|listq)", key):
        return "list", None, 0, 30
    return None, None, 0, 0


def _decode_idb_key(raw: bytes) -> str:
    """IndexedDB 的 key 是二进制编码的字符串（UTF-16LE），尽量还原。"""
    for marker in (b"/\x00a\x00p\x00i\x00", b"/\x00"):
        index = raw.find(marker)
        if index >= 0:
            start = index - 1 if index >= 1 and raw[index - 1] == 0 else index
            text = raw[start:].decode("utf-16-le", "ignore")
            return text.split("\x00")[0]
    text = raw.decode("latin-1", "ignore")
    return "".join(ch for ch in text if ch.isprintable())


def _conversation_from_detail(product: str, data: dict[str, Any], conv_id: str) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    title = data.get("title") or data.get("sessionTitle") or ""
    return {
        "schema_version": "1.0",
        "source": f"{product}_pc",
        "conv_id": conv_id,
        "title": str(title),
        "created_at": normalize_ts(data.get("firstRepliedAt") or data.get("createTime")),
        "updated_at": normalize_ts(data.get("lastRepliedAt") or data.get("version")),
        "message_count": int(data.get("maxIndex") or 0) or None,
        "model": data.get("chatModelId") or data.get("modelId"),
        "is_deleted": bool(data.get("deletedAt")),
        "collect_method": "cache",
        "collect_at": int(time.time()),
        "partial": True,
    }


def find_json_objects(text: str, limit: int = 40) -> list[Any]:
    decoder = json.JSONDecoder()
    found: list[Any] = []
    index = 0
    length = len(text)
    while index < length and len(found) < limit:
        pos = min(
            (p for p in (text.find("{", index), text.find("[", index)) if p >= 0),
            default=-1,
        )
        if pos < 0:
            break
        try:
            obj, end = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            index = pos + 1
            continue
        if isinstance(obj, (dict, list)) and obj:
            found.append(obj)
        index = max(end, pos + 1)
    return found


def _walk_payloads(obj: Any, depth: int = 0) -> Iterable[Any]:
    if depth > 3:
        return
    if isinstance(obj, (dict, list)):
        yield obj
        if isinstance(obj, dict):
            for key in ("data", "result", "response", "body", "value"):
                if key in obj:
                    yield from _walk_payloads(obj[key], depth + 1)
        elif obj and all(isinstance(x, dict) for x in obj[:5]):
            for item in obj[:5]:
                yield from _walk_payloads(item, depth + 1)


def _looks_like_messages(obj: Any) -> bool:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in {"messages", "message_list", "msgs", "convs"} and isinstance(value, list):
                return True
            if isinstance(value, (dict, list)) and _looks_like_messages(value):
                return True
    return False


def _looks_like_conversations(obj: Any) -> bool:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in {"conversations", "conversation_list", "sessions", "chat_list"} and isinstance(value, list):
                return True
            if isinstance(value, (dict, list)) and _looks_like_conversations(value):
                return True
    return False


@dataclass
class CacheExtract:
    conversations: list[dict[str, Any]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _message_like(item: dict[str, Any]) -> bool:
    keys = set(item)
    return bool(keys & {"role", "sender", "msg_id", "message_id"}) and bool(
        keys & {"content", "text", "message"}
    )


def _apply_conversation_limit(result: CacheExtract, limit: int | None) -> None:
    """最多会话：保留最近更新的 N 个会话，丢弃其余会话及其消息/附件。"""
    if not limit or limit <= 0 or len(result.conversations) <= limit:
        return
    keep = sorted(
        result.conversations,
        key=lambda c: normalize_ts(c.get("updated_at")) or 0,
        reverse=True,
    )[:limit]
    keep_ids = {c["conv_id"] for c in keep}
    result.conversations = keep
    result.messages = [m for m in result.messages if m.get("conv_id") in keep_ids]
    result.attachments = [a for a in result.attachments if a.get("conv_id") in keep_ids]


def _qwen_sidebar_conversations(text: str) -> list[dict[str, Any]]:
    """千问桌面端（Qianwen）只缓存首页会话列表。

    Local Storage 键形如 `qw_cache_sidebar:<uid>:first-page-sessions`，
    值是 {"value": {"items": [{sessionId, summary, createTime, updatedTime, ...}]}}。
    只有列表、没有消息正文，因此记录标 partial=True、message_count=0。
    """
    out: list[dict[str, Any]] = []
    for payload in find_json_objects(text, limit=4):
        items: Any = None
        if isinstance(payload, dict):
            value = payload.get("value")
            if isinstance(value, dict) and isinstance(value.get("items"), list):
                items = value["items"]
            elif isinstance(payload.get("items"), list):
                items = payload["items"]
        elif isinstance(payload, list):
            items = payload
        for item in items or []:
            if not isinstance(item, dict):
                continue
            conv_id = str(item.get("sessionId") or item.get("session_id") or item.get("id") or "").strip()
            if not conv_id:
                continue
            out.append(
                {
                    "schema_version": "1.0",
                    "source": "qwen_pc",
                    "conv_id": conv_id,
                    "title": str(item.get("summary") or item.get("title") or "").strip() or "千问会话",
                    "created_at": item.get("createTime") or item.get("created_at"),
                    "updated_at": item.get("updatedTime") or item.get("modifiedTime") or item.get("updated_at"),
                    "message_count": int(item.get("message_count") or 0),
                    "model": item.get("model"),
                    "is_deleted": bool(item.get("is_deleted") or False),
                    "collect_method": "cache",
                    "collect_at": int(__import__("time").time()),
                    "partial": True,
                }
            )
    return out


def extract_from_cache(
    product: str,
    profile: str | Path,
    layout: DataLayout,
    config_dir: str | None = None,
    limit: int | None = None,
    stop_event: threading.Event | None = None,
) -> CacheExtract:
    cfg = load_product_config(product, config_dir)
    adapter = get_adapter(product, cfg, config_dir)
    adapter.collect_method = "cache"
    cache_cfg = cfg.get("cache") or {}
    key_re = cache_cfg.get("response_key_regex")
    limit = int(getattr(adapter, "page_size", 30))
    result = CacheExtract()

    conv_meta: dict[str, dict[str, Any]] = {}
    conv_items: dict[str, list[dict[str, Any]]] = {}

    # 1) IndexedDB：元宝这类"按接口缓存响应"的客户端
    for raw_key, raw_value, origin in read_indexeddb(profile, cache_cfg.get("indexeddb_patterns") or ()):
        if stop_event is not None and stop_event.is_set():
            break
        obj = _try_v8(raw_value)
        payloads: list[Any] = []
        if isinstance(obj, dict) and isinstance(obj.get("cacheKey"), str):
            # cacheKey 是权威标识：接口路径 + 参数都在里面
            payloads = [obj]
        elif obj is not None:
            payloads = list(_walk_payloads(obj))
        else:
            text = decode_chromium_string(raw_value)
            if text:
                payloads = find_json_objects(text)

        # LevelDB 的 key 本身也可能就是 cacheKey（UTF-16 编码）
        key_hint = parse_cache_key(_decode_idb_key(raw_key), key_re)

        for payload in payloads:
            hint = key_hint
            if isinstance(payload, dict) and isinstance(payload.get("cacheKey"), str):
                hint = parse_cache_key(payload["cacheKey"], key_re)
            kind, conv_hint, _offset, page_limit = hint
            page_limit = page_limit or limit

            if kind == "list" or (kind is None and _looks_like_conversations(payload)):
                page = adapter.parse_list(payload, page_limit)
                for item in page.items:
                    rec = adapter.conversation_record(item)
                    conv_meta.setdefault(rec["conv_id"], rec)
                    # 有的客户端把首屏消息直接塞在会话对象里（豆包就是）
                    embedded = item.get("messages")
                    if isinstance(embedded, list) and embedded:
                        conv_items.setdefault(rec["conv_id"], []).extend(
                            [x for x in embedded if isinstance(x, dict)]
                        )
            if kind == "detail" or (kind is None and _looks_like_messages(payload)):
                page = adapter.parse_detail(payload, page_limit)
                items = page.messages
                if not items and isinstance(payload, list):
                    items = [x for x in payload if isinstance(x, dict) and _message_like(x)]
                if items:
                    conv_id = conv_hint
                    if not conv_id and isinstance(payload, dict) and isinstance(payload.get("data"), dict):
                        conv_id = str(payload["data"].get("id") or payload["data"].get("convId") or "")
                    if not conv_id:
                        conv_id = "cache-" + content_hash(items[0].get("id"), len(items))[:12]
                    conv_items.setdefault(conv_id, []).extend(items)
                    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
                        meta = _conversation_from_detail(product, payload["data"], conv_id)
                        if meta and conv_id not in conv_meta:
                            conv_meta[conv_id] = meta

    # 2) Local Storage：豆包正文 + 可能的会话 JSON
    for key, text in read_local_storage(profile).items():
        if stop_event is not None and stop_event.is_set():
            break
        lowered = key.lower()
        if not text or len(text) < 8:
            continue
        if product == "qwen" and "qw_cache_sidebar" in lowered and "sessions" in lowered:
            # 千问桌面端的首页会话列表，键名不在通用 chat/session 识别范围内
            for conv in _qwen_sidebar_conversations(text):
                conv_meta.setdefault(conv["conv_id"], conv)
            continue
        if not any(k in lowered for k in ("chat", "conversation", "message", "session", "history")):
            continue
        for payload in find_json_objects(text)[:8]:
            if _looks_like_conversations(payload):
                for item in adapter.parse_list(payload, limit).items:
                    rec = adapter.conversation_record(item)
                    conv_meta.setdefault(rec["conv_id"], rec)
            if _looks_like_messages(payload):
                for item in adapter.parse_detail(payload, limit).messages:
                    conv_items.setdefault("cache-" + content_hash(key)[:12], []).append(item)

    # 3) 归一化成记录
    for conv_id, items in conv_items.items():
        if stop_event is not None and stop_event.is_set():
            break
        items = [x for x in items if isinstance(x, dict)]
        if not items:
            continue
        items.sort(key=lambda x: normalize_ts(get_path(x, "create_time") or get_path(x, "ts") or 0) or 0)
        seen: set[str] = set()
        msgs = []
        for seq, item in enumerate(items):
            rec = adapter.message_record(item, conv_id, seq)
            if rec["msg_id"] in seen:
                continue
            seen.add(rec["msg_id"])
            msgs.append(rec)
            result.attachments.extend(adapter.attachments_from(item, conv_id, rec["msg_id"]))
        if not msgs:
            continue
        result.messages.extend(msgs)
        meta = conv_meta.get(conv_id)
        if meta is None:
            first_user = next((m for m in msgs if m["role"] == "user"), msgs[0])
            text, _ = stringify_content(first_user["content"])
            meta = {
                "schema_version": "1.0",
                "source": f"{product}_pc",
                "conv_id": conv_id,
                "title": (text or "缓存会话")[:40],
                "created_at": msgs[0].get("ts"),
                "updated_at": msgs[-1].get("ts"),
                "message_count": len(msgs),
                "model": None,
                "is_deleted": False,
                "collect_method": "cache",
                "collect_at": int(__import__("time").time()),
                "partial": True,
            }
        else:
            meta = dict(meta)
            meta["message_count"] = max(int(meta.get("message_count") or 0), len(msgs))
            meta["partial"] = True
        result.conversations.append(meta)

    for conv in conv_meta.values():
        if conv["conv_id"] not in {c["conv_id"] for c in result.conversations}:
            conv = dict(conv)
            conv["partial"] = True
            conv["message_count"] = 0
            result.conversations.append(conv)

    _apply_conversation_limit(result, limit)

    if not result.conversations:
        result.warnings.append("本地缓存里没有找到可还原的会话（可能只缓存了列表，或缓存已加密/压缩）")
    elif not result.messages:
        if (load_product_config(product).get("web_session") or {}):
            result.warnings.append("只还原到会话列表，正文不在本地缓存；请改用 replay（网页会话）采集正文")
        else:
            result.warnings.append(
                "只还原到会话列表：该客户端不在本地缓存消息正文，在线通道也不可用；"
                "如需正文，先在客户端里打开该会话再退出，然后重新采集"
            )
    return result


def harvest(
    product: str,
    data_root: str | Path,
    config_dir: str | None = None,
    profile: str | Path | None = None,
    snapshot_dir: str | Path | None = None,
    limit: int | None = None,
    stop_event: threading.Event | None = None,
) -> HarvestReport:
    import time

    started = time.time()
    layout = DataLayout(data_root).ensure()
    cfg = load_product_config(product, config_dir)
    info = detect_product(product, cfg, config_dir)
    profile = Path(profile) if profile else info.profile
    if profile is None or not profile.is_dir():
        raise FileNotFoundError("找不到客户端 profile，无法读取本地缓存")

    process_names = (cfg.get("launch") or {}).get("process_names") or []
    if is_process_running(process_names):
        raise RuntimeError("客户端正在运行，请先退出再读 LevelDB（否则可能读到撕裂数据）")

    snap_dir = Path(snapshot_dir) if snapshot_dir else layout.cache / f"{product}-snapshot"
    snap = snapshot_profile(profile, snap_dir)
    extracted = extract_from_cache(
        product, snap.dest, layout, config_dir, limit=limit, stop_event=stop_event
    )

    writer = StageWriter(layout.staging, product)
    for conv in extracted.conversations:
        writer.write_conversation(conv)
    for msg in extracted.messages:
        writer.write_messages(msg["conv_id"], [msg])
    writer.write_attachments("cache", extracted.attachments)
    writer.compact()

    report = HarvestReport(product=product, method="cache")
    # 以去重后的条数为准：同一会话可能出现在多个列表变体里，按原始条数会虚高
    report.conversations = len({c["conv_id"] for c in extracted.conversations})
    report.messages = len({(m.get("conv_id"), m.get("msg_id")) for m in extracted.messages})
    report.attachments = len({(a.get("conv_id"), a.get("att_id")) for a in extracted.attachments})
    report.notes.extend(snap.warnings)
    report.notes.extend(extracted.warnings)
    if limit:
        report.notes.append(f"最多会话限制已生效: {limit}")
    if stop_event is not None and stop_event.is_set():
        report.finished = False
        report.notes.append("用户已停止采集，已保留已落盘的部分会话")
    else:
        report.finished = True
    report.notes.append(f"快照目录: {snap.dest}")
    report.duration = round(time.time() - started, 2)
    return report
