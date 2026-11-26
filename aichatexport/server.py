"""本地 Web 控制台（纯标准库）。

    python -m aichatexport serve

只监听 127.0.0.1，提供：环境侦测、采集、归一化、构图、脑图、验收，
以及产物浏览。任务在后台线程里跑，页面轮询日志，不需要额外依赖。
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from .config import DataLayout, load_product_config
from .maintenance import CleanError, DataCleaner
from .ui.console import render_console

ACTIONS = {"detect", "launch", "collect", "harvest", "normalize", "knowledge", "mindmap", "verify", "export"}

_EXT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jsonl": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".mm": "application/xml; charset=utf-8",
    ".xmind": "application/octet-stream",
    ".sqlite": "application/octet-stream",
    ".cypher": "text/plain; charset=utf-8",
}


@dataclass
class Job:
    id: int
    action: str
    params: dict[str, Any] = field(default_factory=dict)
    status: str = "running"
    logs: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    result: Any = None
    error: str | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    stopped: bool = False
    history: list[str] | None = field(default=None, repr=False)

    def log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {message}"
        self.logs.append(line)
        if len(self.logs) > 400:
            del self.logs[: len(self.logs) - 400]
        # 跨任务保留日志：知识汇总等后续任务不会把归一化列出的话题列表冲掉
        if self.history is not None:
            self.history.append(line)
            if len(self.history) > 800:
                del self.history[: len(self.history) - 800]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": self.action,
            "status": self.status,
            "logs": self.logs,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration": round((self.finished_at or time.time()) - self.started_at, 2),
            "result": self.result,
            "error": self.error,
        }


class BusyError(RuntimeError):
    pass


class JobRunner:
    def __init__(self, data_root: str | Path, config_dir: str | None = None):
        self.root = Path(data_root).resolve()
        self.config_dir = config_dir
        self.cleaner = DataCleaner(self.root, config_dir)
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._history: list[str] = []
        self._counter = 0
        self._detect_cache: tuple[float, list[dict[str, Any]]] | None = None

    # ------------------------------------------------------------- public
    def current(self) -> Job | None:
        with self._lock:
            return self._job

    def start(self, action: str, params: dict[str, Any]) -> Job:
        if action not in ACTIONS:
            raise ValueError(f"未知操作: {action}")
        with self._lock:
            if self._job is not None and self._job.status == "running":
                raise BusyError("已有任务在运行")
            self._counter += 1
            job = Job(id=self._counter, action=action, params=params, history=self._history)
            self._job = job
        thread = threading.Thread(target=self._run, args=(job,), daemon=True)
        thread.start()
        return job

    def stop(self) -> dict[str, Any]:
        job = self.current()
        if job is None or job.status != "running":
            return {"ok": False, "error": "当前没有运行中的任务"}
        job.stop_event.set()
        job.log("收到停止请求，正在收尾（已采集的数据会保留）")
        return {"ok": True, "id": job.id}

    def clear(self) -> None:
        """清空任务记录与日志，让界面任务日志回到干净状态（重置/清空汇总后使用）。"""
        with self._lock:
            self._job = None
            self._history.clear()

    def history(self) -> list[str]:
        with self._lock:
            return list(self._history)

    def detect(self, max_age: float = 15.0) -> list[dict[str, Any]]:
        now = time.time()
        if self._detect_cache and now - self._detect_cache[0] < max_age:
            return self._detect_cache[1]
        from .harvest.detect import detect_all

        infos = [info.to_dict() for info in detect_all(self.config_dir)]
        self._detect_cache = (now, infos)
        return infos

    def counts(self) -> dict[str, Any]:
        layout = DataLayout(self.root)
        out = layout.out
        counts: dict[str, Any] = {
            "conversations": _count_lines(out / "conversations.jsonl"),
            "messages": _count_lines(out / "messages.jsonl"),
            "attachments": _count_lines(out / "attachments.jsonl"),
            "topics": 0,
            "points": 0,
            # 采集层（staging）尚未归一化的数量，供界面提示"待归一化"
            "staged_conversations": 0,
            "staged_messages": 0,
        }
        for product_dir in layout.staging.glob("*"):
            if not product_dir.is_dir():
                continue
            counts["staged_conversations"] += _count_lines(product_dir / "conversations.jsonl")
            counts["staged_messages"] += _count_lines(product_dir / "messages.jsonl")
        knowledge = out / "knowledge" / "knowledge.json"
        if knowledge.is_file():
            try:
                data = json.loads(knowledge.read_text(encoding="utf-8"))
                stats = data.get("counts") or {}
                counts["topics"] = int(stats.get("topics") or 0)
                counts["points"] = int(stats.get("points") or 0)
            except (OSError, ValueError):
                pass
        return counts

    def artifacts(self, limit: int = 80) -> list[dict[str, Any]]:
        layout = DataLayout(self.root)
        files: list[tuple[float, Path]] = []
        for base in (layout.out / "mindmap", layout.out / "knowledge", layout.out):
            if not base.is_dir():
                continue
            for path in base.rglob("*"):
                try:
                    if not path.is_file():
                        continue
                    if path.suffix.lower() not in _EXT_TYPES:
                        continue
                    if path.name.endswith((".tmp", "-journal", "-wal", "-shm")):
                        continue
                    files.append((path.stat().st_mtime, path))
                except OSError:
                    # 重置/删除与轮询并发时文件可能刚被删掉，跳过即可
                    continue
        files.sort(key=lambda item: item[0], reverse=True)
        items = []
        for mtime, path in files[:limit]:
            try:
                rel = path.resolve().relative_to(self.root).as_posix()
                size = path.stat().st_size
            except (OSError, ValueError):
                continue
            items.append(
                {
                    "name": path.name,
                    "path": rel,
                    "url": "/files/" + rel,
                    "size": size,
                    "mtime": int(mtime),
                }
            )
        return items

    # ------------------------------------------------------------ internal
    def _run(self, job: Job) -> None:
        try:
            job.log(f"开始 {job.action} {json.dumps(job.params, ensure_ascii=False)}")
            job.result = self._execute(job, job.action, job.params)
            if job.stopped:
                job.status = "stopped"
                job.log("已停止（已采集的数据已保留，可再次采集从断点继续）")
            else:
                job.status = "done"
                job.log("完成")
        except Exception as exc:  # 任务失败要能在页面上看到
            job.status = "error"
            job.error = f"{type(exc).__name__}: {exc}"
            job.log("失败: " + job.error)
            job.log(traceback.format_exc(limit=3))
        finally:
            job.finished_at = time.time()
            # 采集/构图后环境状态可能变了，清掉侦测缓存
            self._detect_cache = None

    def _execute(self, job: Job, action: str, params: dict[str, Any]) -> Any:
        layout = DataLayout(self.root).ensure()
        if action == "detect":
            infos = self.detect(max_age=0)
            for info in infos:
                job.log(f"{info['display_name']}: profile={'有' if info['profile'] else '无'}, "
                        f"端口={'开' if info['cdp_open'] else '关'}, "
                        f"进程={'运行' if info['running'] else '未运行'}")
            return infos

        if action == "harvest":
            from .harvest import orchestrator

            product = str(params.get("product") or "yuanbao")
            mode = str(params.get("mode") or "auto")
            limit = params.get("limit")
            result = orchestrator.run(
                product,
                mode=mode,
                data_root=layout.root,
                config_dir=self.config_dir,
                limit=int(limit) if limit else None,
                on_progress=job.log,
                stop_event=job.stop_event,
            )
            job.stopped = bool(result.stopped)
            for report in result.reports:
                job.log(
                    f"{report.method}: {report.conversations} 会话 / {report.messages} 消息"
                )
            for err in result.errors:
                job.log("! " + err)
            return {"product": product, "mode": mode, "reports": [r.to_dict() for r in result.reports],
                    "errors": result.errors}

        if action == "launch":
            from .harvest.detect import is_port_open, is_process_running, launch_with_debug_port

            product = str(params.get("product") or "yuanbao")
            cfg = load_product_config(product, self.config_dir)
            launch = cfg.get("launch") or {}
            port = int(launch.get("cdp_port") or 9222)
            if is_port_open(port):
                job.log(f"调试端口 {port} 已开放，可直接用 cdp/auto 采集")
                return {"product": product, "port": port, "already_open": True}
            if is_process_running(launch.get("process_names") or []):
                job.log(f"客户端已在运行但调试端口 {port} 未开")
                job.log("客户端是单实例：请先完全退出（含托盘图标），再点本按钮")
                return {"product": product, "port": port, "need_exit": True}
            process = launch_with_debug_port(product, cfg, port)
            job.log(f"已启动 {product} PID {process.pid}，等待调试端口 {port} …")
            for _ in range(20):
                if job.stop_event.wait(1):
                    break
                if is_port_open(port):
                    job.log(f"端口 {port} 已开放，现在可以采集（方式选 cdp 或 auto）")
                    return {"product": product, "port": port, "launched": True}
            job.log(f"20 秒内端口 {port} 未开放；该客户端可能忽略启动参数")
            return {"product": product, "port": port, "launched": False}

        if action == "collect":
            from .harvest import orchestrator
            from .normalize import normalize

            product = str(params.get("product") or "yuanbao")
            mode = str(params.get("mode") or "auto")
            job.log(f"=== 1/2 采集 · {product} ===")
            harvest = orchestrator.run(
                product,
                mode=mode,
                data_root=layout.root,
                config_dir=self.config_dir,
                limit=int(params["limit"]) if params.get("limit") else None,
                on_progress=job.log,
                stop_event=job.stop_event,
            )
            for report in harvest.reports:
                job.log(f"{report.method}: {report.conversations} 会话 / {report.messages} 消息")
            for err in harvest.errors:
                job.log("! " + err)
            result = {
                "product": product,
                "mode": mode,
                "reports": [r.to_dict() for r in harvest.reports],
                "errors": harvest.errors,
                "stopped": bool(harvest.stopped),
            }
            if harvest.stopped or job.stop_event.is_set():
                job.stopped = True
                job.log("已停止：未执行归一化（已采集的数据保留，可再次采集续跑）")
                return result

            job.log(f"=== 2/2 归一化 · {product}（仅当前客户端） ===")
            report = normalize(layout.root, self.config_dir, products=[product])
            job.log(f"{product}：会话 {report.conversations} / 消息 {report.messages}")
            _log_topics(job, layout, [product], self.config_dir)
            result["normalize"] = report.model_dump()
            return result

        if action == "normalize":
            from .normalize import normalize

            products = [str(p) for p in (params.get("products") or [])] or None
            report = normalize(layout.root, self.config_dir, products=products)
            scope = "、".join(products) if products else "全部客户端"
            job.log(f"{scope}：会话 {report.conversations} / 消息 {report.messages}")
            _log_topics(job, layout, products, self.config_dir)
            return report.model_dump()

        if action == "export":
            from .export import export_markdown

            result = export_markdown(layout.root)
            job.log(
                f"导出 {result['conversations']} 个会话 / {result['messages']} 条消息 → {result['out_dir']}"
            )
            return result

        if action == "knowledge":
            from .knowledge import build

            products = [str(p) for p in (params.get("products") or [])] or None
            limit = params.get("limit")
            selection = str(params.get("selection") or "").strip() or None
            report = build(
                layout.root,
                config_dir=self.config_dir,
                on_progress=job.log,
                limit=int(limit) if limit else None,
                products=products,
                selection=selection,
            )
            job.log(
                f"知识汇总：会话 {report['counts']['conversations']} / 主题 {report['counts']['topics']}"
                f" / 要点 {report['counts']['points']}"
            )
            return {k: v for k, v in report.items() if k not in {"conversations", "topics"}}

        if action == "mindmap":
            from .mindmap import generate

            formats = params.get("formats") or ["html", "md"]
            result = generate(layout.root, formats=formats, on_progress=job.log)
            counts = result.get("counts") or {}
            job.log(f"脑图：主题 {counts.get('topics', 0)} / 要点 {counts.get('points', 0)}")
            _log_files(job, layout.root, result.get("files") or [])
            return {k: v for k, v in result.items() if k != "outline"}

        if action == "verify":
            from .verify import verify

            result = verify(layout.root, self.config_dir, on_progress=job.log)
            for item in result["results"]:
                job.log(("[PASS] " if item["ok"] else "[FAIL] ") + item["name"] + " " + item["detail"])
            return result

        raise ValueError(action)


def _count_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    try:
        with path.open("rb") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return 0


def _log_files(job: Job, root: str | Path, files: list[str]) -> None:
    """把产物路径写成 /files/ 链接，界面日志会渲染成可点击。"""
    base = Path(root).resolve()
    for path in files:
        try:
            rel = Path(path).resolve().relative_to(base).as_posix()
        except (OSError, ValueError):
            rel = str(path)
        job.log(f"生成：/files/{rel}")


def _log_topics(job: Job, layout: DataLayout, products: list[str] | None, config_dir: str | None) -> None:
    """归一化后列出可汇总话题，序号与知识汇总的「会话范围」一致。"""
    from .knowledge import topic_index

    topics = topic_index(layout.root, products=products, config_dir=config_dir)
    if not topics:
        job.log("没有可汇总的话题：这些会话都没有助手的实质回答")
        return
    job.log(f"可汇总话题 {len(topics)} 个（按更新时间从新到旧，1=最新）：")
    for item in topics[:30]:
        job.log(
            f"  {item['index']:>2}. {item['title'][:28]}"
            f"（{item['product']} · {item['messages']} 条消息）"
        )
    if len(topics) > 30:
        job.log(f"  … 其余 {len(topics) - 30} 个未列出")
    job.log("知识汇总的「会话范围」填上面的序号：1 / 1,3 / 1-5")


class ConsoleHandler(BaseHTTPRequestHandler):
    runner: JobRunner
    root: Path
    server_version = "aichatexport-console/0.1"

    # -------------------------------------------------------------- routing
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path in ("/", "/index.html"):
            self._send_html(render_console(self.root.name, str(self.root)))
            return
        if path == "/api/status":
            home = self.runner.counts()
            job = self.runner.current()
            payload = {
                "data_root": str(self.root),
                "counts": home,
                "job": job.to_dict() if job else None,
                "logs": self.runner.history(),
                "artifacts": self.runner.artifacts(),
                "storage": self.runner.cleaner.product_stats(),
                "llm": self._llm_payload(),
            }
            if parsed.query and "detect=1" in parsed.query:
                payload["products"] = self.runner.detect()
            self._send_json(payload)
            return
        if path == "/api/llm":
            self._send_json(self._llm_payload())
            return
        if path.startswith("/files/"):
            self._send_file(path[len("/files/") :])
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path not in ("/api/run", "/api/delete", "/api/stop", "/api/llm/test"):
            self._send_json({"error": "not found"}, 404)
            return
        if not self._origin_ok():
            return
        body = self._read_json()
        if body is None:
            return
        if parsed.path == "/api/stop":
            self._send_json(self.runner.stop())
            return
        if parsed.path == "/api/delete":
            self._handle_delete(body)
            return
        if parsed.path == "/api/llm/test":
            self._handle_llm_test(body)
            return
        action = str(body.get("action") or "")
        if action not in ACTIONS:
            self._send_json({"error": f"未知操作 {action}"}, 400)
            return
        try:
            job = self.runner.start(action, body)
        except BusyError as exc:
            self._send_json({"error": str(exc), "job": self.runner.current().to_dict()}, 409)
            return
        self._send_json({"job_id": job.id, "action": action})

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/llm":
            self._send_json({"error": "not found"}, 404)
            return
        if not self._origin_ok():
            return
        body = self._read_json()
        if body is None:
            return
        from .llm import save_config

        try:
            save_config(
                self.root,
                str(body.get("base_url") or ""),
                str(body.get("api_key") or ""),
                str(body.get("model") or ""),
                body.get("timeout") or 120,
            )
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"ok": True, **self._llm_payload()})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/llm":
            self._send_json({"error": "not found"}, 404)
            return
        if not self._origin_ok():
            return
        from .llm import clear_config

        try:
            removed = clear_config(self.root)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"ok": True, "removed": removed, **self._llm_payload()})

    # ------------------------------------------------------------------ llm
    def _llm_payload(self) -> dict[str, Any]:
        from .llm import load_with_source, mask_key

        cfg, source = load_with_source(self.root)
        return {
            "configured": cfg is not None,
            "source": source,
            "base_url": cfg.base_url if cfg else "",
            "model": cfg.model if cfg else "",
            "timeout": cfg.timeout if cfg else 120,
            "key_masked": mask_key(cfg.api_key) if cfg else "",
        }

    def _handle_llm_test(self, body: dict[str, Any]) -> None:
        from .llm import LLMConfig, load_with_source, test_connection

        saved, _ = load_with_source(self.root)
        base = str(body.get("base_url") or "").strip().rstrip("/") or (saved.base_url if saved else "")
        model = str(body.get("model") or "").strip() or (saved.model if saved else "")
        key = str(body.get("api_key") or "").strip() or (saved.api_key if saved else "")
        if not (base and model and key):
            self._send_json({"ok": False, "message": "请先填写服务地址、模型和 API Key"}, 400)
            return
        try:
            timeout = float(body.get("timeout") or (saved.timeout if saved else 120))
        except (TypeError, ValueError):
            timeout = 120.0
        ok, message = test_connection(
            LLMConfig(base_url=base, api_key=key, model=model, timeout=timeout)
        )
        self._send_json({"ok": ok, "message": message})

    # -------------------------------------------------------------- helpers
    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and urlparse(origin).netloc != host:
            self._send_json({"error": "跨站请求被拒绝"}, 403)
            return False
        return True

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json({"error": "请求体不是合法 JSON"}, 400)
            return None
        if not isinstance(body, dict):
            self._send_json({"error": "请求体需要是 JSON 对象"}, 400)
            return None
        return body

    def _handle_delete(self, body: dict[str, Any]) -> None:
        job = self.runner.current()
        if job is not None and job.status == "running":
            self._send_json({"error": "已有任务在运行，请等它结束再删除"}, 409)
            return
        scope = str(body.get("scope") or "")
        try:
            if scope == "file":
                result = self.runner.cleaner.delete_file(str(body.get("target") or ""))
            elif scope == "product":
                result = self.runner.cleaner.delete_product(str(body.get("product") or ""))
            elif scope == "knowledge":
                result = self.runner.cleaner.clear_knowledge()
            elif scope == "all":
                result = self.runner.cleaner.reset_all()
            else:
                self._send_json({"error": f"未知删除范围 {scope}"}, 400)
                return
        except CleanError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        if scope in ("knowledge", "all"):
            # 重置类操作后清掉旧任务日志，避免界面还残留上一次任务的内容
            self.runner.clear()
        self._send_json({"ok": True, "scope": scope, **result})

    def log_message(self, fmt: str, *args: Any) -> None:  # 静默访问日志
        return

    # -------------------------------------------------------------- helpers
    def _send_json(self, payload: Any, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, html: str, status: int = 200) -> None:
        data = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, rel: str) -> None:
        candidate = (self.root / rel).resolve()
        try:
            candidate.relative_to(self.root.resolve())
        except ValueError:
            self._send_json({"error": "禁止访问"}, 403)
            return
        if not candidate.is_file():
            self._send_json({"error": "文件不存在"}, 404)
            return
        suffix = candidate.suffix.lower()
        content_type = _EXT_TYPES.get(
            suffix, mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        )
        try:
            data = candidate.read_bytes()
        except OSError as exc:
            self._send_json({"error": str(exc)}, 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def make_server(
    data_root: str | Path,
    config_dir: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> tuple[ThreadingHTTPServer, JobRunner]:
    root = Path(data_root).resolve()
    runner = JobRunner(root, config_dir)

    handler = type("BoundConsoleHandler", (ConsoleHandler,), {"runner": runner, "root": root})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server, runner


def serve(
    data_root: str | Path = "data",
    config_dir: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    server, _runner = make_server(data_root, config_dir, host, port)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"AIchatExport 控制台已启动: {url}")
    print("数据目录:", Path(data_root).resolve())
    print("按 Ctrl+C 停止")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.shutdown()
        server.server_close()
