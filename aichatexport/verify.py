"""验收自检（方案书第 12 节）。

把清单里的 7 条变成可执行检查，避免"看起来跑完了"。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .config import DataLayout
from .normalize import load_jsonl, normalize

MAX_DEPTH = 4
TITLE_LIMIT = 12


def _hash_files(paths: list[Path]) -> str:
    digest = hashlib.sha1()
    for path in paths:
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _tree_depth(node: dict[str, Any], depth: int = 1) -> int:
    children = node.get("children") or []
    if not children:
        return depth
    return max(_tree_depth(child, depth + 1) for child in children)


def _tree_titles(node: dict[str, Any], out: list[str]) -> None:
    out.append(node.get("title") or "")
    for child in node.get("children") or []:
        _tree_titles(child, out)


def verify(
    data_root: str | Path,
    config_dir: str | None = None,
    idempotent_check: bool = True,
    on_progress: Any = None,
) -> dict[str, Any]:
    layout = DataLayout(data_root).ensure()
    conversations = load_jsonl(layout.out / "conversations.jsonl")
    messages = load_jsonl(layout.out / "messages.jsonl")
    results: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, level: str = "required") -> None:
        results.append({"name": name, "ok": bool(ok), "detail": detail, "level": level})

    if not messages:
        add("数据可用", False, "out/messages.jsonl 为空：先跑 harvest + normalize")
        return {"results": results, "ok": False}

    # 1) 采集覆盖率：只看"应该有消息"的会话，避免把只有元数据的缓存会话算成失败
    with_msgs = {m["conv_id"] for m in messages}
    expected = [c for c in conversations if int(c.get("message_count") or 0) > 0]
    covered = [c for c in expected if c["conv_id"] in with_msgs]
    coverage = len(covered) / max(1, len(expected))
    add(
        "会话覆盖率（有消息的会话 / 应有消息的会话）",
        coverage >= 0.99,
        f"{len(covered)}/{len(expected)} = {coverage:.1%}（<99% 说明列表页未采完或详情被截断）",
    )
    metadata_only = len(conversations) - len(expected)
    if metadata_only:
        add(
            "仅元数据会话",
            True,
            f"{metadata_only} 个（本地缓存只存了列表，需 L0/L1 在线补全）",
            level="info",
        )

    # 2) 消息完整性
    actual: dict[str, int] = {}
    for msg in messages:
        actual[msg["conv_id"]] = actual.get(msg["conv_id"], 0) + 1
    mismatches = []
    for conv in conversations:
        expected = conv.get("message_count")
        got = actual.get(conv["conv_id"], 0)
        if expected and got < expected:
            mismatches.append(f"{conv['conv_id']}({got}/{expected})")
    add(
        "消息完整性（实收 vs message_count）",
        not mismatches,
        "全部吻合" if not mismatches else f"{len(mismatches)} 个会话不齐: {', '.join(mismatches[:6])}",
    )

    # 3) 幂等性
    if idempotent_check:
        if on_progress:
            on_progress("重跑 normalize 校验幂等性…")
        files = [
            layout.out / "conversations.jsonl",
            layout.out / "messages.jsonl",
            layout.out / "attachments.jsonl",
        ]
        before = _hash_files(files)
        normalize(layout.root, config_dir)
        after = _hash_files(files)
        add("幂等性（连续两次 normalize 输出一致）", before == after, "输出哈希一致" if before == after else "两次输出不一致")
    else:
        seen = set()
        dup = 0
        for msg in messages:
            key = (msg["conv_id"], msg["msg_id"])
            if key in seen:
                dup += 1
            seen.add(key)
        add("幂等性（输出无重复主键）", dup == 0, f"重复 {dup} 条")

    # 4) 可恢复性
    state_files = sorted(layout.state.glob("*.json"))
    detail = []
    for path in state_files:
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            detail.append(f"{path.name}: done={len(data.get('done_convs') or [])}, partial={len(data.get('partial') or {})}")
        except (OSError, json.JSONDecodeError):
            detail.append(f"{path.name}: 无法解析")
    add("可恢复性（断点文件存在）", bool(state_files), "; ".join(detail) or "没有断点文件（从未跑过 L0/L1 时正常）", level="info")

    # 5) 汇总覆盖率
    kb = _load_knowledge(layout.root)
    if kb:
        entries = kb.get("conversations") or []
        summarized = [c for c in entries if (c.get("summary") or c.get("points"))]
        ratio = len(summarized) / max(1, len(conversations))
        add(
            "知识汇总覆盖率（已汇总会话 / 全部会话）",
            ratio >= 0.99,
            f"{len(summarized)}/{len(conversations)} = {ratio:.1%}"
            + ("（降级摘要，建议配置 LLM）" if kb.get("degraded") else ""),
            level="required" if kb.get("degraded") is not True else "info",
        )
        topic_count = len(kb.get("topics") or [])
        point_count = int((kb.get("counts") or {}).get("points") or 0)
        add("主题与要点", topic_count > 0 and point_count > 0, f"主题 {topic_count} 个，要点 {point_count} 条")

        conv_ids = {c["conv_id"] for c in conversations}
        orphan = 0
        for topic in kb.get("topics") or []:
            for point in topic.get("points") or []:
                if not point.get("conv_ids"):
                    orphan += 1
                elif any(cid not in conv_ids for cid in point["conv_ids"]):
                    orphan += 1
        add(
            "可回溯性（每条要点都能指回会话）",
            orphan == 0,
            "全部可回溯" if orphan == 0 else f"{orphan} 条要点缺少有效来源",
        )
    else:
        add("知识汇总", False, "out/knowledge/knowledge.json 不存在：先跑 knowledge")

    # 6) 可读性
    if kb:
        from .knowledge.outline import TITLE_LIMIT, build_all

        problems = []
        for view, outline in build_all(kb).items():
            depth = _tree_depth(outline)
            titles: list[str] = []
            _tree_titles(outline, titles)
            too_long = [t for t in titles if len(t) > TITLE_LIMIT]
            if depth > MAX_DEPTH:
                problems.append(f"{view} 深度 {depth} > {MAX_DEPTH}")
            if too_long:
                problems.append(f"{view} 有 {len(too_long)} 个标题超过 {TITLE_LIMIT} 字")
        add(f"脑图可读性（≤{MAX_DEPTH} 层、标题 ≤{TITLE_LIMIT} 字）", not problems, "通过" if not problems else "; ".join(problems))
    else:
        add("脑图可读性", False, "缺少知识汇总，无法生成脑图大纲")

    ok = all(r["ok"] for r in results if r["level"] == "required")
    return {"results": results, "ok": ok}


def _load_knowledge(data_root: str | Path) -> dict[str, Any] | None:
    path = DataLayout(data_root).out / "knowledge" / "knowledge.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None
