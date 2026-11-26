"""归一化层：staging JSONL → 标准对话库（方案书第 4、5 节）。

幂等性由"每次从 staging 全量重建 out"保证：跑两次输出字节一致。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

from ..config import DataLayout
from ..harvest.adapters.base import normalize_role
from ..harvest.sink import dumps, write_json_atomic
from . import rich_text
from .dedup import dedupe_attachments, merge_conversations, merge_messages
from .schema import Attachment, Conversation, Message, NormalizeReport

ROLE_SET = {"user", "assistant", "system", "tool"}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict):
                rows.append(rec)
    return rows


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    count = 0
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(dumps(row) + "\n")
            count += 1
    os.replace(tmp, path)
    return count


def _drop_empty_outputs(out: Path) -> None:
    """零记录时不留下产物：删掉 0 字节的 JSONL 与描述空数据集的 manifest。"""
    for name in ("conversations.jsonl", "messages.jsonl", "attachments.jsonl"):
        path = out / name
        try:
            if path.is_file() and path.stat().st_size == 0:
                path.unlink()
        except OSError:
            continue
    manifest = out / "manifest.json"
    try:
        counts = json.loads(manifest.read_text(encoding="utf-8")).get("counts") or {}
    except (OSError, ValueError):
        return
    if not any(counts.get(k) for k in ("conversations", "messages", "attachments")):
        try:
            manifest.unlink()
        except OSError:
            pass


def _clean_message(rec: dict[str, Any]) -> dict[str, Any]:
    rec = dict(rec)
    role = str(rec.get("role") or "user").lower()
    rec["role"] = role if role in ROLE_SET else normalize_role(role)

    original = str(rec.get("content") or "")
    # 先摘内部协议片段，再做 HTML → Markdown，否则 <search> 会被当成 HTML 标签
    stripped = rich_text.strip_internal_markers(original)
    cleaned = rich_text.strip_internal_markers(
        rich_text.to_markdown(stripped, str(rec.get("content_type") or "text"))
    )
    rec["content"] = cleaned
    if rec.get("content_md"):
        rec["content_md"] = rich_text.strip_internal_markers(
            rich_text.to_markdown(str(rec["content_md"]), "markdown")
        )
    elif rec.get("content_type") in {"markdown", "code"}:
        rec["content_md"] = cleaned

    if not rec.get("refs"):
        rec["refs"] = [{"type": "url", "url": u} for u in rich_text.extract_urls(cleaned)]
    return rec


def _order_and_seq(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not messages:
        return []
    has_ts = any(m.get("ts") for m in messages)
    if has_ts:
        # 缺时间戳的消息不能直接拍到最后：先按 seq 走一遍，继承前一条的时间作为排序键
        last_ts: int | None = None
        for index, msg in enumerate(sorted(messages, key=lambda m: int(m.get("seq") or 0))):
            if msg.get("ts") is not None:
                last_ts = msg["ts"]
            msg["_order_ts"] = msg["ts"] if msg.get("ts") is not None else (last_ts or 0)
            msg["_order_seq"] = int(msg.get("seq") or 0)
        messages.sort(key=lambda m: (m["_order_ts"], m["_order_seq"]))
        for msg in messages:
            msg.pop("_order_ts", None)
            msg.pop("_order_seq", None)
        _interpolate_ts(messages)
    else:
        messages.sort(key=lambda m: int(m.get("seq") or 0))
    for index, msg in enumerate(messages):
        msg["seq"] = index
    return messages


def _interpolate_ts(messages: list[dict[str, Any]]) -> None:
    """无时间戳的消息用相邻消息线性插值（方案书 4.4）。"""
    known = [i for i, m in enumerate(messages) if m.get("ts")]
    if not known:
        return
    for i, msg in enumerate(messages):
        if msg.get("ts"):
            continue
        prev = next((j for j in reversed(known) if j < i), None)
        nxt = next((j for j in known if j > i), None)
        if prev is not None and nxt is not None:
            span = nxt - prev
            step = (messages[nxt]["ts"] - messages[prev]["ts"]) / span
            value = messages[prev]["ts"] + step * (i - prev)
        elif prev is not None:
            value = messages[prev]["ts"] + (i - prev)
        elif nxt is not None:
            value = messages[nxt]["ts"] - (nxt - i)
        else:
            value = 0
        msg["ts"] = int(value)
        msg["ts_estimated"] = True


def normalize(
    data_root: str | Path,
    config_dir: str | None = None,
    products: Iterable[str] | None = None,
) -> NormalizeReport:
    """products 为空时合并 staging 下全部客户端；否则只处理指定的客户端。"""
    layout = DataLayout(data_root).ensure()
    report = NormalizeReport(output=str(layout.out))

    all_convs: list[dict[str, Any]] = []
    all_msgs: list[dict[str, Any]] = []
    all_atts: list[dict[str, Any]] = []

    product_dirs = sorted(p for p in layout.staging.glob("*") if p.is_dir())
    wanted = {str(p) for p in products} if products else None
    if wanted is not None:
        product_dirs = [p for p in product_dirs if p.name in wanted]
        for name in sorted(wanted - {p.name for p in product_dirs}):
            report.warnings.append(f"staging 中没有 {name} 的数据")

    for product_dir in product_dirs:
        product = product_dir.name
        convs = load_jsonl(product_dir / "conversations.jsonl")
        msgs = load_jsonl(product_dir / "messages.jsonl")
        atts = load_jsonl(product_dir / "attachments.jsonl")
        report.products[product] = {
            "conversations": len(convs),
            "messages": len(msgs),
            "attachments": len(atts),
        }
        all_convs.extend(convs)
        all_msgs.extend(msgs)
        all_atts.extend(atts)

    conversations = merge_conversations(all_convs)
    merged_msgs, duplicates = merge_messages(all_msgs)
    if duplicates:
        report.warnings.append(f"跨来源重复消息 {duplicates} 条，已按 cdp>replay>cache>ui 合并")

    by_conv: dict[str, list[dict[str, Any]]] = {}
    for (conv_id, _msg_id), rec in merged_msgs.items():
        by_conv.setdefault(conv_id, []).append(rec)

    out_messages: list[dict[str, Any]] = []
    out_conversations: list[dict[str, Any]] = []

    for conv_id, recs in by_conv.items():
        cleaned = [_clean_message(r) for r in recs]
        cleaned = _order_and_seq(cleaned)
        valid: list[dict[str, Any]] = []
        for rec in cleaned:
            try:
                model = Message(**rec)
            except Exception as exc:  # 单条脏数据不影响整库
                report.dropped += 1
                report.warnings.append(f"{conv_id}/{rec.get('msg_id')}: {exc}")
                continue
            valid.append(model.model_dump())
        out_messages.extend(valid)
        by_conv[conv_id] = valid

    # 补齐会话元数据
    for conv_id, rec in conversations.items():
        rec = dict(rec)
        msgs = by_conv.get(conv_id, [])
        if not rec.get("title") or rec["title"] == "未命名会话":
            first_user = next((m for m in msgs if m["role"] == "user"), None)
            if first_user:
                rec["title"] = rich_text.truncate(first_user["content"], 30) or "未命名会话"
        if not rec.get("created_at") and msgs:
            rec["created_at"] = msgs[0].get("ts")
        if not rec.get("updated_at") and msgs:
            rec["updated_at"] = msgs[-1].get("ts")
        rec["message_count"] = max(int(rec.get("message_count") or 0), len(msgs))
        # 缓存只拿到列表元数据（没有正文）时，明确标记为不完整
        if not msgs and str(rec.get("collect_method") or "") == "cache":
            rec["partial"] = True
        if not rec.get("sources"):
            rec["sources"] = [str(rec.get("collect_method") or "")]
        try:
            out_conversations.append(Conversation(**rec).model_dump())
        except Exception as exc:
            report.dropped += 1
            report.warnings.append(f"conversation {conv_id}: {exc}")

    # 有消息但没有会话元数据（缓存/UI 常见）
    known = {c["conv_id"] for c in out_conversations}
    for conv_id, msgs in by_conv.items():
        if conv_id in known or not msgs:
            continue
        src = msgs[0].get("source") or ""
        first_user = next((m for m in msgs if m["role"] == "user"), msgs[0])
        out_conversations.append(
            Conversation(
                source=src,
                conv_id=conv_id,
                title=rich_text.truncate(first_user["content"], 30) or "未命名会话",
                created_at=msgs[0].get("ts"),
                updated_at=msgs[-1].get("ts"),
                message_count=len(msgs),
                partial=True,
                collect_method=msgs[0].get("collect_method") or "",
                sources=[msgs[0].get("collect_method") or ""],
            ).model_dump()
        )

    attachments = dedupe_attachments(all_atts)
    out_atts: list[dict[str, Any]] = []
    for rec in attachments.values():
        try:
            out_atts.append(Attachment(**rec).model_dump())
        except Exception:
            continue

    # 排序保证输出稳定
    out_conversations.sort(key=lambda c: (c.get("source") or "", c["conv_id"]))
    out_messages.sort(key=lambda m: (m["conv_id"], m["seq"], m["msg_id"]))
    out_atts.sort(key=lambda a: (a["conv_id"], a.get("msg_id") or "", a["att_id"]))

    # 零记录时不产出空文件，并清掉旧版本遗留的空产物
    if not out_conversations and not out_messages and not out_atts:
        report.warnings.append("没有可归一化的数据，跳过产物写入")
        _drop_empty_outputs(layout.out)
        return report

    report.conversations = _write_jsonl(layout.out / "conversations.jsonl", out_conversations)
    report.messages = _write_jsonl(layout.out / "messages.jsonl", out_messages)
    report.attachments = _write_jsonl(layout.out / "attachments.jsonl", out_atts)

    coverage = _coverage(out_conversations, out_messages)
    write_json_atomic(
        layout.out / "manifest.json",
        {
            "schema_version": "1.0",
            "generated_at": int(time.time()),
            "counts": {
                "conversations": report.conversations,
                "messages": report.messages,
                "attachments": report.attachments,
            },
            "products": report.products,
            "coverage": coverage,
            "warnings": report.warnings[:50],
        },
    )
    return report


def _coverage(conversations: list[dict[str, Any]], messages: list[dict[str, Any]]) -> dict[str, float]:
    """会话级覆盖率：有消息的会话 / 已知会话。"""
    total = len(conversations)
    if not total:
        return {}
    with_msgs = {m["conv_id"] for m in messages}
    return {"conversations_with_messages": round(len(with_msgs) / total, 4)}
