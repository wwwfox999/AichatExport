"""渲染层编排：读知识汇总 → 主题视图大纲 → 多格式产物。

默认只输出主题视图（知识汇总后的知识点），会话视图可按需显式传入 views。
主题大纲优先由 LLM 归类、合并后生成，失败时回落到规则大纲。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Iterable

from ..config import DataLayout
from ..knowledge import load as load_knowledge
from ..knowledge.outline import build_all
from ..llm import LLMClient, LLMConfig
from .render import FORMATS, render_all
from .summarize import summarize_outline

__all__ = ["generate", "FORMATS"]

VIEWS = ("topic",)


def generate(
    data_root: str | Path,
    out_dir: str | Path | None = None,
    formats: Iterable[str] = ("html", "md"),
    views: Iterable[str] = VIEWS,
    title: str = "AIchatExport 脑图",
    use_llm: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    layout = DataLayout(data_root).ensure()
    knowledge = load_knowledge(layout.root)
    say = on_progress or (lambda _message: None)

    if not knowledge or not knowledge.get("conversations"):
        return {
            "outline": {},
            "files": [],
            "warning": "知识汇总为空：先运行 normalize 与 knowledge",
        }

    outlines = build_all(knowledge)
    llm_meta: dict[str, Any] = {"model": None, "calls": 0, "cache_hits": 0, "degraded": False}
    if "topic" in set(views) and use_llm:
        cfg = LLMConfig.load(layout.root)
        if cfg is None:
            llm_meta["degraded"] = True
            say("未启用 LLM：脑图使用规则大纲（降级）")
        else:
            client = LLMClient(cfg, layout.cache / "llm-mindmap")
            say(f"LLM 汇总脑图：{cfg.model}（{cfg.base_url}）")
            outline = summarize_outline(knowledge, client)
            llm_meta.update(
                model=cfg.model,
                calls=client.calls,
                cache_hits=client.cache_hits,
                degraded=outline is None,
            )
            if outline:
                outlines["topic"] = outline
                say(
                    f"LLM 汇总完成：分支 {len(outline.get('children') or [])} 个"
                    f"（调用 {client.calls} 次，缓存命中 {client.cache_hits} 次）"
                )
            else:
                say("! LLM 汇总失败，脑图改用规则大纲")

    selected = {key: value for key, value in outlines.items() if key in set(views)}
    target = Path(out_dir) if out_dir else layout.out / "mindmap"
    files = render_all(selected, target, formats=formats, title=title)
    # 清掉本次未选视图的旧文件（如早期生成的 conversation.*），避免产物面板出现重复文件
    for view in {"topic", "conversation"} - set(selected):
        for stale in target.glob(f"{view}.*"):
            if stale.is_file():
                try:
                    stale.unlink()
                except OSError:
                    pass

    manifest = {
        "views": list(selected),
        "formats": list(formats),
        "files": [str(p) for p in files],
        "llm": llm_meta,
        "counts": {
            "topics": len(knowledge.get("topics") or []),
            "points": (knowledge.get("counts") or {}).get("points", 0),
            "conversations": len(knowledge.get("conversations") or []),
        },
    }
    (target / "index.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**manifest, "outline": selected}
