"""千问（Qwen）在线采集：网页会话 + 页面内接口。

千问网页版的会话列表接口可直接调用；消息列表接口带动态签名，硬算不稳定。
因此这里复用页面自身：逐个打开 `/chat/<id>`，让页面自己发请求，捕获
`/api/v1/session/msg/list` 的响应，再归一化。

登录：使用 Playwright 持久化 profile（默认 data/cache/pw-qwen，系统 Edge）。
首次需要人工登录一次（短信/扫码），之后复用登录态。
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..config import DataLayout, load_product_config
from .adapters.base import normalize_ts
from .runner import HarvestReport
from .sink import StageWriter, content_hash

_DROP_HEADERS = {
    ":authority", ":method", ":path", ":scheme", "host", "cookie", "content-length",
    "connection", "accept-encoding", "transfer-encoding", "priority",
    "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest", "sec-fetch-user",
}

_JS_LIST = """
async ([url, headers, body]) => {
  try {
    const r = await fetch(url, {method:'POST', credentials:'include',
      headers:{...headers, 'content-type':'application/json'}, body: JSON.stringify(body)});
    return await r.text();
  } catch (e) { return JSON.stringify({error:String(e)}); }
}
"""


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("千问在线采集需要 playwright：pip install playwright") from exc
    return sync_playwright


def _clean_headers(raw: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in (raw or {}).items() if k.lower() not in _DROP_HEADERS and not k.startswith(":")}


def _list_pages(
    page,
    url: str,
    headers: dict[str, str],
    limit: int,
    say: Callable[[str], None],
    stop_event: threading.Event | None = None,
):
    next_token = ""
    page_no = 0
    seen_ids: set[str] = set()
    seen_tokens: set[str] = set()
    while page_no < 100:
        if stop_event is not None and stop_event.is_set():
            return
        body = {"limit": limit, "next_token": next_token, "sort_field": "modifiedTime", "need_filter_tag": True}
        text = page.evaluate(_JS_LIST, [url, headers, body])
        try:
            data = json.loads(text or "{}")
        except json.JSONDecodeError:
            raise RuntimeError(f"千问会话列表返回非 JSON: {text[:200]}")
        if data.get("code") != 0:
            raise RuntimeError(f"千问会话列表失败: code={data.get('code')} msg={data.get('msg')}")
        payload = data.get("data") or {}
        items = payload.get("list") or []
        for item in items:
            sid = str(item.get("session_id") or "")
            if sid and sid not in seen_ids:
                seen_ids.add(sid)
                yield item
        page_no += 1
        say(f"千问会话列表第 {page_no} 页，累计 {len(seen_ids)} 个")
        next_token = str(payload.get("next_token") or "")
        if not next_token or next_token in seen_tokens:
            break
        seen_tokens.add(next_token)


def _text_from_messages(messages: list[dict[str, Any]], prefer: tuple[str, ...]) -> str:
    groups: dict[str, list[str]] = {}
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        mime = str(msg.get("mime_type") or "").lower()
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            groups.setdefault(mime, []).append(content.strip())
    for mime in prefer:
        if groups.get(mime):
            return "\n\n".join(dict.fromkeys(groups[mime]))
    for mime, parts in groups.items():
        if mime.startswith("text/"):
            return "\n\n".join(dict.fromkeys(parts))
    return ""


def _record_text(record: dict[str, Any]) -> tuple[str, str]:
    user = _text_from_messages(record.get("request_messages") or [], ("text/plain",))
    answer = _text_from_messages(
        record.get("response_messages") or [],
        ("text/markdown", "text/plain", "multi_load/iframe"),
    )
    return user, answer


def _collect_records(
    page,
    session_id: str,
    max_scrolls: int,
    say: Callable[[str], None],
    stop_event: threading.Event | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    payloads: list[str] = []

    def on_response(resp):
        try:
            if "/api/v1/session/msg/list" in (resp.url or ""):
                body = resp.text() or ""
                if body:
                    payloads.append(body)
        except Exception:
            return

    page.on("response", on_response)
    try:
        page.goto(f"https://www.qianwen.com/chat/{session_id}", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        records: dict[tuple[str, str], dict[str, Any]] = {}

        def merge():
            for body in payloads:
                try:
                    data = json.loads(body)
                except json.JSONDecodeError:
                    continue
                payload = data.get("data") or {}
                for rec in payload.get("list") or payload.get("record_list") or []:
                    key = (str(rec.get("req_id") or ""), str(rec.get("pos") or ""))
                    if key[0]:
                        records[key] = rec
            return records

        merge()
        last_count = len(records)
        for i in range(max_scrolls):
            if stop_event is not None and stop_event.is_set():
                break
            try:
                page.mouse.wheel(0, -3000)
            except Exception:
                pass
            page.wait_for_timeout(3500)
            merge()
            if len(records) == last_count:
                # 再滚一次仍无新增就停，避免在短会话里空转
                if i > 0:
                    break
            last_count = len(records)
        say(f"会话 {session_id[:8]} 采集到 {len(records)} 轮问答")
        return records
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass


def harvest(
    product: str,
    data_root: str | Path,
    config_dir: str | None = None,
    limit: int | None = None,
    on_progress: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
    cdp_url: str | None = None,
) -> HarvestReport:
    started = time.time()
    say = on_progress or (lambda _m: None)
    cfg = load_product_config(product, config_dir)
    ws = cfg.get("web_session") or {}
    layout = DataLayout(data_root).ensure()
    profile_dir = Path(ws.get("profile_dir") or (layout.cache / f"pw-{product}"))
    profile_dir.mkdir(parents=True, exist_ok=True)
    login_url = str(ws.get("login_url") or (cfg.get("web") or {}).get("login_url") or "https://www.qianwen.com/qianwen/")
    headless = bool(ws.get("headless", False))
    channel = str(ws.get("channel") or "msedge")
    list_path = str(ws.get("list_path") or "/api/v2/session/page/list")
    limit_per_page = int(ws.get("history_limit") or 50)
    max_scrolls = int(ws.get("max_scrolls") or 6)

    sync_playwright = _require_playwright()
    p = sync_playwright().start()
    args = {"user_data_dir": str(profile_dir), "headless": headless,
            "viewport": {"width": 1440, "height": 900}}
    # CDP 模式：连接正在运行的千问桌面端（Chromium 内核），复用同套会话解析，
    # 不需要另开浏览器、也不用重新登录网页版。注意不能关闭用户的客户端。
    if cdp_url:
        browser = p.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        say(f"通过 CDP 连接千问桌面端：{cdp_url}")
    else:
        try:
            context = p.chromium.launch_persistent_context(channel=channel, **args)
        except Exception:
            context = p.chromium.launch_persistent_context(**args)

    report = HarvestReport(product=product, method="cdp" if cdp_url else "web")
    writer = StageWriter(layout.staging, product)
    try:
        if cdp_url:
            page = next((pg for pg in context.pages if "qianwen.com" in (pg.url or "")), None)
            if page is None:
                page = context.pages[0] if context.pages else context.new_page()
        else:
            page = context.pages[0] if context.pages else context.new_page()
        captured: dict[str, Any] = {}

        def on_request(req):
            try:
                url = req.url or ""
                if list_path in url:
                    captured["url"] = url
                    captured["headers"] = _clean_headers(dict(req.all_headers() or {}))
            except Exception:
                return

        page.on("request", on_request)
        page.goto(login_url, wait_until="domcontentloaded", timeout=60000)

        deadline = time.time() + float(ws.get("login_timeout") or 240)
        sessions: list[dict[str, Any]] = []
        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                break
            page.wait_for_timeout(2500)
            if not captured:
                continue
            try:
                sessions = list(
                    _list_pages(page, captured["url"], captured["headers"], limit_per_page, say, stop_event)
                )
            except Exception as exc:
                say(f"等待登录：{exc}")
                continue
            if sessions:
                break
            if int(time.time()) % 15 < 3:
                say("等待千问登录（请在打开的窗口完成登录）")

        report.notes.append(f"会话数: {len(sessions)}")
        if limit:
            sessions = sessions[:limit]

        for index, session in enumerate(sessions):
            if stop_event is not None and stop_event.is_set():
                break
            sid = str(session.get("session_id") or "")
            title = str(session.get("title") or "").strip()
            if not sid:
                continue
            try:
                records = _collect_records(page, sid, max_scrolls, say, stop_event)
            except Exception as exc:
                report.gaps.append(f"{sid}: {exc}")
                continue
            messages: list[dict[str, Any]] = []
            for (req_id, pos), record in sorted(records.items(), key=lambda kv: normalize_ts(kv[1].get("created_at")) or 0):
                user, answer = _record_text(record)
                ts = normalize_ts(record.get("created_at") or record.get("request_timestamp"))
                if user:
                    messages.append(_message(product, sid, f"{req_id}-q", "user", user, ts, len(messages), record))
                if answer:
                    messages.append(_message(product, sid, f"{req_id}-a", "assistant", answer, ts, len(messages), record))
            if not messages:
                continue
            if not title:
                first = next((m for m in messages if m["role"] == "user"), messages[0])
                title = first["content"].replace("\n", " ")[:40]
            writer.write_messages(sid, messages)
            writer.write_conversation(
                {
                    "schema_version": "1.0",
                    "source": f"{product}_pc",
                    "conv_id": sid,
                    "title": title or "未命名会话",
                    "created_at": normalize_ts(session.get("created_at")),
                    "updated_at": normalize_ts(session.get("updated_at")),
                    "message_count": len(messages),
                    "model": None,
                    "is_deleted": False,
                    "collect_method": "cdp" if cdp_url else "replay",
                    "collect_at": int(time.time()),
                    "raw": {"qwen_session_type": session.get("qwen_session_type")},
                }
            )
            report.messages += len(messages)
            report.conversations += 1
            if index % 5 == 0:
                say(f"千问进度 {index + 1}/{len(sessions)}，已采 {report.messages} 条消息")
        writer.compact()
        if stop_event is not None and stop_event.is_set():
            report.finished = False
            report.notes.append("用户已停止采集，已保留已落盘的部分会话")
        else:
            report.finished = True
    finally:
        try:
            if not cdp_url:
                context.close()
            # CDP 模式只断开连接，保留用户的千问客户端
        finally:
            p.stop()
    report.duration = round(time.time() - started, 2)
    return report


def _message(product: str, conv_id: str, msg_id: str, role: str, text: str, ts: int | None, seq: int, raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "source": f"{product}_pc",
        "conv_id": conv_id,
        "msg_id": msg_id,
        "parent_id": None,
        "role": role,
        "content_type": "markdown",
        "content": text,
        "content_md": text,
        "ts": ts,
        "seq": seq,
        "refs": [],
        "attachments": [],
        "edited": False,
        "collect_method": "replay",
        "raw": {
            "model_name": raw.get("model_name"),
            "ai_tool_scene": raw.get("ai_tool_scene"),
            "pos": raw.get("pos"),
        },
    }
