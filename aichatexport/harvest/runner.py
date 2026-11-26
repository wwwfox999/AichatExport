"""采集执行器：列表分页 + 详情分页 + 断点 + 去重 + 原始落盘 + 限速退避。

方案书里的 paged_harvest / replay_harvest 只是示意，缺三样东西：
 1. 分页终止条件不完整（has_more 缺失、游标不前进、服务端封顶）
 2. 详情消息没有跨页去重，也没有 seq 排序
 3. 没有状态机，400 之后既不能续跑也不会落盘

这里把这三件事补齐。传输层（CDP / requests / 本地缓存）通过 Transport 注入。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol

from ..config import COLLECT_PRIORITY, DataLayout
from .adapters.base import Adapter, DetailPage, PageResult, load_json
from .ratelimit import Backoff, RateLimiter, StopHarvest
from .sink import RawStore, StageWriter, content_hash
from .state import HarvestState


class HarvestError(RuntimeError):
    pass


class HarvestStopped(HarvestError):
    """用户主动停止采集：落盘已完成的部分数据后中止，不视为失败。"""


class AuthExpired(HarvestError):
    pass


class EndpointChanged(HarvestError):
    pass


@dataclass
class Response:
    status: int
    text: str = ""
    payload: Any = None
    url: str = ""

    def json(self) -> Any:
        if self.payload is not None:
            return self.payload
        self.payload = load_json(self.text)
        return self.payload


class Transport(Protocol):
    name: str

    def request(self, method: str, url: str, params: dict[str, Any] | None = None, body: Any = None) -> Response: ...

    def close(self) -> None: ...


@dataclass
class HarvestReport:
    product: str
    method: str
    conversations: int = 0
    messages: int = 0
    attachments: int = 0
    reported_total: int | None = None
    gaps: list[str] = field(default_factory=list)
    list_variants_done: list[str] = field(default_factory=list)
    finished: bool = False
    duration: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()

    @property
    def coverage(self) -> float | None:
        if not self.reported_total:
            return None
        return min(1.0, self.conversations / self.reported_total)


class HarvestRunner:
    def __init__(
        self,
        adapter: Adapter,
        transport: Transport,
        layout: DataLayout,
        state: HarvestState | None = None,
        limiter: RateLimiter | None = None,
        detail_limiter: RateLimiter | None = None,
        max_pages: int = 500,
        max_detail_pages: int = 400,
        resume: bool = True,
        stop_event: threading.Event | None = None,
    ):
        self.adapter = adapter
        self.transport = transport
        self.layout = layout
        self.state = state or HarvestState(layout.product_state(adapter.product))
        self.sink = StageWriter(layout.staging, adapter.product)
        self.raw = RawStore(layout.raw / adapter.product)
        self.limiter = limiter or RateLimiter(1.0)
        self.detail_limiter = detail_limiter or RateLimiter(1.2)
        self.backoff = Backoff()
        self.max_pages = max_pages
        self.max_detail_pages = max_detail_pages
        self.resume = resume
        self.stop_event = stop_event

    def _stop_check(self) -> None:
        """循环边界检查：用户点击停止时抛出，由 run() 落盘后返回。"""
        if self.stop_event is not None and self.stop_event.is_set():
            raise HarvestStopped("用户已停止采集")

    # ------------------------------------------------------------------ http
    def _request(self, url: str, method: str = "GET", body: Any = None) -> Response:
        self.limiter.wait()
        attempts = 0
        while True:
            attempts += 1
            try:
                resp = self.transport.request(method, url, body=body)
            except Exception as exc:  # 传输层异常（页面关闭、连接重置）
                if attempts >= 3:
                    raise HarvestError(f"请求失败 {url}: {exc}") from exc
                self.backoff.wait()
                continue

            if resp.status == 200:
                self.backoff.reset()
                return resp
            if resp.status in (401,):
                raise AuthExpired(f"401 登录态失效: {url}（重取 cookie 后重跑，断点已保存）")
            if resp.status == 404:
                raise EndpointChanged(f"404 接口不存在: {url}（客户端升级了，重新 sniff 并更新配置）")
            if resp.status == 429:
                self.backoff.wait()
                if attempts >= 4:
                    raise StopHarvest(f"429 持续限流: {url}")
                continue
            if resp.status in (403, 412):
                text = (resp.text or "")[:300]
                if any(k in text for k in ("频繁", "risk", "风控", "验证", "captcha")):
                    self.backoff.wait()
                    if attempts >= 4:
                        raise StopHarvest(f"触发风控，已停机: {url} {text}")
                    continue
                raise AuthExpired(f"{resp.status} 疑似签名/鉴权失败: {url} {text}")
            if 500 <= resp.status < 600:
                self.backoff.wait()
                if attempts >= 4:
                    raise HarvestError(f"{resp.status} 服务端错误: {url}")
                continue
            raise HarvestError(f"HTTP {resp.status}: {url} {(resp.text or '')[:200]}")

    # ------------------------------------------------------------------ list
    def run(
        self,
        max_conversations: int | None = None,
        variants: Iterable[str] = (),
    ) -> HarvestReport:
        started = time.time()
        report = HarvestReport(product=self.adapter.product, method=self.transport.name)
        conversations: list[dict[str, Any]] = []
        try:
            conversations = self._collect_conversations(max_conversations, report)

            # 方案书 3.7 手段 3：列表变体的分页池可能不同，合并提高覆盖率
            for variant in variants:
                self._stop_check()
                if variant in self.state.finished_lists:
                    continue
                try:
                    extra = self._collect_conversations(
                        max_conversations, report, path=variant, existing=conversations
                    )
                except HarvestError as exc:
                    report.notes.append(f"列表变体 {variant} 失败: {exc}")
                    continue
                conversations = extra
                self.state.finished_lists.append(variant)
                report.list_variants_done.append(variant)
                self.state.save()

            done = self.state.done_set
            for conv in conversations:
                self._stop_check()
                conv_id = conv["conv_id"]
                if conv_id in done:
                    continue
                try:
                    msgs, atts = self._collect_detail(conv)
                except (AuthExpired, StopHarvest):
                    self.state.save()
                    raise
                except HarvestError as exc:
                    report.gaps.append(f"{conv_id}: {exc}")
                    self.state.save()
                    continue

                for msg in msgs:
                    self.sink.write_messages(conv_id, [msg])
                if atts:
                    self.sink.write_attachments(conv_id, atts)
                recorded = dict(conv)
                recorded["message_count"] = max(int(conv.get("message_count") or 0), len(msgs))
                self.sink.write_conversation(recorded)
                self.state.totals[conv_id] = len(msgs)
                self.state.mark_done(conv_id)
                report.messages += len(msgs)
                report.attachments += len(atts)

                expected = conv.get("message_count")
                if expected and len(msgs) < int(expected):
                    report.gaps.append(f"{conv_id}: 期望 {expected} 条，实收 {len(msgs)} 条")

            self.state.save()
            self.sink.compact()
            report.conversations = len({c["conv_id"] for c in conversations})
            report.duration = round(time.time() - started, 2)
            report.finished = bool(conversations)
            return report
        except HarvestStopped:
            # 用户停止：把已采集的会话落盘并保留断点，下次可继续补全
            self.state.save()
            self.sink.compact()
            done = self.state.done_set
            report.conversations = sum(1 for c in conversations if c["conv_id"] in done)
            report.duration = round(time.time() - started, 2)
            report.finished = False
            report.notes.append("用户已停止采集，已保留已落盘的部分会话（重新采集可从断点继续补全）")
            return report

    def _collect_conversations(
        self,
        max_conversations: int | None,
        report: HarvestReport,
        path: str | None = None,
        existing: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {c["conv_id"]: c for c in (existing or [])}
        cursor = self.state.list_cursor if (self.resume and not path) else None
        page_index = 0
        limit = int(getattr(self.adapter, "page_size", 30))

        while page_index < self.max_pages:
            self._stop_check()
            url = self.adapter.list_url(cursor, limit, path)
            resp = self._request(url)
            payload = resp.json()
            self.raw.save(
                "list",
                f"page-{page_index:06d}" if not path else f"{path.strip('/').replace('/', '_')}-page-{page_index:06d}",
                {"url": url, "status": resp.status, "cursor": cursor},
                payload if payload is not None else resp.text,
            )
            page: PageResult = self.adapter.parse_list(payload, limit)
            if page.total and report.reported_total is None:
                report.reported_total = page.total
            if not page.items:
                break

            fresh = 0
            for item in page.items:
                record = self.adapter.conversation_record(item)
                if record["conv_id"] not in seen:
                    seen[record["conv_id"]] = record
                    fresh += 1
            self.state.touch()

            page_index += 1
            if max_conversations and len(seen) >= max_conversations:
                break
            if page.has_more is False:
                break

            next_cursor = page.next_cursor
            if next_cursor is None:
                if str(getattr(self.adapter, "list_spec", {}).get("pagination", "cursor")) == "offset":
                    next_cursor = (int(cursor or 0)) + len(page.items)
                else:
                    break
            if str(next_cursor) == str(cursor):
                report.notes.append(f"列表游标未前进（{cursor}），已停止，请检查 params 名")
                break
            if fresh == 0 and page.has_more is not True:
                break
            cursor = next_cursor
            if not path:
                self.state.list_cursor = cursor

        if not path:
            self.state.list_cursor = cursor
        return list(seen.values())

    # ---------------------------------------------------------------- detail
    def _collect_detail(self, conv: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        conv_id = conv["conv_id"]
        limit = int(getattr(self.adapter, "detail_spec", {}).get("page_size") or getattr(self.adapter, "page_size", 30))
        offset = self.state.partial.get(conv_id, 0) if self.resume else 0
        raw_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        reported_total = None
        pages = 0

        while pages < self.max_detail_pages:
            self._stop_check()
            self.detail_limiter.wait()
            url = self.adapter.detail_url(conv_id, offset, limit)
            resp = self._request(url)
            payload = resp.json()
            self.raw.save(
                "detail",
                f"{conv_id}__offset-{offset:06d}",
                {"url": url, "status": resp.status, "offset": offset, "limit": limit},
                payload if payload is not None else resp.text,
            )
            page: DetailPage = self.adapter.parse_detail(payload, limit)
            if page.total and reported_total is None:
                reported_total = page.total
            if not page.messages:
                break

            for item in page.messages:
                item_id = str(
                    item.get("msg_id")
                    or item.get("id")
                    or item.get("message_id")
                    or content_hash(json.dumps(item, ensure_ascii=False, sort_keys=True))[:16]
                )
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                raw_items.append(item)

            pages += 1
            offset += len(page.messages)
            self.state.mark_partial(conv_id, offset)

            if page.has_more is False:
                break
            if page.has_more is None and len(page.messages) < limit:
                break
            if reported_total is not None and offset >= reported_total:
                break
            if len(raw_items) >= (conv.get("message_count") or 0) > 0 and page.has_more is not True:
                break

        if str(getattr(self.adapter, "detail_sort", "asc")).lower() == "desc":
            raw_items.reverse()

        messages: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []
        for seq, item in enumerate(raw_items):
            record = self.adapter.message_record(item, conv_id, seq)
            messages.append(record)
            attachments.extend(self.adapter.attachments_from(item, conv_id, record["msg_id"]))
        return messages, attachments


def merge_priority(method: str) -> int:
    return COLLECT_PRIORITY.get(method, 0)
