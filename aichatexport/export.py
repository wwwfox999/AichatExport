"""把标准对话库导出成 Markdown。

产物结构：
    out/markdown/
    ├── index.md                 # 会话清单
    └── <标题>-<conv_id>.md      # 每个会话一份

只读 out/*.jsonl，不碰原始数据，可重复运行。
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from .config import DataLayout
from .normalize import load_jsonl
from .normalize.rich_text import truncate

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_ROLE_LABEL = {"user": "用户", "assistant": "助手", "system": "系统", "tool": "工具"}
_DEFAULT_OUT = "markdown"


def safe_filename(name: str, limit: int = 60) -> str:
    text = _ILLEGAL.sub("_", str(name or "")).strip(" .")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"_{2,}", "_", text)
    return (text or "未命名")[:limit]


def _fmt_ts(ts: Any) -> str:
    try:
        value = int(ts)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(value))


def _message_block(msg: dict[str, Any]) -> str:
    role = _ROLE_LABEL.get(str(msg.get("role") or "assistant"), "助手")
    body = (msg.get("content") or msg.get("content_md") or "").strip()
    if not body:
        return ""
    lines = [f"## {role}", "", body]
    attachments = [a for a in (msg.get("attachments") or []) if isinstance(a, dict) and a.get("url")]
    if attachments:
        lines += ["", "附件："]
        for att in attachments:
            name = att.get("name") or att.get("att_id") or "附件"
            lines.append(f"- [{name}]({att['url']})")
    return "\n".join(lines)


def _render_conversation(conv: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    title = conv.get("title") or "未命名会话"
    lines = [f"# {title}", ""]
    meta = [f"会话 ID：`{conv.get('conv_id', '')}`"]
    if conv.get("source"):
        meta.append(f"来源：{conv['source']}")
    if conv.get("collect_method"):
        meta.append(f"采集方式：{conv['collect_method']}")
    if conv.get("updated_at"):
        meta.append(f"更新时间：{_fmt_ts(conv['updated_at'])}")
    if conv.get("created_at"):
        meta.append(f"创建时间：{_fmt_ts(conv['created_at'])}")
    if conv.get("model"):
        meta.append(f"模型：{conv['model']}")
    meta.append(f"消息数：{len(messages)}")
    lines.append("- " + "  \n- ".join(meta))
    lines += ["", "---", ""]

    for msg in messages:
        block = _message_block(msg)
        if block:
            lines.append(block)
            lines.append("")

    # 引用只收一次，挂在文档末尾
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for msg in messages:
        for ref in msg.get("refs") or []:
            if not isinstance(ref, dict):
                continue
            url = ref.get("url")
            if not url or url in seen:
                continue
            if ref.get("type") not in {"citation", "url"}:
                continue
            seen.add(url)
            citations.append(ref)
    if citations:
        lines += ["---", "", "## 参考引用", ""]
        for index, ref in enumerate(citations, 1):
            label = ref.get("title") or ref["url"]
            lines.append(f"{index}. [{label}]({ref['url']})")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def export_markdown(
    data_root: str | Path,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    layout = DataLayout(data_root)
    conversations = load_jsonl(layout.out / "conversations.jsonl")
    messages = load_jsonl(layout.out / "messages.jsonl")
    if not conversations:
        raise FileNotFoundError("没有可导出的会话：先运行采集和归一化")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for msg in messages:
        grouped.setdefault(msg["conv_id"], []).append(msg)
    for rows in grouped.values():
        rows.sort(key=lambda m: int(m.get("seq") or 0))

    target = Path(out_dir) if out_dir else layout.out / _DEFAULT_OUT
    target.mkdir(parents=True, exist_ok=True)
    # 清掉上一轮的产物，避免会话被删除后留下孤儿文件
    for stale in target.glob("*.md"):
        try:
            stale.unlink()
        except OSError:
            pass

    used_names: set[str] = set()
    index_rows: list[dict[str, Any]] = []
    files: list[str] = []
    messages_written = 0

    for conv in sorted(conversations, key=lambda c: (int(c.get("updated_at") or 0)), reverse=True):
        conv_id = conv.get("conv_id") or ""
        rows = grouped.get(conv_id, [])
        title = conv.get("title") or "未命名会话"
        base = safe_filename(f"{truncate(title, 40)}-{conv_id}")
        filename = f"{base}.md"
        counter = 2
        while filename.lower() in used_names:
            filename = f"{base}-{counter}.md"
            counter += 1
        used_names.add(filename.lower())

        content = _render_conversation(conv, rows)
        path = target / filename
        path.write_text(content, encoding="utf-8")
        files.append(str(path))
        messages_written += len(rows)
        index_rows.append(
            {
                "title": title,
                "conv_id": conv_id,
                "messages": len(rows),
                "updated": _fmt_ts(conv.get("updated_at") or conv.get("created_at")),
                "file": filename,
            }
        )

    index_lines = [
        "# 对话导出",
        "",
        f"- 导出时间：{time.strftime('%Y-%m-%d %H:%M')}",
        f"- 会话数：{len(index_rows)}",
        f"- 消息数：{messages_written}",
        "",
        "| # | 标题 | 消息 | 更新时间 | 文件 |",
        "|---|---|---|---|---|",
    ]
    for i, row in enumerate(index_rows, 1):
        title = str(row["title"]).replace("|", "\\|")
        index_lines.append(
            f"| {i} | {title} | {row['messages']} | {row['updated']} | [打开](<{row['file']}>) |"
        )
    index_lines.append("")
    index_path = target / "index.md"
    index_path.write_text("\n".join(index_lines), encoding="utf-8")

    return {
        "out_dir": str(target),
        "conversations": len(index_rows),
        "messages": messages_written,
        "files": files,
        "index": str(index_path),
    }
