"""脑图大纲：从知识汇总生成层级 JSON。

两视图共用 {title, summary, refs, children}：
- topic         主题 → 要点
- conversation  会话 → 要点
约束：层级 ≤ 4、每层 ≤ 7 个节点、标题 ≤ 24 字。
"""

from __future__ import annotations

from typing import Any

from ..normalize.rich_text import truncate

MAX_DEPTH = 4
MAX_CHILDREN = 10
TITLE_LIMIT = 24


def _node(
    title: str,
    summary: str = "",
    refs: list[dict[str, Any]] | None = None,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    node: dict[str, Any] = {"title": truncate(title, TITLE_LIMIT), "refs": refs or []}
    if summary:
        node["summary"] = summary
    if title and len(title) > TITLE_LIMIT:
        node["full_title"] = title
    if children:
        node["children"] = children
    return node


def _refs(conv_ids: list[str] | None) -> list[dict[str, Any]]:
    return [{"conv_id": conv_id} for conv_id in conv_ids or [] if conv_id]


def limit_tree(node: dict[str, Any], depth: int = 1) -> dict[str, Any]:
    out = dict(node)
    children = list(node.get("children") or [])
    if depth >= MAX_DEPTH:
        out.pop("children", None)
        out["truncated"] = bool(children)
        return out
    children.sort(key=lambda c: len(c.get("children") or []), reverse=True)
    out["children"] = [limit_tree(child, depth + 1) for child in children[:MAX_CHILDREN]]
    if len(children) > MAX_CHILDREN:
        out["hidden_children"] = len(children) - MAX_CHILDREN
    return out


def build_topic_outline(knowledge: dict[str, Any]) -> dict[str, Any]:
    topics = knowledge.get("topics") or []
    topic_nodes = []
    for topic in topics[:MAX_CHILDREN]:
        point_nodes = [
            _node(point.get("text") or "要点", refs=_refs(point.get("conv_ids")))
            for point in (topic.get("points") or [])[:MAX_CHILDREN]
        ]
        topic_nodes.append(
            _node(
                topic.get("name") or "主题",
                summary=topic.get("summary") or f"{len(topic.get('conversation_ids') or [])} 个会话",
                children=point_nodes,
            )
        )
    counts = knowledge.get("counts") or {}
    return limit_tree(
        {
            "title": "我的知识库",
            "summary": f"{counts.get('topics', len(topics))} 个主题 · {counts.get('points', 0)} 条要点",
            "children": topic_nodes,
        }
    )


def build_conversation_outline(knowledge: dict[str, Any], limit_convs: int = MAX_CHILDREN) -> dict[str, Any]:
    conversations = list(knowledge.get("conversations") or [])
    conversations.sort(key=lambda c: len(c.get("points") or []), reverse=True)
    conv_nodes = []
    for conv in conversations[:limit_convs]:
        point_nodes = [
            _node(text, refs=_refs([conv["conv_id"]]))
            for text in (conv.get("points") or [])[:MAX_CHILDREN]
        ]
        conv_nodes.append(
            _node(
                conv.get("title") or conv["conv_id"],
                summary=conv.get("summary") or "",
                refs=_refs([conv["conv_id"]]),
                children=point_nodes,
            )
        )
    return limit_tree(
        {
            "title": "会话摘要",
            "summary": f"{len(conversations)} 个会话",
            "children": conv_nodes,
        }
    )


def build_all(knowledge: dict[str, Any]) -> dict[str, Any]:
    return {
        "topic": build_topic_outline(knowledge),
        "conversation": build_conversation_outline(knowledge),
    }


__all__ = [
    "build_all",
    "build_topic_outline",
    "build_conversation_outline",
    "limit_tree",
    "MAX_DEPTH",
    "TITLE_LIMIT",
]
