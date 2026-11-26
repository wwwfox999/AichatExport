"""跨来源去重与合并（方案书 5.4）。

优先级：cdp > replay > cache > ui。
同优先级时保留正文更完整的一条；附件按 (conv_id, msg_id, att_id) 取并集。
"""

from __future__ import annotations

from typing import Any, Iterable

COLLECT_PRIORITY = {"cdp": 4, "replay": 3, "cache": 2, "ui": 1}


def priority(record: dict[str, Any]) -> int:
    return COLLECT_PRIORITY.get(str(record.get("collect_method") or ""), 0)


def _better(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """返回更可信的一条；并列时字段互补合并。"""
    pa, pb = priority(a), priority(b)
    if pb > pa:
        base, other = dict(b), a
    elif pa > pb:
        base, other = dict(a), b
    else:
        base, other = (dict(a), b) if len(str(a.get("content") or "")) >= len(str(b.get("content") or "")) else (dict(b), a)

    for field in ("ts", "parent_id", "content_md", "ts_estimated"):
        if base.get(field) in (None, "", False) and other.get(field) not in (None, "", False):
            base[field] = other[field]
    if not base.get("content") and other.get("content"):
        base["content"] = other["content"]

    refs = list(base.get("refs") or [])
    seen = {r.get("url") for r in refs if isinstance(r, dict)}
    for ref in other.get("refs") or []:
        if isinstance(ref, dict) and ref.get("url") not in seen:
            refs.append(ref)
            seen.add(ref.get("url"))
    base["refs"] = refs

    atts = {a.get("att_id"): a for a in (base.get("attachments") or []) if isinstance(a, dict)}
    for att in other.get("attachments") or []:
        if isinstance(att, dict):
            atts.setdefault(att.get("att_id"), att)
    base["attachments"] = list(atts.values())
    return base


def merge_messages(records: Iterable[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], int]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    duplicates = 0
    for rec in records:
        key = (str(rec.get("conv_id")), str(rec.get("msg_id")))
        if not key[1]:
            continue
        if key in merged:
            duplicates += 1
            merged[key] = _better(merged[key], rec)
        else:
            merged[key] = dict(rec)
    return merged, duplicates


def merge_conversations(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for rec in records:
        conv_id = str(rec.get("conv_id") or "")
        if not conv_id:
            continue
        current = merged.get(conv_id)
        if current is None:
            merged[conv_id] = dict(rec)
            continue
        if priority(rec) > priority(current):
            base, other = dict(rec), current
        else:
            base, other = dict(current), rec

        base["message_count"] = max(int(current.get("message_count") or 0), int(rec.get("message_count") or 0))
        for field in ("created_at", "updated_at"):
            values = [v for v in (current.get(field), rec.get(field)) if v]
            if values:
                base[field] = max(values) if field == "updated_at" else min(values)
        if base.get("title") in (None, "", "未命名会话") and other.get("title"):
            base["title"] = other["title"]
        base["partial"] = bool(current.get("partial") or rec.get("partial"))
        sources: list[str] = []
        for item in (current, rec):
            sources.extend(item.get("sources") or [])
            if item.get("collect_method"):
                sources.append(str(item["collect_method"]))
        base["sources"] = list(dict.fromkeys(sources))
        merged[conv_id] = base
    return merged


def dedupe_attachments(records: Iterable[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for rec in records:
        key = (str(rec.get("conv_id")), str(rec.get("msg_id")), str(rec.get("att_id")))
        if key not in out:
            out[key] = dict(rec)
    return out
