"""L0：CDP 页面内请求（方案书 3.3）。

方案书的关键判断有一处错误：**页面内 fetch 并不会自动带业务签名**。
浏览器的 fetch 只会自动附加 cookie / UA / Referer 等标准头，而 a_bogus、msToken、
X-Bogus、x-request-id 这类头通常由应用的 axios/fetch 拦截器在 JS 里计算后写入。
裸 fetch 缺这些头，一样 403。

正确做法：先监听真实 XHR 请求，把它的完整请求头克隆成"请求模板"，
再用模板发后续分页请求。这样既不用逆向签名算法，也不用重复登录。

这也是本模块与方案书 3.3.3 的主要差异。
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import DataLayout, load_product_config
from .adapters import get_adapter
from .detect import ClientInfo, detect_product
from .runner import HarvestReport, HarvestRunner, Response, Transport
from .sink import write_json_atomic

# 这些头由浏览器/传输层生成，页面内 fetch 不允许手工覆盖，带着反而会报错
_DROP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "accept-encoding",
    "transfer-encoding",
    "cookie",
    "sec-fetch-site",
    "sec-fetch-mode",
    "sec-fetch-dest",
    "sec-fetch-user",
    "priority",
}

JS_FETCH = """
async ([url, method, headers, body]) => {
  const opt = { method: method || 'GET', credentials: 'include', headers: headers || {} };
  if (body !== null && body !== undefined && body !== '') {
    if (!opt.headers['content-type'] && !opt.headers['Content-Type']) {
      opt.headers['content-type'] = 'application/json';
    }
    opt.body = typeof body === 'string' ? body : JSON.stringify(body);
  }
  try {
    const r = await fetch(url, opt);
    const text = await r.text();
    return { status: r.status, text: text, url: r.url };
  } catch (e) {
    return { status: 0, text: String(e), url: url };
  }
}
"""


class CDPError(RuntimeError):
    pass


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise CDPError(
            "需要 playwright：pip install playwright\n"
            "（连接已有客户端不需要 playwright install chromium）"
        ) from exc
    return sync_playwright


@dataclass
class RequestTemplate:
    """从真实 XHR 克隆出来的请求头模板。"""

    url: str
    method: str
    headers: dict[str, str] = field(default_factory=dict)
    body: str | None = None

    @property
    def origin(self) -> str:
        match = re.match(r"^(https?://[^/]+)", self.url)
        return match.group(1) if match else ""

    @classmethod
    def from_capture(cls, url: str, method: str, headers: dict[str, str], body: str | None = None) -> "RequestTemplate":
        kept = {
            k: v
            for k, v in (headers or {}).items()
            if k.lower() not in _DROP_HEADERS and not k.startswith(":")
        }
        return cls(url=url, method=method, headers=kept, body=body)


@dataclass
class CapturedRequest:
    method: str
    url: str
    resource_type: str
    headers: dict[str, str]
    post_data: str | None
    status: int | None = None
    response_text: str | None = None
    content_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()

    @property
    def path(self) -> str:
        return re.sub(r"^https?://[^/]+", "", self.url)

    def yaml_hint(self) -> str:
        path = self.path.split("?")[0]
        return (
            "  # 由 sniff 自动生成，字段映射需要人工确认\n"
            f"  path: {path}\n"
            f"  method: {self.method}\n"
            f"  # 真实 query: {self.path.split('?', 1)[1] if '?' in self.path else ''}\n"
        )


def connect(port: int = 9222, product: str = "", timeout_ms: int = 15000):
    """连接已开启调试端口的客户端，返回 (playwright, browser, page)。"""
    sync_playwright = _require_playwright()
    p = sync_playwright().start()
    try:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=timeout_ms)
    except Exception as exc:
        p.stop()
        raise CDPError(
            f"连接 {port} 失败: {exc}\n"
            "1) 确认客户端用 --remote-debugging-port 启动\n"
            "2) curl http://127.0.0.1:%d/json/version 应返回 webSocketDebuggerUrl" % port
        ) from exc

    pages = []
    for ctx in browser.contexts:
        pages.extend(ctx.pages)
    if not pages:
        browser.close()
        p.stop()
        raise CDPError("CDP 没有可用页面，客户端可能还没打开聊天窗口")

    pattern = product.lower()
    page = None
    if pattern:
        page = next((pg for pg in pages if pattern in (pg.url or "").lower()), None)
    page = page or pages[0]
    return p, browser, page


def capture_templates(
    page,
    path_keywords: tuple[str, ...] = ("conversation", "session", "message", "chat"),
    wait_seconds: int = 60,
    min_templates: int = 1,
    on_progress: Callable[[str], None] | None = None,
) -> list[RequestTemplate]:
    """监听真实请求，采集可复用的请求头。

    使用方式：调用本函数后，人工在客户端里滚动列表 / 打开一个会话。
    """
    captured: dict[str, RequestTemplate] = {}
    seen: list[CapturedRequest] = []

    def on_request(req):
        try:
            if req.resource_type not in ("xhr", "fetch"):
                return
            url = req.url or ""
            if not any(k in url for k in path_keywords):
                return
            if "/api/" not in url:
                return
            headers = dict(req.headers or {})
            try:
                headers.update(req.all_headers() or {})
            except Exception:
                pass
            template = RequestTemplate.from_capture(url, req.method, headers, req.post_data)
            key = template.method + " " + re.sub(r"\?.*$", "", template.url)
            captured.setdefault(key, template)
            seen.append(
                CapturedRequest(
                    method=req.method,
                    url=url,
                    resource_type=req.resource_type,
                    headers=headers,
                    post_data=req.post_data,
                )
            )
        except Exception:
            return

    page.on("request", on_request)
    deadline = time.time() + wait_seconds
    try:
        while time.time() < deadline and len(captured) < max(min_templates, 2):
            page.wait_for_timeout(500)
            if on_progress and int(deadline - time.time()) % 10 == 0:
                on_progress(f"已捕获 {len(captured)} 个接口，剩余 {int(deadline - time.time())}s")
    finally:
        try:
            page.remove_listener("request", on_request)
        except Exception:
            pass
    return list(captured.values())


class CDPTransport:
    name = "cdp"

    def __init__(self, page, template: RequestTemplate, timeout_ms: int = 30000):
        self.page = page
        self.headers = dict(template.headers)
        self.timeout_ms = timeout_ms

    def request(self, method: str, url: str, params: dict[str, Any] | None = None, body: Any = None) -> Response:
        payload = self.page.evaluate(JS_FETCH, [url, method, self.headers, body])
        text = payload.get("text") or ""
        parsed = None
        try:
            parsed = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            parsed = None
        return Response(status=int(payload.get("status") or 0), text=text, payload=parsed, url=payload.get("url") or url)

    def close(self) -> None:
        return


def sniff(
    product: str,
    config_dir: str | None = None,
    port: int | None = None,
    wait_seconds: int = 90,
    out_path: str | Path | None = None,
) -> list[CapturedRequest]:
    """现场发现接口（方案书 3.3.4）。返回捕获到的请求并落盘。"""
    cfg = load_product_config(product, config_dir)
    info = detect_product(product, cfg, config_dir)
    port = int(port or info.cdp_port)
    keywords = ("conversation", "session", "message", "chat", "chatroom")

    p, browser, page = connect(port, product)
    records: dict[str, CapturedRequest] = {}

    def on_request(req):
        if req.resource_type not in ("xhr", "fetch"):
            return
        if not any(k in (req.url or "") for k in keywords):
            return
        if "/api/" not in (req.url or ""):
            return
        key = f"{req.method} {req.url.split('?')[0]}"
        if key in records:
            return
        headers = dict(req.headers or {})
        try:
            headers.update(req.all_headers() or {})
        except Exception:
            pass
        records[key] = CapturedRequest(
            method=req.method,
            url=req.url,
            resource_type=req.resource_type,
            headers=headers,
            post_data=req.post_data,
        )

    def on_response(resp):
        try:
            url = resp.url or ""
            key = f"{resp.request.method} {url.split('?')[0]}"
            rec = records.get(key)
            if rec is None:
                return
            rec.status = resp.status
            rec.content_type = (resp.headers or {}).get("content-type")
            if rec.response_text is None and "json" in str(rec.content_type):
                rec.response_text = (resp.text() or "")[:20000]
        except Exception:
            return

    page.on("request", on_request)
    page.on("response", on_response)
    try:
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            page.wait_for_timeout(500)
    finally:
        try:
            page.remove_listener("request", on_request)
            page.remove_listener("response", on_response)
            browser.close()
        finally:
            p.stop()

    result = list(records.values())
    if out_path:
        write_json_atomic(Path(out_path), [r.to_dict() for r in result])
    return result


def harvest(
    product: str,
    data_root: str | Path,
    config_dir: str | None = None,
    port: int | None = None,
    limit: int | None = None,
    capture_seconds: int = 45,
    resume: bool = True,
    on_progress: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> HarvestReport:
    """L0 全流程：连接 → 采集请求模板 → 分页采集 → 落盘。"""
    cfg = load_product_config(product, config_dir)
    adapter = get_adapter(product, cfg, config_dir)
    info: ClientInfo = detect_product(product, cfg, config_dir)
    port = int(port or info.cdp_port)

    p, browser, page = connect(port, product)
    try:
        templates = capture_templates(
            page,
            wait_seconds=capture_seconds,
            on_progress=on_progress,
        )
        if not templates:
            hint = "请在客户端里滚动会话列表、点开一个会话后重试。"
            if (cfg.get("api") or {}).get("cdp_supported") is False:
                hint = (
                    "该客户端无法通过 CDP 采集（ima 禁用了远程调试；"
                    "豆包的请求由 Electron 主进程代发，重放会返回 712010202 参数错误）。"
                    "请改用 cache 或 replay。"
                )
            raise CDPError("没有捕获到业务请求。" + hint)
        # 选中与配置 list.path 同源的模板，优先带签名头最全的那条
        target_path = str((cfg.get("api") or {}).get("list", {}).get("path") or "")
        template = max(
            templates,
            key=lambda t: (
                target_path and target_path in t.url,
                len(t.headers),
            ),
        )
        if on_progress:
            on_progress(f"使用请求模板: {template.method} {template.url.split('?')[0]}（{len(template.headers)} 个头）")

        transport = CDPTransport(page, template)
        runner = HarvestRunner(adapter, transport, DataLayout(data_root), resume=resume, stop_event=stop_event)
        runner.adapter.collect_method = "cdp"
        variants = [
            str(item.get("path"))
            for item in (cfg.get("api") or {}).get("list_variants") or []
            if isinstance(item, dict) and item.get("path")
        ]
        return runner.run(max_conversations=limit, variants=variants)
    finally:
        try:
            browser.close()
        finally:
            p.stop()
