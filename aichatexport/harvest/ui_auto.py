"""L3：UI 自动化兜底（方案书 3.6）。

仅在"端口被禁 + 强签名 + 缓存加密"同时成立时使用。
优先驱动网页版（选择器可配），客户端原生控件自动化（UIA）容易随分辨率/主题失效，
这里不做，避免引入 pywinauto 这种不稳定的强依赖。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..config import DataLayout, load_product_config
from .runner import HarvestReport
from .sink import StageWriter, content_hash

_JS_LIST = """
([itemSel, scrollSel]) => {
  const items = Array.from(document.querySelectorAll(itemSel));
  const container = scrollSel ? document.querySelector(scrollSel) : null;
  const rows = items.map((el, i) => ({
    index: i,
    title: (el.innerText || '').trim().slice(0, 80),
    href: el.getAttribute('href') || (el.querySelector('a') ? el.querySelector('a').getAttribute('href') : ''),
    id: el.getAttribute('data-id') || el.getAttribute('data-conv-id') || ''
  }));
  const info = container ? {scrollTop: container.scrollTop, scrollHeight: container.scrollHeight} : {scrollTop: 0, scrollHeight: 0};
  return {rows, info};
}
"""

_JS_SCROLL = """
([scrollSel, step]) => {
  const container = scrollSel ? document.querySelector(scrollSel) : document.scrollingElement;
  if (!container) return false;
  const before = container.scrollTop;
  container.scrollTop = before + step;
  return container.scrollTop !== before;
}
"""

_JS_MESSAGES = """
([msgSel, roleAttr, textSel]) => {
  const nodes = Array.from(document.querySelectorAll(msgSel));
  return nodes.map((el, i) => {
    const roleRaw = (roleAttr && el.getAttribute(roleAttr)) || el.className || '';
    const textEl = textSel ? el.querySelector(textSel) : null;
    return { index: i, roleRaw: String(roleRaw), text: ((textEl || el).innerText || '').trim() };
  });
}
"""


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("需要 playwright：pip install playwright && playwright install chromium") from exc
    return sync_playwright


def _role_from(raw: str) -> str:
    text = raw.lower()
    if any(k in text for k in ("assistant", "ai", "bot", "answer")):
        return "assistant"
    if any(k in text for k in ("user", "human", "question", "self")):
        return "user"
    return "assistant"


def harvest(
    product: str,
    data_root: str | Path,
    config_dir: str | None = None,
    headless: bool = False,
    limit: int | None = None,
    profile_dir: str | Path | None = None,
    on_progress: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> HarvestReport:
    started = time.time()
    cfg = load_product_config(product, config_dir)
    web = cfg.get("web") or {}
    ui = cfg.get("ui") or {}
    origin = str(web.get("origin") or "")
    if not origin:
        raise RuntimeError(f"{product}: 配置缺少 web.origin，无法走 L3")

    layout = DataLayout(data_root).ensure()
    profile_dir = Path(profile_dir) if profile_dir else layout.cache / f"pw-{product}"
    profile_dir.mkdir(parents=True, exist_ok=True)

    sync_playwright = _require_playwright()
    p = sync_playwright().start()
    context = p.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=headless,
        viewport={"width": 1440, "height": 900},
    )
    report = HarvestReport(product=product, method="ui")
    try:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(str(web.get("login_url") or origin), wait_until="domcontentloaded", timeout=60000)
        if on_progress:
            on_progress("请在浏览器里完成登录；登录后保持窗口，等待列表加载…")
        page.wait_for_timeout(8000)

        item_sel = ui.get("conversation_item") or "a[href*='chat'], [class*=conversation]"
        scroll_sel = ui.get("scroll_container") or ""
        msg_sel = ui.get("message_item") or "[class*=message]"
        role_attr = ui.get("role_attr") or "data-role"
        text_sel = ui.get("text_selector") or ""

        rows: dict[str, dict[str, Any]] = {}
        stale = 0
        while stale < 3:
            if stop_event is not None and stop_event.is_set():
                break
            snapshot = page.evaluate(_JS_LIST, [item_sel, scroll_sel])
            before = len(rows)
            for row in snapshot.get("rows") or []:
                key = row.get("id") or row.get("href") or row.get("title")
                if key and key not in rows:
                    rows[key] = row
            if len(rows) == before:
                stale += 1
            else:
                stale = 0
            moved = page.evaluate(_JS_SCROLL, [scroll_sel, 600])
            page.wait_for_timeout(900)
            if not moved:
                break

        if on_progress:
            on_progress(f"列表共发现 {len(rows)} 条，开始逐条打开")
        targets = list(rows.values())
        if limit:
            targets = targets[:limit]

        writer = StageWriter(layout.staging, product)
        for index, row in enumerate(targets):
            if stop_event is not None and stop_event.is_set():
                break
            try:
                _open_conversation(page, row, origin)
                messages = _read_messages(page, msg_sel, role_attr, text_sel, ui)
            except Exception as exc:  # 单条失败不影响整体
                report.gaps.append(f"{row.get('title')}: {exc}")
                continue
            if not messages:
                continue
            conv_id = row.get("id") or "ui-" + content_hash(row.get("title"), row.get("href"))[:12]
            recs = []
            for seq, msg in enumerate(messages):
                text = msg["text"].strip()
                if not text:
                    continue
                recs.append(
                    {
                        "schema_version": "1.0",
                        "source": f"{product}_pc",
                        "conv_id": conv_id,
                        "msg_id": "ui-" + content_hash(conv_id, seq, text)[:16],
                        "parent_id": None,
                        "role": _role_from(msg["roleRaw"]),
                        "content_type": "text",
                        "content": text,
                        "content_md": "",
                        "ts": None,
                        "seq": seq,
                        "refs": [],
                        "attachments": [],
                        "edited": False,
                        "collect_method": "ui",
                        "raw": {"roleRaw": msg["roleRaw"]},
                    }
                )
            if not recs:
                continue
            writer.write_messages(conv_id, recs)
            writer.write_conversation(
                {
                    "schema_version": "1.0",
                    "source": f"{product}_pc",
                    "conv_id": conv_id,
                    "title": row.get("title") or "未命名会话",
                    "created_at": None,
                    "updated_at": None,
                    "message_count": len(recs),
                    "model": None,
                    "is_deleted": False,
                    "collect_method": "ui",
                    "collect_at": int(time.time()),
                }
            )
            report.messages += len(recs)
            report.conversations += 1
            if on_progress and index % 10 == 0:
                on_progress(f"进度 {index + 1}/{len(targets)}，已采 {report.messages} 条消息")
        writer.compact()
        if stop_event is not None and stop_event.is_set():
            report.finished = False
            report.notes.append("用户已停止采集，已保留已落盘的部分会话")
        else:
            report.finished = True
    finally:
        try:
            context.close()
        finally:
            p.stop()
    report.duration = round(time.time() - started, 2)
    return report


def _open_conversation(page, row: dict[str, Any], origin: str) -> None:
    href = row.get("href") or ""
    if href:
        url = href if href.startswith("http") else origin.rstrip("/") + "/" + href.lstrip("/")
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
    else:
        page.get_by_text(str(row.get("title") or ""), exact=False).first.click(timeout=15000)
    page.wait_for_timeout(2500)


def _read_messages(page, msg_sel: str, role_attr: str, text_sel: str, ui: dict[str, Any]) -> list[dict[str, Any]]:
    loading = ui.get("loading_selector")
    expand = ui.get("expand_selector")
    # 等流式输出结束：连续两次快照一致
    last = None
    for _ in range(30):
        snapshot = page.evaluate(_JS_MESSAGES, [msg_sel, role_attr, text_sel])
        if snapshot == last:
            break
        last = snapshot
        page.wait_for_timeout(1000)
    if loading:
        try:
            page.wait_for_selector(loading, state="detached", timeout=5000)
        except Exception:
            pass
    if expand:
        try:
            for button in page.query_selector_all(expand):
                button.click(timeout=1000)
        except Exception:
            pass
        page.wait_for_timeout(800)
        last = page.evaluate(_JS_MESSAGES, [msg_sel, role_attr, text_sel])
    return last or []
