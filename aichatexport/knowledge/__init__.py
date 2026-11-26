"""知识汇总：逐会话摘要 → 跨会话主题合并 → Markdown 产物。

设计要点（对应方案书 v3.0）：
- 以助手回答为知识主体，用户消息只作上下文；
- 两级汇总：先每个会话一份结构化要点，再按主题合并去重；
- 未配置 LLM 时退化为抽取式摘要，流程仍可离线跑通；
- 输出 out/knowledge/knowledge.json + index.md + 主题/会话 Markdown。
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from ..config import ConfigError, DataLayout, load_product_config
from ..llm import LLMClient, LLMConfig
from ..normalize import load_jsonl
from ..normalize.rich_text import truncate

SCHEMA_VERSION = 1
MAX_TRANSCRIPT = 16000
MAX_SEGMENTS = 5
MAX_POINTS = 14
MAX_STEPS = 10
MAX_PITFALLS = 6
MAX_TOPICS = 7
TOPIC_TITLE_LIMIT = 20
MIN_ANSWER_CHARS = 40  # 助手实质回答的字数下限（净字符），低于此视为无意义会话
MIN_SHORT_ANSWER_CHARS = 20  # 短回答但结构清晰的会话，达到该字数也可汇总
POINT_WIDTH = 80  # 抽取式要点的最大长度，尽量保留完整语义

SYSTEM_PROMPT = """你是知识整理助手。用户会给你一段与 AI 助手的历史对话（用户提问 + 助手回答）。
请只从**助手回答**中提炼可复用的知识，用户提问只用于理解背景。

硬性要求：
1. 实体与结论必须来自助手回答，不要臆造，不要写“用户问了……”
2. points 尽量详尽：提取结论、方法、条件、数据、原因和注意事项，8~14 条；每条 ≤70 字且可独立理解，保留关键细节（数值、条件、工具名），不要整段摘抄
3. steps 是操作步骤（没有就留空数组，有就写全，最多 10 步）；pitfalls 是注意事项/坑（最多 6 条）
4. topics 2~5 个，每个 ≤16 字，用名词性短语（如“药品调价”“入库统计”）
5. summary ≤200 字，说清这段对话解决了什么问题、给出了哪些结论和关键限制
6. 忽略寒暄、客套、情绪表达和没有信息量的内容；若整段对话没有可复用的知识，points 返回空数组

只输出 JSON：
{"summary": "...", "points": ["..."], "steps": ["..."], "pitfalls": ["..."], "topics": ["..."]}"""

TOPIC_NORMALIZE_PROMPT = """你是知识库编辑。用户会给出若干主题名（对话中提炼出来的）。
请把近义或同一领域的主题合并，输出映射关系；不要强行把无关主题归到一起。

要求：
1. 最多 16 个归并后的主题，每个 ≤16 字，用名词性短语
2. 同一业务对象或同一操作流程的主题必须合并（如「调价管理」「药品调价」「调价流程」→「药品调价」），不要因为措辞不同就拆开
3. 同一会话里对同一件事的不同侧面也必须合并（如「药品调价」「调价审核」「出库批次」→「药品调价」），避免同一批要点挂在多个主题下
4. 每个原始主题必须出现在结果里，键是原始主题名，值归并后的名字
5. 只有确实无关的主题才保留独立名称

只输出 JSON：{"mapping": {"原始主题": "归并主题", ...}}"""

MERGE_PROMPT = """你是知识库编辑。用户会给出一个主题下的多条要点，来自不同会话，编号从 0 开始。
请合并去重，保留信息量最大的表述，输出该主题的综述。

要求：
1. 合并近义要点，不要简单拼接；保留每条的来源编号
2. points 尽量保留信息：每条 ≤70 字，最多 12 条，按重要性排序，不要为了精简而丢细节
3. summary ≤160 字，概括这个主题的核心结论、适用范围和关键限制
4. 只能使用给定内容，不要引入新信息

只输出 JSON：
{"summary": "...", "points": [{"text": "...", "sources": [0, 1]}]}"""


# ------------------------------------------------------------------ helpers
def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _str_list(value: Any, limit: int, width: int) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = _text(item)
        if len(text) < 2:
            continue
        text = truncate(text, width)
        if text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _transcript(messages: Iterable[dict[str, Any]]) -> str:
    lines: list[str] = []
    for msg in messages:
        role = msg.get("role")
        if role not in {"user", "assistant"}:
            continue
        content = _text(msg.get("content"))
        if not content:
            continue
        label = "用户" if role == "user" else "助手"
        lines.append(f"[{label}] {content}")
    return "\n\n".join(lines)


def _split_windows(text: str) -> list[str]:
    if len(text) <= MAX_TRANSCRIPT:
        return [text]
    windows: list[str] = []
    current = ""
    for block in text.split("\n\n"):
        if len(current) + len(block) + 2 > MAX_TRANSCRIPT and current:
            windows.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
        if len(windows) >= MAX_SEGMENTS:
            break
    if current and len(windows) < MAX_SEGMENTS:
        windows.append(current)
    return windows or [text[:MAX_TRANSCRIPT]]


def _call(client: LLMClient, system: str, user: str) -> Any:
    parsed, _ = client.chat_json(system, user)
    return parsed if isinstance(parsed, dict) else None


def _normalize_summary(payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = payload or {}
    return {
        "summary": truncate(_text(payload.get("summary")), 200),
        "points": _str_list(payload.get("points"), MAX_POINTS, 70),
        "steps": _str_list(payload.get("steps"), MAX_STEPS, 80),
        "pitfalls": _str_list(payload.get("pitfalls"), MAX_PITFALLS, 60),
        "topics": _str_list(payload.get("topics"), 5, TOPIC_TITLE_LIMIT),
    }


_ITEM_PREFIX = re.compile(r"^(?:[-*•·–—]|\d{1,2}\s*[.、)）]|[（(]\d{1,2}[）)]|[①②③④⑤⑥⑦⑧⑨⑩])\s*")
_STEP_PREFIX = re.compile(r"^(?:第[一二三四五六七八九十\d]+步|步骤\s*\d*|\d{1,2}\s*[.、)）])")
_STEP_HINT = re.compile(r"(首先|其次|然后|接着|最后|下一步|操作|执行|点击|打开|输入|选择|安装|配置|运行|设置|进入|使用)")
_PITFALL_HINT = re.compile(r"(注意|小心|避免|不要|切忌|否则|容易|风险|坑|务必|建议|记得|防止|兼容)")
_MD_DECOR = re.compile(r"[*_`>#]+")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_GREETING = re.compile(
    r"^(你好|您好|嗨|哈喽|hello|hi|谢谢|感谢|好的|收到|没问题|当然可以|希望以上|以上内容|如果还有|如需|欢迎|请问)",
    re.IGNORECASE,
)


def _clean(text: str) -> str:
    """去掉 Markdown 装饰和列表前缀，留下可读的正文。"""
    text = _MD_LINK.sub(r"\1", str(text or ""))
    text = _MD_DECOR.sub("", text.strip())
    text = _ITEM_PREFIX.sub("", text)
    return text.strip(" \t\r\n:：-—·")


def _is_informative(text: str) -> bool:
    """过滤寒暄、标题、过短片段等没有信息量的行。"""
    text = text.strip()
    if len(text) < 6 or _GREETING.match(text):
        return False
    return len(re.sub(r"[\s\W_]+", "", text)) >= 5


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[。！？!?；;])", text) if part.strip()]


def _push(bucket: list[str], text: str, width: int, limit: int) -> None:
    """去重后追加一条要点/步骤/注意事项。"""
    if len(bucket) >= limit:
        return
    text = truncate(_clean(text), width)
    key = re.sub(r"[\s\W_]+", "", text)
    if not key:
        return
    for existing in bucket:
        other = re.sub(r"[\s\W_]+", "", existing)
        if key in other or other in key:
            return
    bucket.append(text)


def _informative_units(messages: Iterable[dict[str, Any]]) -> list[str]:
    """把助手回答拆成有信息量的行/句，用于判断会话是否有实质内容。"""
    units: list[str] = []
    for content in (_text(m.get("content")) for m in messages if m.get("role") == "assistant"):
        for raw in content.splitlines():
            line = raw.strip()
            if not line or line.startswith("```") or line.endswith(("：", ":")):
                continue
            for sentence in _sentences(_clean(line)):
                if _is_informative(sentence):
                    units.append(sentence)
    return units


def _meaningful(messages: Iterable[dict[str, Any]]) -> bool:
    """会话是否有可汇总的实质内容：回答够长，或虽短但有多个有效信息点。"""
    answers = [_text(m.get("content")) for m in messages if m.get("role") == "assistant"]
    answers = [text for text in answers if text]
    if not answers:
        return False
    core = len(re.sub(r"[\s\W_]+", "", "".join(answers)))
    if core >= MIN_ANSWER_CHARS:
        return True
    return core >= MIN_SHORT_ANSWER_CHARS and len(_informative_units(messages)) >= 2


def _rule_summary(title: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """抽取式总结：优先采纳助手列出的条目，再补关键句，尽量把知识点系统化。"""
    answers = [text for text in (_text(m.get("content")) for m in messages if m.get("role") == "assistant") if text]
    points: list[str] = []
    steps: list[str] = []
    pitfalls: list[str] = []
    paragraphs: list[str] = []

    for content in answers:
        for raw in content.splitlines():
            line = raw.strip()
            if not line or line.startswith("```"):
                continue
            if line.endswith(("：", ":")):  # 标题/引出语，不是知识点
                continue
            cleaned = _clean(line)
            if not _is_informative(cleaned):
                continue
            is_item = bool(_ITEM_PREFIX.match(line)) or bool(_STEP_PREFIX.match(line))
            if not is_item:
                paragraphs.append(cleaned)
                continue
            _push(points, cleaned, POINT_WIDTH, MAX_POINTS)
            if _STEP_PREFIX.match(line) or _STEP_HINT.search(cleaned):
                _push(steps, cleaned, POINT_WIDTH, MAX_STEPS)
            if _PITFALL_HINT.search(cleaned):
                _push(pitfalls, cleaned, POINT_WIDTH, MAX_PITFALLS)

    # 列表不够时，用正文关键句补充要点与注意事项
    for paragraph in paragraphs:
        for sentence in _sentences(paragraph):
            if not _is_informative(sentence):
                continue
            _push(points, sentence, POINT_WIDTH, MAX_POINTS)
            if _PITFALL_HINT.search(sentence):
                _push(pitfalls, sentence, POINT_WIDTH, MAX_PITFALLS)
            if not steps and _STEP_HINT.search(sentence):
                _push(steps, sentence, POINT_WIDTH, MAX_STEPS)

    summary = ""
    if answers:
        richest = max(answers, key=lambda text: len(re.sub(r"\s+", "", text)))
        chosen: list[str] = []
        for raw in richest.splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("```") or raw.endswith(("：", ":")):
                continue
            for sentence in _sentences(_clean(raw)):
                if _is_informative(sentence):
                    chosen.append(sentence)
                if len(chosen) >= 2:
                    break
            if len(chosen) >= 2:
                break
        summary = truncate("".join(chosen), 200)
    if not summary and points:
        summary = truncate(points[0], 200)

    return {
        "summary": summary,
        "points": points,
        "steps": steps,
        "pitfalls": pitfalls,
        "topics": [truncate(title, TOPIC_TITLE_LIMIT)] if title else [],
    }


def _summarize_conversation(
    conv: dict[str, Any],
    messages: list[dict[str, Any]],
    client: LLMClient | None,
) -> dict[str, Any]:
    title = _text(conv.get("title")) or _text(conv.get("conv_id"))
    transcript = _transcript(messages)
    if not transcript:
        return {
            "conv_id": conv["conv_id"],
            "title": title,
            "source": _text(conv.get("source")),
            **_rule_summary("", []),
            "degraded": True,
            "note": "没有可用正文",
        }

    if client is None:
        data = _rule_summary(title, messages)
        return {"conv_id": conv["conv_id"], "title": title, "source": _text(conv.get("source")), **data, "degraded": True}

    windows = _split_windows(transcript)
    partials: list[dict[str, Any]] = []
    for index, window in enumerate(windows):
        payload = _call(
            client,
            SYSTEM_PROMPT,
            f"会话标题：{title}\n（第 {index + 1}/{len(windows)} 段）\n\n{window}",
        )
        if payload is None:
            continue
        partials.append(_normalize_summary(payload))

    if not partials:
        data = _rule_summary(title, messages)
        return {"conv_id": conv["conv_id"], "title": title, "source": _text(conv.get("source")), **data, "degraded": True}

    if len(partials) == 1:
        data = partials[0]
    else:
        merged = _call(
            client,
            MERGE_PROMPT,
            f"主题：{title}\n请把以下分段结果合并成一份会话摘要：\n"
            + json.dumps(
                [
                    {"summary": p["summary"], "points": p["points"], "steps": p["steps"], "pitfalls": p["pitfalls"]}
                    for p in partials
                ],
                ensure_ascii=False,
            ),
        )
        if merged is None:
            data = {
                "summary": partials[0]["summary"],
                "points": [p for part in partials for p in part["points"]][:MAX_POINTS],
                "steps": [s for part in partials for s in part["steps"]][:MAX_STEPS],
                "pitfalls": [x for part in partials for x in part["pitfalls"]][:MAX_PITFALLS],
                "topics": [t for part in partials for t in part["topics"]][:5],
            }
        else:
            data = _normalize_summary(merged)

    data["topics"] = data["topics"] or [truncate(title, TOPIC_TITLE_LIMIT)]
    return {
        "conv_id": conv["conv_id"],
        "title": title,
        "source": _text(conv.get("source")),
        "degraded": False,
        **data,
    }


def _topic_key(name: str) -> str:
    return re.sub(r"[\s\-_·,，。.、:：]+", "", name).lower()


def _safe_name(name: str) -> str:
    slug = re.sub(r"[\\/:*?\"<>|\s]+", "-", name).strip("-") or "topic"
    return slug[:40]


_GENERIC_BIGRAMS = {
    "怎么", "如何", "什么", "为什", "么办", "怎样", "可以", "能否", "是否", "请问", "一下",
    "方法", "步骤", "流程", "问题", "操作", "教程", "指南", "介绍", "详解", "使用", "设置",
}


def _bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s\W_]+", "", text).lower()
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    grams = {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}
    return grams - _GENERIC_BIGRAMS


def _similar_topic(a: str, b: str) -> bool:
    ka, kb = _topic_key(a), _topic_key(b)
    if not ka or not kb:
        return False
    if ka == kb or ka in kb or kb in ka:
        return True
    ba, bb = _bigrams(ka), _bigrams(kb)
    if not ba or not bb:
        return False
    # 用包含系数：短标题的大部分关键词出现在长标题里就归为同一主题
    return len(ba & bb) / min(len(ba), len(bb)) >= 0.5


def _rule_topic_mapping(names: list[str]) -> dict[str, str]:
    """无 LLM 时按标题关键词归并近义主题，避免每段对话各自成一个主题。"""
    groups: list[list[str]] = []
    for name in names:
        for members in groups:
            if _similar_topic(name, members[0]):
                members.append(name)
                break
        else:
            groups.append([name])
    mapping: dict[str, str] = {}
    for members in groups:
        label = truncate(min(members, key=lambda n: (len(n), n)), TOPIC_TITLE_LIMIT)
        for name in members:
            mapping[name] = label
    return mapping


def _canonical_topics(entries: list[dict[str, Any]], client: LLMClient | None) -> dict[str, str]:
    """把近义主题名归并，减少主题碎片。"""
    names: list[str] = []
    for entry in entries:
        for topic in entry.get("topics") or []:
            if topic not in names:
                names.append(topic)
    if client is None:
        return _rule_topic_mapping(names)
    if len(names) <= 1:
        return {name: name for name in names}

    payload = _call(
        client,
        TOPIC_NORMALIZE_PROMPT,
        json.dumps(names, ensure_ascii=False),
    )
    mapping: dict[str, str] = {}
    if payload and isinstance(payload.get("mapping"), dict):
        for key, value in payload["mapping"].items():
            if isinstance(key, str) and isinstance(value, str) and value.strip():
                mapping[key] = truncate(value.strip(), TOPIC_TITLE_LIMIT)
    for name in names:
        mapping.setdefault(name, name)
    return mapping


def _merge_topics(
    entries: list[dict[str, Any]],
    client: LLMClient | None,
) -> list[dict[str, Any]]:
    mapping = _canonical_topics(entries, client)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        seen: set[str] = set()
        for topic in entry.get("topics") or []:
            name = mapping.get(topic, topic)
            key = _topic_key(name)
            if key in seen:
                continue
            seen.add(key)
            groups[key].append({"topic": name, "entry": entry})

    topics: list[dict[str, Any]] = []
    for key, items in groups.items():
        name = items[0]["topic"]
        conv_ids = []
        for item in items:
            conv_id = item["entry"]["conv_id"]
            if conv_id not in conv_ids:
                conv_ids.append(conv_id)

        if len(conv_ids) == 1:
            entry = items[0]["entry"]
            topics.append(
                {
                    "name": name,
                    "summary": entry.get("summary") or "",
                    "points": [{"text": point, "conv_ids": [entry["conv_id"]]} for point in entry.get("points") or []],
                    "conversation_ids": conv_ids,
                }
            )
            continue

        numbered = []
        index = 0
        for item in items:
            entry = item["entry"]
            for point in entry.get("points") or []:
                numbered.append({"index": index, "text": point, "conv_id": entry["conv_id"]})
                index += 1

        merged = None
        if client is not None and numbered:
            lines = "\n".join(f"[{row['index']}] {row['text']}" for row in numbered[:120])
            merged = _call(client, MERGE_PROMPT, f"主题：{name}\n要点：\n{lines}")

        if merged is None:
            seen: set[str] = set()
            points = []
            for row in numbered:
                if row["text"] in seen:
                    continue
                seen.add(row["text"])
                points.append({"text": row["text"], "conv_ids": [row["conv_id"]]})
            summary = items[0]["entry"].get("summary") or f"{len(conv_ids)} 个会话记录了这一主题"
        else:
            points = []
            for item in merged.get("points") or []:
                if not isinstance(item, dict):
                    continue
                text = truncate(_text(item.get("text")), 70)
                if not text:
                    continue
                sources = item.get("sources") if isinstance(item.get("sources"), list) else []
                convs: list[str] = []
                for src in sources:
                    if isinstance(src, int) and 0 <= src < len(numbered):
                        conv_id = numbered[src]["conv_id"]
                        if conv_id not in convs:
                            convs.append(conv_id)
                points.append({"text": text, "conv_ids": convs})
            summary = truncate(_text(merged.get("summary")), 160) or items[0]["entry"].get("summary") or ""

        topics.append(
            {
                "name": name,
                "summary": summary,
                "points": points[:MAX_POINTS],
                "conversation_ids": conv_ids,
            }
        )

    topics.sort(key=lambda t: (-len(t.get("conversation_ids") or []), -len(t.get("points") or []), t["name"]))
    # 同一批要点可能被模型挂到多个近义主题下，只保留首次出现的主题，避免脑图重复
    seen_points: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for topic in topics:
        unique: list[dict[str, Any]] = []
        for point in topic.get("points") or []:
            key = re.sub(r"\s+", "", point.get("text") or "")
            if not key or key in seen_points:
                continue
            seen_points.add(key)
            unique.append(point)
        if not unique:
            continue
        topic["points"] = unique
        deduped.append(topic)
    return deduped[: max(MAX_TOPICS, len(deduped))]


# ------------------------------------------------------------------ outputs
def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _conv_file_name(conv: dict[str, Any]) -> str:
    return f"{_safe_name(conv.get('title') or conv['conv_id'])}-{_safe_name(conv['conv_id'])[:12]}.md"


def _md_cell(value: Any) -> str:
    return _text(value).replace("|", "\\|").replace("\n", " ")


def _write_markdown(knowledge: dict[str, Any], target: Path) -> list[Path]:
    target.mkdir(parents=True, exist_ok=True)
    # 每次全量重写，先清掉上一轮的条目，避免主题改名后留下孤儿文件
    for stale in target.glob("*.md"):
        stale.unlink()
    conv_dir = target / "conversations"
    if conv_dir.is_dir():
        for stale in conv_dir.glob("*.md"):
            stale.unlink()
    files: list[Path] = []
    topics = knowledge.get("topics") or []
    conversations = knowledge.get("conversations") or []

    lines = [
        "# 知识汇总\n",
        f"\n> 会话 {len(conversations)} 个 · 主题 {len(topics)} 个\n",
    ]
    if knowledge.get("degraded"):
        lines.append("\n> 注意：部分或全部会话为抽取式摘要（LLM 调用失败或已关闭）。\n")
    lines.append("\n## 主题\n\n")
    for topic in topics:
        lines.append(
            f"- [{topic['name']}]({_safe_name(topic['name'])}.md)"
            f" — {topic.get('summary') or '（无摘要）'}"
            f"（{len(topic.get('points') or [])} 条要点）\n"
        )
    lines.append("\n## 会话\n\n")
    lines.append("| 会话 | 来源 | 要点 | 摘要 |\n| :--- | :--- | ---: | :--- |\n")
    for conv in conversations:
        lines.append(
            f"| [{_md_cell(conv.get('title') or conv['conv_id'])}](conversations/{_conv_file_name(conv)})"
            f" | {_md_cell(conv.get('source'))} | {len(conv.get('points') or [])}"
            f" | {_md_cell(truncate(conv.get('summary') or '', 100))} |\n"
        )
    index_path = target / "index.md"
    index_path.write_text("".join(lines), encoding="utf-8")
    files.append(index_path)

    titles = {c["conv_id"]: c.get("title") or c["conv_id"] for c in conversations}
    for topic in topics:
        body = [f"# {topic['name']}\n"]
        if topic.get("summary"):
            body.append(f"\n> {topic['summary']}\n")
        points = topic.get("points") or []
        if points:
            body.append("\n## 要点\n\n")
            body.extend(f"- {point['text']}\n" for point in points)
        if topic.get("conversation_ids"):
            body.append("\n## 来源\n\n")
            body.extend(
                f"- {titles.get(conv_id, conv_id)}（`{conv_id}`）\n"
                for conv_id in topic["conversation_ids"]
            )
        path = target / f"{_safe_name(topic['name'])}.md"
        path.write_text("".join(body), encoding="utf-8")
        files.append(path)

    conv_dir.mkdir(parents=True, exist_ok=True)
    for conv in conversations:
        body = [f"# {conv.get('title') or conv['conv_id']}\n"]
        if conv.get("summary"):
            body.append(f"\n> {conv['summary']}\n")
        if conv.get("points"):
            body.append("\n## 要点\n\n")
            body.extend(f"- {point}\n" for point in conv["points"])
        if conv.get("steps"):
            body.append("\n## 步骤\n\n")
            body.extend(f"{i}. {step}\n" for i, step in enumerate(conv["steps"], 1))
        if conv.get("pitfalls"):
            body.append("\n## 注意事项\n\n")
            body.extend(f"- {item}\n" for item in conv["pitfalls"])
        path = conv_dir / _conv_file_name(conv)
        path.write_text("".join(body), encoding="utf-8")
        files.append(path)
    return files


def _product_of(record: dict[str, Any]) -> str:
    """source 形如 yuanbao_pc / qwen_pc，取第一个下划线前的产品名。"""
    return str(record.get("source") or "").split("_")[0]


def _product_label(product: str, config_dir: str | None = None) -> str:
    try:
        return str(load_product_config(product, config_dir).get("display_name") or product)
    except (ConfigError, OSError):
        return product


def _targets(
    data_root: str | Path,
    products: Iterable[str] | None = None,
) -> tuple[DataLayout, list[dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, int]]:
    """读取归一化结果，筛出有实质内容的会话（按更新时间从新到旧）。

    返回 (layout, 可汇总会话, 消息索引, 统计)，统计含 conversations / no_text / trivial。
    """
    layout = DataLayout(data_root).ensure()
    conversations = load_jsonl(layout.out / "conversations.jsonl")
    messages = load_jsonl(layout.out / "messages.jsonl")
    wanted = {str(p) for p in products} if products else None
    if wanted is not None:
        conversations = [c for c in conversations if _product_of(c) in wanted]
        keep_ids = {c["conv_id"] for c in conversations}
        messages = [m for m in messages if m.get("conv_id") in keep_ids]

    by_conv: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for msg in messages:
        by_conv[msg["conv_id"]].append(msg)
    for rows in by_conv.values():
        rows.sort(key=lambda m: int(m.get("seq") or 0))

    with_text = [c for c in conversations if by_conv.get(c["conv_id"])]
    ordered = [c for c in with_text if _meaningful(by_conv[c["conv_id"]])]
    ordered.sort(key=lambda c: int(c.get("updated_at") or 0), reverse=True)
    stats = {
        "conversations": len(conversations),
        "no_text": len(conversations) - len(with_text),
        "trivial": len(with_text) - len(ordered),
    }
    return layout, ordered, by_conv, stats


def topic_index(
    data_root: str | Path,
    products: Iterable[str] | None = None,
    config_dir: str | None = None,
) -> list[dict[str, Any]]:
    """可汇总话题清单：有实质内容、按 updated_at 从新到旧编号（1=最新）。

    序号与知识汇总的「会话范围」完全一致，归一化后可打印给用户参考。
    """
    _layout, ordered, by_conv, _stats = _targets(data_root, products)
    labels: dict[str, str] = {}
    items: list[dict[str, Any]] = []
    for index, conv in enumerate(ordered, 1):
        product = _product_of(conv)
        if product not in labels:
            labels[product] = _product_label(product, config_dir)
        items.append(
            {
                "index": index,
                "conv_id": conv["conv_id"],
                "title": _text(conv.get("title")) or conv["conv_id"],
                "product": labels[product],
                "messages": len(by_conv[conv["conv_id"]]),
                "updated_at": int(conv.get("updated_at") or 0),
            }
        )
    return items


def parse_selection(spec: str | None) -> list[int]:
    """解析会话序号范围：「1」「1,2」「1-5」「1,3,5-10」→ 升序去重的 1 基序号。

    序号按会话更新时间从新到旧编号。空串返回 []（表示全部）。
    """
    tokens = [t for t in re.split(r"[,，\s]+", str(spec or "")) if t.strip()]
    picked: set[int] = set()
    for token in tokens:
        span = re.fullmatch(r"(\d+)-(\d+)", token)
        if span:
            start, end = int(span.group(1)), int(span.group(2))
            if start < 1 or end < start:
                raise ValueError(f"会话范围「{token}」不合法：区间应形如 1-5，且从 1 开始")
            picked.update(range(start, end + 1))
            continue
        if re.fullmatch(r"\d+", token):
            num = int(token)
            if num < 1:
                raise ValueError("会话序号从 1 开始")
            picked.add(num)
            continue
        raise ValueError(f"会话范围「{token}」格式错误，示例：1 / 1,2 / 1-5")
    return sorted(picked)


def build(
    data_root: str | Path,
    config_dir: str | None = None,
    on_progress: Any = None,
    limit: int | None = None,
    products: Iterable[str] | None = None,
    selection: str | None = None,
) -> dict[str, Any]:
    """逐会话摘要 + 主题合并，写出 knowledge.json 与 Markdown。

    products 为空时汇总全部客户端；否则只汇总指定客户端。
    selection 为会话序号范围（如 1,3,5-10，1=最近更新的会话）；为空时用 limit 或全部。
    """
    say = on_progress or (lambda _msg: None)
    products = list(products) if products else None
    layout, ordered, by_conv, stats = _targets(data_root, products)
    if products:
        say(f"汇总范围：{'、'.join(sorted(products))}（{stats['conversations']} 个会话）")
    if not stats["conversations"]:
        raise ValueError("没有可汇总的对话：先跑 harvest + normalize")
    if not ordered:
        raise ValueError("没有可汇总的对话：这些会话都没有助手的实质回答")

    wanted_idx = parse_selection(selection)
    if wanted_idx:
        selected = [ordered[i - 1] for i in wanted_idx if i <= len(ordered)]
        if not selected:
            raise ValueError(
                f"会话范围超出可用范围：共 {len(ordered)} 个会话，填写的序号为 {selection}"
            )
        if len(selected) < len(wanted_idx):
            say(f"范围中 {len(wanted_idx) - len(selected)} 个序号超出可用会话数（共 {len(ordered)}）")
    elif limit:
        selected = ordered[:limit]
    else:
        selected = ordered

    cfg = LLMConfig.load(layout.root)
    client = LLMClient(cfg, layout.cache / "llm-summary") if cfg else None
    scope = f"知识汇总：{len(selected)} 个会话"
    if wanted_idx:
        scope += f"（序号 {selection}）"
    elif limit:
        scope += f"（试跑，仅前 {len(selected)} 个）"
    skipped = []
    if stats["no_text"]:
        skipped.append(f"{stats['no_text']} 个无正文")
    if stats["trivial"]:
        skipped.append(f"{stats['trivial']} 个无实质内容")
    if skipped:
        scope += "，跳过 " + "、".join(skipped) + " 会话"
    say(scope)
    if cfg is None:
        say("未配置 LLM：使用抽取式摘要（降级模式）")
    else:
        say(f"LLM：{cfg.model}（{cfg.base_url}）")

    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    for index, conv in enumerate(selected, 1):
        entry = _summarize_conversation(conv, by_conv.get(conv["conv_id"], []), client)
        entries.append(entry)
        if entry.get("degraded"):
            warnings.append(f"{conv['conv_id']}: 汇总降级（LLM 不可用或调用失败）")
        flag = "（已降级）" if entry.get("degraded") else ""
        say(f"[{index}/{len(selected)}] {truncate(entry['title'], 20)} · {len(entry['points'])} 条要点{flag}")
    if warnings:
        say(f"注意：{len(warnings)} 个会话调用失败，已降级为抽取式摘要（详见 knowledge.json warnings）")

    topics = _merge_topics(entries, client)
    knowledge = {
        "version": SCHEMA_VERSION,
        "generated_at": _iso_now(),
        "model": cfg.model if cfg else None,
        "degraded": client is None or bool(warnings),
        "counts": {
            "conversations": len(entries),
            "topics": len(topics),
            "points": sum(len(t.get("points") or []) for t in topics),
        },
        "conversations": entries,
        "topics": topics,
        "warnings": warnings[:50],
    }
    if client is not None:
        knowledge["llm"] = {"calls": client.calls, "cache_hits": client.cache_hits}

    target = layout.out / "knowledge"
    files = _write_markdown(knowledge, target)
    knowledge["files"] = [str(p) for p in files]
    _write_json(target / "knowledge.json", knowledge)
    say(f"完成：主题 {len(topics)} 个，要点 {knowledge['counts']['points']} 条 → {target}")
    return knowledge


def load(data_root: str | Path) -> dict[str, Any] | None:
    path = DataLayout(data_root).out / "knowledge" / "knowledge.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


__all__ = ["build", "load", "topic_index", "parse_selection", "SCHEMA_VERSION", "MAX_TOPICS"]
