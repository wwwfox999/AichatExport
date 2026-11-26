"""ima 在线采集（Web 会话 + 页面内 fetch）。

ima 桌面端（Chromium 150）不接受 `--remote-debugging-port`，CDP 拿不到；
但它的网页版与桌面端共用 `ima.qq.com` 的接口和登录态，且接口只需要
`x-ima-cookie` / `x-ima-bkn` 两个头，没有逐请求签名。

做法：
 1. 用 Playwright 持久化 profile 打开 https://ima.qq.com；
 2. 监听页面自己发出的 `/cgi-bin/` 请求，克隆它的 `x-ima-cookie` 头；
 3. 在页面上下文里用 fetch 调用 history / get_session / get_message 分页；
 4. 只取 user / assistant 正文，其它字段留在 raw。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import DataLayout, load_product_config
from .adapters.base import normalize_ts
from .runner import HarvestReport, HarvestStopped
from .sink import StageWriter, content_hash

_DROP_HEADERS = {
    ":authority", ":method", ":path", ":scheme", "host", "cookie", "content-length",
    "connection", "accept-encoding", "transfer-encoding", "priority",
    "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest", "sec-fetch-user",
}

_JS_FETCH = """
async ([url, body, headers]) => {
  const h = {...(headers || {}), 'content-type': 'application/json'};
  try {
    const r = await fetch(url, {
      method: 'POST', credentials: 'include', headers: h,
      body: JSON.stringify(body || {}),
    });
    return {status: r.status, text: await r.text()};
  } catch (e) {
    return {status: 0, text: String(e)};
  }
}
"""


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise RuntimeError("ima 在线采集需要 playwright：pip install playwright") from exc
    return sync_playwright


def _clean_headers(raw: dict[str, str]) -> dict[str, str]:
    return {
        k: v for k, v in (raw or {}).items()
        if k.lower() not in _DROP_HEADERS and not k.startswith(":")
    }


class _Page:
    def __init__(self, page):
        self.page = page

    def post(self, path: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        payload = self.page.evaluate(_JS_FETCH, [path, body, headers])
        text = payload.get("text") or ""
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise RuntimeError(f"ima 接口返回非 JSON: {text[:200]}")
        if not isinstance(data, dict):
            raise RuntimeError(f"ima 接口返回异常: {text[:200]}")
        return data


def _wait_for_headers(
    page, timeout: int, say: Callable[[str], None], stop_event: threading.Event | None = None
) -> dict[str, str]:
    captured: dict[str, str] = {}

    def on_request(req):
        try:
            url = req.url or ""
            if "/cgi-bin/" not in url:
                return
            raw = dict(req.all_headers() or {})
            cookie = next((v for k, v in raw.items() if k.lower() == "x-ima-cookie"), "")
            # 只认带 IMA-TOKEN 的已登录请求；登录前的请求也会带 x-ima-cookie，但换不出数据
            if "IMA-TOKEN=" not in cookie or captured:
                return
            captured.update(_clean_headers(raw))
            say(f"已捕获 ima 会话请求: {url.split('?')[0].rsplit('/', 1)[-1]}")
        except Exception:
            return

    page.on("request", on_request)
    deadline = time.time() + timeout
    try:
        last_note = 0
        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                raise HarvestStopped("用户已停止采集（等待登录已取消）")
            if captured:
                return captured
            page.wait_for_timeout(1000)
            left = int(deadline - time.time())
            if left % 15 == 0 and left != last_note:
                last_note = left
                say(f"等待 ima 登录/会话请求，剩余 {left}s（请在打开的窗口里完成登录）")
    finally:
        try:
            page.remove_listener("request", on_request)
        except Exception:
            pass
    raise RuntimeError("没有捕获到 ima 的 x-ima-cookie 请求；请在打开的窗口里登录后重试")


def _history_pages(
    api: _Page,
    headers: dict[str, str],
    cfg: dict[str, Any],
    say: Callable[[str], None],
    stop_event: threading.Event | None = None,
):
    ws = cfg.get("web_session") or {}
    cursor = ""
    limit = int(ws.get("history_limit") or 20)
    flt = int(ws.get("history_filter") or 3)
    page_index = 0
    seen_cursors: set[str] = set()
    while page_index < 200:
        if stop_event is not None and stop_event.is_set():
            return
        body = {
            "limit": limit,
            "filter": flt,
            "cursor": cursor,
            "conditions": [{"type": 1, "relate_type_condition": {"not": False, "relate_types": []}}],
        }
        data = api.post("/cgi-bin/history/get_history_list", body, headers)
        if data.get("code") != 0:
            raise RuntimeError(f"ima 历史列表失败: code={data.get('code')} msg={data.get('msg')}")
        items = data.get("histories") or []
        for item in items:
            session = item.get("ai_session") or {}
            if session.get("id"):
                yield session
        page_index += 1
        say(f"ima 历史列表第 {page_index} 页，累计 {page_index * limit} 条上限")
        if data.get("is_end") is True:
            break
        cursor = str(data.get("next_cursor") or "")
        if not cursor or cursor in seen_cursors:
            break
        seen_cursors.add(cursor)


def _collect_messages(
    api: _Page,
    session_id: str,
    cfg: dict[str, Any],
    headers: dict[str, str],
    stop_event: threading.Event | None = None,
):
    ws = cfg.get("web_session") or {}
    msgs_limit = int(ws.get("msgs_limit") or 20)
    data = api.post(
        "/cgi-bin/session_logic/get_session",
        {"session_id": session_id, "msgs_limit": msgs_limit},
        headers,
    )
    if data.get("code") != 0:
        raise RuntimeError(f"get_session 失败: code={data.get('code')} msg={data.get('msg')}")
    session = data.get("session") or {}
    raw_msgs: list[dict[str, Any]] = list(session.get("msgs") or [])
    is_end = bool(session.get("is_msgs_end"))
    last_ts = int(session.get("get_msgs_last_ts") or 0)
    pages = 0
    while not is_end and pages < 200:
        if stop_event is not None and stop_event.is_set():
            break
        page_size = int(ws.get("message_limit") or 100)
        older = api.post(
            "/cgi-bin/session_logic/get_message",
            {"session_id": session_id, "limit": page_size, "last_ts": last_ts},
            headers,
        )
        if older.get("code") != 0:
            break
        batch = older.get("msgs") or []
        if not batch:
            break
        raw_msgs = list(batch) + raw_msgs
        pages += 1
        is_end = bool(older.get("is_end"))
        next_ts = int(older.get("last_ts") or 0)
        if not next_ts or next_ts == last_ts:
            break
        last_ts = next_ts
    return session, raw_msgs


def _answer_text(raw: Any) -> str:
    """format_answer.answer 是 JSON 字符串（{"Text": "..."}），需要再解一层。"""
    text = str(raw or "").strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(obj, dict):
            for key in ("Text", "text", "answer", "content"):
                value = obj.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return text


def _msg_text(item: dict[str, Any]) -> tuple[str, str, str, int | None]:
    qa = item.get("qa_msg") or {}
    question = qa.get("question") or {}
    answer = qa.get("format_answer") or {}
    q_text = str(question.get("text") or question.get("processed_text") or "").strip()
    a_text = _answer_text(answer.get("answer"))
    seq_id = str(qa.get("msg_seq_id") or "")
    ts = normalize_ts(qa.get("create_ts") or item.get("create_ts"))
    if not seq_id:
        seq_id = content_hash(q_text, a_text, ts)[:16]
    return q_text, a_text, seq_id, ts


def harvest(
    product: str,
    data_root: str | Path,
    config_dir: str | None = None,
    limit: int | None = None,
    on_progress: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> HarvestReport:
    started = time.time()
    say = on_progress or (lambda _m: None)
    cfg = load_product_config(product, config_dir)
    ws = cfg.get("web_session") or {}
    layout = DataLayout(data_root).ensure()
    profile_dir = Path(ws.get("profile_dir") or (layout.cache / f"pw-{product}"))
    profile_dir.mkdir(parents=True, exist_ok=True)
    login_url = str(ws.get("login_url") or (cfg.get("web") or {}).get("login_url") or "https://ima.qq.com/")
    headless = bool(ws.get("headless", False))
    channel = str(ws.get("channel") or "msedge")

    sync_playwright = _require_playwright()
    p = sync_playwright().start()
    launch_args = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "viewport": {"width": 1440, "height": 900},
    }
    try:
        context = p.chromium.launch_persistent_context(channel=channel, **launch_args)
    except Exception:
        # 没有 Edge 时回退到 Playwright 自带 Chromium（需 playwright install chromium）
        if not channel:
            raise
        context = p.chromium.launch_persistent_context(**launch_args)
    report = HarvestReport(product=product, method="web")
    writer = StageWriter(layout.staging, product)
    try:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(login_url, wait_until="domcontentloaded", timeout=60000)
        headers = _wait_for_headers(page, 90, say, stop_event)
        say("已获取 ima 会话头，开始拉取历史列表")
        api = _Page(page)

        sessions = []
        for session in _history_pages(api, headers, cfg, say, stop_event):
            sessions.append(session)
            if stop_event is not None and stop_event.is_set():
                break
            if limit and len(sessions) >= limit:
                break

        for index, session in enumerate(sessions):
            if stop_event is not None and stop_event.is_set():
                break
            sid = str(session.get("id"))
            title = str(session.get("title") or "").strip()
            try:
                detail, raw_msgs = _collect_messages(api, sid, cfg, headers, stop_event)
            except Exception as exc:
                report.gaps.append(f"{sid}: {exc}")
                continue
            records: list[dict[str, Any]] = []
            for item in raw_msgs:
                q_text, a_text, seq_id, ts = _msg_text(item)
                if q_text:
                    records.append(_message(product, sid, f"{seq_id}-q", "user", q_text, ts, len(records), item))
                if a_text:
                    records.append(_message(product, sid, f"{seq_id}-a", "assistant", a_text, ts, len(records), item))
            if not records:
                continue
            if not title:
                first = next((m for m in records if m["role"] == "user"), records[0])
                title = first["content"].replace("\n", " ")[:40]
            writer.write_messages(sid, records)
            writer.write_conversation(
                {
                    "schema_version": "1.0",
                    "source": f"{product}_pc",
                    "conv_id": sid,
                    "title": title or "未命名会话",
                    "created_at": records[0].get("ts"),
                    "updated_at": records[-1].get("ts"),
                    "message_count": len(records),
                    "model": None,
                    "is_deleted": False,
                    "collect_method": "replay",
                    "collect_at": int(time.time()),
                    "raw": {"update_ts": session.get("update_ts"), "type": session.get("type")},
                }
            )
            report.messages += len(records)
            report.conversations += 1
            if index % 5 == 0:
                say(f"ima 进度 {index + 1}/{len(sessions)}，已采 {report.messages} 条消息")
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
        "raw": {"msg_type": raw.get("type"), "msg_seq_id": msg_id},
    }
