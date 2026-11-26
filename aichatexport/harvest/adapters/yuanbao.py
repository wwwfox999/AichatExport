"""腾讯元宝适配器。

方案书 3.3.5 给出的路径属于"某次实测结论"，这里只作为 yaml 默认值，
运行时以配置为准；字段映射同样放在 yaml，接口改动不影响代码。

实测（Chromium 157 / 2026-11）：
- 会话详情返回 `data.convs`，每条消息 `{id, speaker: human|ai, speech, speechesV2, createTime}`；
- AI 消息的 `speech` 常为空，正文在 `speechesV2[].content[]` 里（type=text 的 msg 字段）；
- 搜索类回答还会带 `type=searchGuid` 的引用块，需要单独收进 refs。
"""

from __future__ import annotations

import re
from typing import Any

from .generic import GenericAdapter
from .base import pick

_MD_HINT = re.compile(r"(\*\*.+?\*\*|^#{1,6} |```|^\s*[-*] )", re.M)


class YuanbaoAdapter(GenericAdapter):
    product = "yuanbao"

    def content_hook(self, item: dict[str, Any], text: str, content_type: str) -> tuple[str, str]:
        if text and text.strip():
            return text, content_type

        parts: list[str] = []
        for block in item.get("speechesV2") or []:
            if not isinstance(block, dict):
                continue
            for part in block.get("content") or []:
                if not isinstance(part, dict):
                    continue
                kind = str(part.get("type") or "").lower()
                if kind in {"text", "markdown"}:
                    message = part.get("msg") or part.get("text") or part.get("content") or ""
                    if isinstance(message, str) and message.strip():
                        parts.append(message.strip())
                elif kind in {"code", "code_block"}:
                    code = pick(part, ["msg", "code", "text"], "")
                    if code:
                        parts.append(f"```\n{code}\n```")
        if not parts:
            return text, content_type
        joined = "\n\n".join(parts)
        return joined, ("markdown" if _MD_HINT.search(joined) else "text")

    def refs_from(self, item: dict[str, Any], text: str) -> list[dict[str, Any]]:
        refs = super().refs_from(item, text)
        seen = {r.get("url") for r in refs}
        for block in item.get("speechesV2") or []:
            if not isinstance(block, dict):
                continue
            for part in block.get("content") or []:
                if not isinstance(part, dict) or str(part.get("type")).lower() != "searchguid":
                    continue
                for doc in part.get("docs") or []:
                    if not isinstance(doc, dict):
                        continue
                    url = doc.get("url")
                    if url and url not in seen:
                        refs.append(
                            {
                                "type": "citation",
                                "url": url,
                                "title": doc.get("title") or "",
                            }
                        )
                        seen.add(url)
        return refs[:30]
