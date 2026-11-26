"""脑图渲染（方案书 7.3）。

支持 Markdown / FreeMind(.mm) / XMind(.xmind) / 自包含 HTML。
全部零外部依赖：HTML 不引 CDN，XMind 直接按 Zen 的 zip 结构构造。
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import zipfile
from pathlib import Path
from typing import Any, Iterable

from ..normalize.rich_text import truncate


# ------------------------------------------------------------------ markdown
def to_markdown(outline: dict[str, Any]) -> str:
    """输出便于阅读的 Markdown：主题分节、要点列表、来源汇总。"""

    def refs_of(node: dict[str, Any]) -> list[str]:
        convs: list[str] = []
        msgs: list[str] = []
        queue = [node]
        while queue:
            current = queue.pop(0)
            for ref in current.get("refs") or []:
                conv = str(ref.get("conv_id") or "")
                if not conv:
                    continue
                if conv not in convs:
                    convs.append(conv)
                if ref.get("msg_id"):
                    label = f"{conv}/{ref['msg_id']}"
                    if label not in msgs:
                        msgs.append(label)
            queue.extend(current.get("children") or [])
        # 有具体消息引用时不再重复列出会话级引用
        with_msg = {label.split("/", 1)[0] for label in msgs}
        return msgs + [conv for conv in convs if conv not in with_msg]

    def bullets(nodes: list[dict[str, Any]], depth: int) -> list[str]:
        rows: list[str] = []
        indent = "  " * depth
        for node in nodes:
            rows.append(f"{indent}- {node.get('title') or ''}")
            if node.get("summary"):
                rows.append(f"{indent}  - _{node['summary']}_")
            rows.extend(bullets(node.get("children") or [], depth + 1))
        return rows

    lines: list[str] = [f"# {outline.get('title') or '知识脑图'}\n"]
    if outline.get("summary"):
        lines.append(f"> {outline['summary']}\n")

    for topic in outline.get("children") or []:
        lines.append("\n---\n")
        lines.append(f"## {topic.get('title') or ''}\n")
        if topic.get("summary"):
            lines.append(f"> {topic['summary']}\n")
        body = bullets(topic.get("children") or [], 0)
        if body:
            lines.append("\n" + "\n".join(body) + "\n")
        refs = refs_of(topic)
        if refs:
            shown = "、".join(refs[:12])
            if len(refs) > 12:
                shown += f" 等 {len(refs)} 个"
            lines.append(f"\n> 来源：{shown}")

    lines.append("\n---\n")
    lines.append("*由 AIchatExport 生成*")
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text + "\n"


# ------------------------------------------------------------------ freemind
def to_freemind(outline: dict[str, Any], title: str = "AIchatExport 脑图") -> str:
    def attr(value: str) -> str:
        return html.escape(str(value or ""), quote=True).replace("\n", " ")

    def walk(node: dict[str, Any], depth: int) -> str:
        pad = "  " * depth
        label = node.get("title") or ""
        if node.get("summary"):
            label = f"{label}（{node['summary']}）"
        children = node.get("children") or []
        if children:
            inner = "\n".join(walk(child, depth + 1) for child in children)
            return f'{pad}<node TEXT="{attr(label)}">\n{inner}\n{pad}</node>'
        return f'{pad}<node TEXT="{attr(label)}"/>'

    return (
        '<map version="1.0.1">\n'
        f'<!-- {attr(title)} -->\n'
        f'{walk(outline, 0)}\n'
        "</map>\n"
    )


# --------------------------------------------------------------------- xmind
def _topic(node: dict[str, Any], path: str) -> dict[str, Any]:
    topic: dict[str, Any] = {
        "id": "t-" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:12],
        "class": "topic",
        "title": node.get("title") or "",
    }
    if node.get("summary"):
        topic["notes"] = {"plain": {"content": node["summary"]}}
    children = node.get("children") or []
    if children:
        topic["children"] = {
            "attached": [_topic(child, f"{path}/{i}") for i, child in enumerate(children)]
        }
    return topic


def write_xmind(outline: dict[str, Any], path: str | Path, title: str = "AIchatExport 脑图") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet = {
        "id": "sheet-1",
        "class": "sheet",
        "title": title,
        "rootTopic": _topic(outline, "root"),
    }
    sheet["rootTopic"]["structureClass"] = "org.xmind.ui.logic.right"
    metadata = {
        "creator": {"name": "aichatexport", "version": "0.1.0"},
        "activeSheetId": "sheet-1",
    }
    manifest = {"file-entries": {"content.json": {}, "metadata.json": {}}}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("content.json", json.dumps([sheet], ensure_ascii=False))
        zf.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False))
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    return path


# ---------------------------------------------------------------------- html
_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{
  --bg: #0f1115; --panel: #171a21; --text: #e6e8ee; --muted: #8b93a7;
  --line: #2a2f3a; --accent: #6ea8fe; --accent2: #7ee0b8;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.6 -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }}
header {{ position: sticky; top: 0; z-index: 5; display: flex; gap: 16px; align-items: center;
  padding: 14px 20px; background: rgba(15,17,21,.92); backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--line); }}
h1 {{ font-size: 16px; margin: 0; font-weight: 600; }}
.meta {{ color: var(--muted); font-size: 12px; }}
input[type=search] {{ margin-left: auto; width: 240px; padding: 7px 10px; border-radius: 8px;
  border: 1px solid var(--line); background: var(--panel); color: var(--text); outline: none; }}
input[type=search]:focus {{ border-color: var(--accent); }}
main {{ display: grid; grid-template-columns: 1fr 340px; gap: 0; min-height: calc(100vh - 57px); }}
.tree {{ padding: 20px 24px 60px; overflow: auto; }}
aside {{ border-left: 1px solid var(--line); padding: 18px; background: var(--panel);
  position: sticky; top: 57px; height: calc(100vh - 57px); overflow: auto; }}
ul {{ list-style: none; margin: 0; padding-left: 18px; border-left: 1px dashed var(--line); }}
.tree > ul {{ border-left: none; padding-left: 0; }}
li {{ margin: 3px 0; }}
.node {{ display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border-radius: 7px;
  cursor: default; }}
.node:hover {{ background: #232838; }}
.node.root {{ font-weight: 700; font-size: 15px; color: var(--accent2); }}
.node.lvl1 {{ font-weight: 600; color: var(--accent); }}
.node.lvl2 {{ color: #cfd6e6; }}
.node.lvl3 {{ color: var(--muted); }}
.sum {{ color: var(--muted); font-size: 12px; }}
.hidden {{ display: none !important; }}
.ref {{ color: #5a6478; font-size: 11px; font-family: ui-monospace, Consolas, monospace; }}
.legend {{ color: var(--muted); font-size: 12px; margin-bottom: 12px; }}
#detail h3 {{ margin: 0 0 8px; font-size: 14px; }}
#detail .row {{ padding: 8px 0; border-bottom: 1px solid var(--line); font-size: 13px; }}
#detail .quote {{ color: #c8d1e3; }}
#detail .ref {{ display: block; margin-top: 4px; }}
mark {{ background: #3b4a2f; color: #e9ffd6; padding: 0 2px; border-radius: 3px; }}
.empty {{ color: var(--muted); }}
</style>
</head>
<body>
<header>
  <h1>{title}</h1>
  <span class="meta">{summary}</span>
  <input id="q" type="search" placeholder="搜索节点…">
</header>
<main>
  <div class="tree" id="tree">{body}</div>
  <aside id="detail"><div class="empty">点击节点查看摘要与原文引用</div></aside>
</main>
<script>
const outline = {data};

function esc(s) {{ return String(s == null ? '' : s); }}

function walk(node, depth, parentPath) {{
  const li = document.createElement('li');
  const path = parentPath ? parentPath + '/' + node.title : node.title;
  li.dataset.path = path;
  const span = document.createElement('span');
  span.className = 'node lvl' + Math.min(depth, 3) + (depth === 0 ? ' root' : '');
  span.textContent = node.title;
  span.dataset.path = path;
  const kids = node.children || [];
  if (kids.length) {{
    const details = document.createElement('details');
    details.open = depth < 2;
    const summary = document.createElement('summary');
    summary.style.listStyle = 'none';
    summary.style.cursor = 'pointer';
    summary.appendChild(span);
    if (node.summary) {{
      const s = document.createElement('span');
      s.className = 'sum';
      s.textContent = '  ' + node.summary;
      summary.appendChild(s);
    }}
    details.appendChild(summary);
    const ul = document.createElement('ul');
    kids.forEach(k => ul.appendChild(walk(k, depth + 1, path)));
    details.appendChild(ul);
    li.appendChild(details);
  }} else {{
    li.appendChild(span);
    if (node.summary) {{
      const s = document.createElement('span');
      s.className = 'sum';
      s.textContent = '  ' + node.summary;
      li.appendChild(s);
    }}
  }}
  const ref = (node.refs || [])[0];
  if (ref && ref.conv_id) {{
    const r = document.createElement('span');
    r.className = 'ref';
    r.textContent = '  ' + ref.conv_id + (ref.msg_id ? '/' + ref.msg_id : '');
    li.appendChild(r);
  }}
  span.addEventListener('click', ev => {{
    ev.stopPropagation();
    showDetail(node);
  }});
  return li;
}}

function findNode(node, path) {{
  if (!node) return null;
  if ((node.title || '') === path) return node;
  for (const child of (node.children || [])) {{
    const hit = findNode(child, path);
    if (hit) return hit;
  }}
  return null;
}}

function showDetail(node) {{
  const box = document.getElementById('detail');
  const refs = node.refs || [];
  const kids = node.children || [];
  const parts = [];
  parts.push('<h3>' + esc(node.title) + '</h3>');
  if (node.full_title) parts.push('<div class="row">' + esc(node.full_title) + '</div>');
  if (node.summary) parts.push('<div class="row">' + esc(node.summary) + '</div>');
  if (kids.length) parts.push('<div class="row">子节点 ' + kids.length + ' 个</div>');
  refs.forEach(r => {{
    parts.push('<div class="row">原文引用<span class="ref">' + esc(r.conv_id || '') + ' / ' + esc(r.msg_id || '') + '</span></div>');
  }});
  if (!refs.length && !node.summary && !node.full_title) parts.push('<div class="empty">无更多信息</div>');
  box.innerHTML = parts.join('');
}}

const root = outline;
document.getElementById('tree').appendChild(walk(root, 0, ''));
document.getElementById('q').addEventListener('input', ev => {{
  const q = ev.target.value.trim().toLowerCase();
  function apply(li) {{
    const own = li.dataset.path.toLowerCase().includes(q);
    const childHit = Array.from(li.querySelectorAll('li')).some(k => k.dataset.path.toLowerCase().includes(q));
    const hit = own || childHit;
    li.classList.toggle('hidden', !!q && !hit);
    if (q && hit) {{
      const details = li.querySelector(':scope > details');
      if (details) details.open = true;
    }}
    return hit;
  }}
  document.querySelectorAll('.tree li').forEach(apply);
}});
</script>
</body>
</html>
"""


def to_html(outline: dict[str, Any], title: str = "AIchatExport 脑图") -> str:
    body = "<!-- 由 aichatexport 生成 -->"
    data = json.dumps(outline, ensure_ascii=False).replace("</", "<\\/")
    return _HTML_TEMPLATE.format(
        title=html.escape(title),
        summary=html.escape(outline.get("summary") or ""),
        body=body,
        data=data,
    )


# ------------------------------------------------------------------- dispatch
def render(outline: dict[str, Any], fmt: str, path: str | Path, title: str = "AIchatExport 脑图") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = fmt.lower()
    if fmt in {"md", "markdown"}:
        path.write_text(to_markdown(outline), encoding="utf-8")
    elif fmt in {"mm", "freemind"}:
        path.write_text(to_freemind(outline, title), encoding="utf-8")
    elif fmt == "xmind":
        write_xmind(outline, path, title)
    elif fmt == "html":
        path.write_text(to_html(outline, title), encoding="utf-8")
    elif fmt == "json":
        path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        raise ValueError(f"不支持的格式: {fmt}")
    return path


FORMATS = ("html", "md", "mm", "xmind", "json")


def render_all(
    outlines: dict[str, dict[str, Any]],
    out_dir: str | Path,
    formats: Iterable[str] = ("html", "md"),
    title: str = "AIchatExport 脑图",
) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = {"topic": "主题脑图", "conversation": "会话脑图"}
    paths: list[Path] = []
    for view, outline in outlines.items():
        for fmt in formats:
            filename = f"{view}.{ 'md' if fmt == 'markdown' else fmt }"
            paths.append(render(outline, fmt, out_dir / filename, title=f"{title} · {names.get(view, view)}"))
    return paths
