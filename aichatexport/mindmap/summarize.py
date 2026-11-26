"""脑图汇总：用 LLM 把知识汇总里的主题/要点整理成有层次的脑图大纲。

规则大纲只是把要点平铺到主题下；这里让模型先归类、合并近义项，
再按「是什么 → 怎么做 → 注意什么」分层，产出更接近人整理的知识结构。
调用失败或返回不可用时返回 None，由调用方回落到规则大纲。
"""

from __future__ import annotations

from typing import Any

from ..knowledge.outline import TITLE_LIMIT
from ..llm import LLMClient
from ..normalize.rich_text import truncate

MAX_DEPTH = 4
MAX_CHILDREN = 10
MAX_TOPICS = 10
MAX_POINTS = 12

OUTLINE_PROMPT = """你是知识整理助手，负责把零散的会话要点整理成一张可复习的脑图。
输入是若干主题，以及每个主题下的要点（带编号）。
输出一份 JSON 大纲，结构为：
{"title": "根节点", "summary": "一句话总览", "children": [
  {"title": "分支", "summary": "简短说明", "points": [编号], "children": [...]}
]}
要求：
1. 内容要充实：每个主题至少展开 2~4 个分支，再往下细化到 3~4 层，把要点里的方法、条件、数据、注意事项都保留下来。
2. 先按业务对象/任务归类，再为每类提炼一个知识点标题；不要照抄原句，但也不要把信息压缩成一句概括。
3. 合并近义、重复、互相包含的要点；同一分支下按「是什么 → 怎么做 → 注意什么」组织。
4. 最多 4 层；每层不超过 10 个节点；标题不超过 24 字，summary 不超过 80 字。
5. 节点若来自输入要点，用 "points" 列出对应编号（可多个）；不要编造输入之外的内容。
6. 只输出 JSON，不要解释。"""


def _compile(knowledge: dict[str, Any]) -> tuple[str, dict[int, list[str]]]:
    """把主题与要点压成带编号的纯文本，并记录编号→会话的映射。"""
    lines: list[str] = []
    mapping: dict[int, list[str]] = {}
    index = 0
    for topic in (knowledge.get("topics") or [])[:MAX_TOPICS]:
        name = str(topic.get("name") or "").strip()
        if not name:
            continue
        lines.append(f"\n## 主题：{name}")
        summary = str(topic.get("summary") or "").strip()
        if summary:
            lines.append(f"摘要：{truncate(summary, 100)}")
        for point in (topic.get("points") or [])[:MAX_POINTS]:
            text = str(point.get("text") or "").strip()
            if not text:
                continue
            index += 1
            mapping[index] = [str(conv) for conv in (point.get("conv_ids") or []) if conv]
            lines.append(f"[{index}] {truncate(text, 70)}")
    return "\n".join(lines).strip(), mapping


def _clean_node(node: Any, mapping: dict[int, list[str]], depth: int = 0) -> dict[str, Any] | None:
    if not isinstance(node, dict):
        return None
    title = truncate(str(node.get("title") or "").strip(), TITLE_LIMIT)
    if not title:
        return None
    item: dict[str, Any] = {"title": title, "refs": []}
    summary = str(node.get("summary") or "").strip()
    if summary:
        item["summary"] = truncate(summary, 90)

    conv_ids: list[str] = []
    for raw in node.get("points") or []:
        try:
            index = int(raw)
        except (TypeError, ValueError):
            continue
        for conv in mapping.get(index, []):
            if conv not in conv_ids:
                conv_ids.append(conv)
    item["refs"] = [{"conv_id": conv} for conv in conv_ids]

    if depth + 1 < MAX_DEPTH:
        children = []
        for child in node.get("children") or []:
            cleaned = _clean_node(child, mapping, depth + 1)
            if cleaned is not None:
                children.append(cleaned)
            if len(children) >= MAX_CHILDREN:
                break
        if children:
            item["children"] = children
    return item


def summarize_outline(knowledge: dict[str, Any], client: LLMClient) -> dict[str, Any] | None:
    """调用 LLM 生成主题脑图大纲；不可用时返回 None。"""
    text, mapping = _compile(knowledge)
    if not text:
        return None
    payload, _ = client.chat_json(OUTLINE_PROMPT, text)
    if isinstance(payload, list):
        payload = {"title": "我的知识库", "children": payload}
    if not isinstance(payload, dict):
        return None

    root = _clean_node(payload, mapping)
    if not root or not root.get("children"):
        return None
    if not root.get("summary"):
        counts = knowledge.get("counts") or {}
        root["summary"] = f"{counts.get('topics', 0)} 个主题 · {counts.get('points', 0)} 条要点"
    return root


__all__ = ["summarize_outline", "OUTLINE_PROMPT", "MAX_DEPTH", "MAX_CHILDREN"]
