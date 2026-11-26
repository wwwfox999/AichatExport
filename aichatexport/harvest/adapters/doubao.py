"""豆包适配器。

豆包 PC 端走 Chromium 套壳，接口路径未在方案书里实测给出（方案书 3.3.4 要求现场发现），
因此这里不做路径猜测：全部由 config/doubao.yaml 提供，缺失时 sniff 补齐。
仅保留客户端特有的内容结构差异处理（content 数组里混排 text / code / card）。
"""

from __future__ import annotations

from typing import Any

from .generic import GenericAdapter, iter_blocks
from .base import pick


class DoubaoAdapter(GenericAdapter):
    product = "doubao"

    def content_hook(self, item: dict[str, Any], text: str, content_type: str) -> tuple[str, str]:
        # 豆包卡片消息把正文放在 card.content 里，上面 generic 已经能兜住；
        # 这里只处理"卡片里只有一个 URL"的情况，标成 card 以便后续清洗。
        if not text:
            for block in iter_blocks(item.get("content")):
                if isinstance(block, dict) and str(block.get("type", "")).lower() == "card":
                    url = pick(block, ["url", "jump_url", "link"], "")
                    if url:
                        return url, "card"
        return text, content_type
