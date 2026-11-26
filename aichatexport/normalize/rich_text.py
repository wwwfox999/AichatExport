"""富文本 → Markdown 与内部标记清洗（方案书第 5 节）。

原则：正文清洗，原文保留在 raw 里，随时可回溯。
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Iterable

# 思维链 / 工具调用 / 内部协议片段
_INTERNAL_PATTERNS = [
    re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.S | re.I),
    re.compile(r"<search>.*?</search>", re.S | re.I),
    re.compile(r"<\|[^|>]{0,40}\|>"),
    re.compile(r"\[\[[^\[\]]{0,80}\]\]"),
    re.compile(r"</?(?:tool|ref|reference|analysis|system|internal)\b[^>]*>", re.I),
    re.compile(r"\{\{.*?\}\}", re.S),
    # 元宝富文本里的样式锚点，如 [](@mark_underline=1)
    re.compile(r"\[\]\(@[^)]{0,80}\)"),
]

_URL_RE = re.compile(r"https?://[^\s<>\"'）)】]+")


def strip_internal_markers(text: str) -> str:
    if not text:
        return ""
    out = text
    for pattern in _INTERNAL_PATTERNS:
        out = pattern.sub("", out)
    # 收敛多余空行
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def extract_urls(text: str, limit: int = 20) -> list[str]:
    seen: list[str] = []
    for url in _URL_RE.findall(text or ""):
        url = url.rstrip(".,;:!?，。；：！？")
        if url not in seen:
            seen.append(url)
        if len(seen) >= limit:
            break
    return seen


_BLOCK_TAGS = {
    "p": "\n\n",
    "div": "\n",
    "section": "\n",
    "article": "\n",
    "br": "\n",
    "hr": "\n\n---\n\n",
}


def _inline(node) -> str:
    tag = node.tag if isinstance(node.tag, str) else ""
    text = node.text or ""
    for child in list(node):
        inner = _inline(child)
        if tag in ("strong", "b"):
            inner = f"**{inner}**"
        elif tag in ("em", "i"):
            inner = f"*{inner}*"
        elif tag == "code":
            inner = f"`{inner}`"
        elif tag == "a":
            href = child.get("href") or ""
            inner = f"[{inner}]({href})" if href else inner
        elif tag in ("del", "s"):
            inner = f"~~{inner}~~"
        text += inner + (child.tail or "")
    return text


def html_to_markdown(markup: str) -> str:
    if not markup or "<" not in markup:
        return markup
    try:
        from lxml import html as lxml_html
    except ImportError:  # 无 lxml 时做保守的标签剥离
        text = re.sub(r"<script.*?</script>|<style.*?</style>", "", markup, flags=re.S | re.I)
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
        text = re.sub(r"</p>", "\n\n", text, flags=re.I)
        text = re.sub(r"<[^>]+>", "", text)
        return html_lib.unescape(text).strip()

    try:
        root = lxml_html.fragment_fromstring(markup, create_parent=True)
    except Exception:
        return markup

    lines: list[str] = []

    def render(node, indent: int = 0) -> None:
        tag = node.tag if isinstance(node.tag, str) else ""
        if tag in ("script", "style"):
            return
        if tag == "pre":
            code = node.text or ""
            for child in node:
                code += (child.text or "") + (child.tail or "")
            classes = node.get("class") or ""
            lang = ""
            match = re.search(r"language-([\w+-]+)", classes)
            if match:
                lang = match.group(1)
            lines.append(f"```{lang}\n{code.rstrip()}\n```\n")
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag[1])
            lines.append("#" * level + " " + _inline(node).strip() + "\n")
            return
        if tag in ("ul", "ol"):
            ordered = tag == "ol"
            for i, item in enumerate(node.findall("li"), 1):
                marker = f"{i}." if ordered else "-"
                lines.append("  " * indent + f"{marker} {_inline(item).strip()}")
            lines.append("")
            return
        if tag == "blockquote":
            body = _inline(node).strip()
            lines.append("\n".join("> " + line for line in body.splitlines()) + "\n")
            return
        if tag == "table":
            rows = []
            for tr in node.iter("tr"):
                cells = [_inline(td).strip() for td in tr.iter() if td.tag in ("td", "th")]
                if cells:
                    rows.append(cells)
            if rows:
                header = rows[0]
                lines.append("| " + " | ".join(header) + " |")
                lines.append("| " + " | ".join("---" for _ in header) + " |")
                for row in rows[1:]:
                    lines.append("| " + " | ".join(row) + " |")
                lines.append("")
            return

        inline_text = _inline(node).strip()
        if inline_text:
            lines.append(inline_text + _BLOCK_TAGS.get(tag, "\n"))
        for child in list(node):
            render(child, indent)

    for child in list(root):
        render(child)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_HTML_HINT = re.compile(
    r"</?(?:p|div|br|span|strong|b|i|em|u|s|del|ul|ol|li|h[1-6]|pre|code|table|thead|tbody|tr|td|th|blockquote|a|img|hr)\b",
    re.I,
)


def to_markdown(content: str, content_type: str = "text") -> str:
    if not content:
        return ""
    if content_type in {"html", "rich_text"}:
        return html_to_markdown(content)
    if _HTML_HINT.search(content):
        return html_to_markdown(content)
    return content


def truncate(text: str, limit: int = 40) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def sentences(text: str, limit: int = 200) -> Iterable[str]:
    for part in re.split(r"(?<=[。！？.!?\n])", text or ""):
        part = part.strip()
        if part:
            yield part[:limit]
