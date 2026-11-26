"""四级降级链调度（方案书 3.1）。

方案书的决策树有一个隐患：L2 与 L0 互斥（前者要求客户端退出，后者要求运行），
而 L1 的 cookie 解密在 Chromium 127+ 经常不可用。所以这里按真实约束排序：

  端口开着 → L0 → L1（用 CDP cookie 重放）→ L3
  端口关着 → L2（离线快照）→ L1（读 Cookies 库）→ L3

任何一级拿到数据都会落盘；覆盖率达标就不再降级。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import DataLayout, load_product_config
from .detect import ClientInfo, detect_product
from .runner import HarvestError, HarvestReport, HarvestStopped

MODES = ("auto", "cdp", "replay", "cache", "ui")


@dataclass
class OrchestrationResult:
    product: str
    mode: str
    reports: list[HarvestReport] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    client: dict[str, Any] = field(default_factory=dict)
    duration: float = 0.0
    stopped: bool = False

    @property
    def best(self) -> HarvestReport | None:
        if not self.reports:
            return None
        return max(self.reports, key=lambda r: (r.messages, r.conversations))

    def to_dict(self) -> dict[str, Any]:
        return {
            "product": self.product,
            "mode": self.mode,
            "client": self.client,
            "errors": self.errors,
            "duration": self.duration,
            "reports": [r.to_dict() for r in self.reports],
        }


def run(
    product: str,
    mode: str = "auto",
    data_root: str | Any = None,
    config_dir: str | None = None,
    limit: int | None = None,
    capture_seconds: int = 45,
    on_progress: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> OrchestrationResult:
    started = time.time()
    cfg = load_product_config(product, config_dir)
    info: ClientInfo = detect_product(product, cfg, config_dir)
    result = OrchestrationResult(product=product, mode=mode, client=info.to_dict())
    say = on_progress or (lambda _msg: None)

    if mode not in MODES:
        raise ValueError(f"未知 mode: {mode}，可选 {', '.join(MODES)}")

    stages: list[str]
    cdp_ok = (cfg.get("api") or {}).get("cdp_supported", True) is not False
    if mode == "auto":
        # L3 会弹浏览器并等待人工登录，只在显式 --mode ui 时执行，避免静默降级
        stages = ["cdp", "replay", "cache"] if info.cdp_open else ["cache", "replay", "cdp"]
        if not cdp_ok:
            # ima 禁用远程调试、豆包由 Electron 主进程代发请求，这两种走 cdp 必然失败
            stages = [s for s in stages if s != "cdp"]
            say(f"[{product}] 不支持 CDP 采集（配置 cdp_supported=false），跳过 L0")
        if info.running and not info.cdp_open:
            say(
                "客户端在运行但调试端口未开：L0/CDP 不可用；L2 需要退出客户端。"
                "建议先退出客户端，再用 launch 带调试端口重启。"
            )
    else:
        stages = [mode]

    for stage in stages:
        if stop_event is not None and stop_event.is_set():
            result.stopped = True
            break
        if stage == "cache" and info.running and mode == "auto":
            result.errors.append("L2 跳过：客户端仍在运行（LevelDB 会被占用）")
            continue
        if stage == "cdp" and not info.cdp_open:
            result.errors.append("L0 跳过：调试端口未开放（用 --remote-debugging-port=9222 启动客户端）")
            continue
        say(f"[{product}] 尝试 L{ {'cdp':0,'replay':1,'cache':2,'ui':3}[stage] } {stage}")
        try:
            report = _run_stage(
                stage, product, data_root, config_dir, limit, capture_seconds, on_progress, stop_event
            )
        except HarvestStopped:
            result.stopped = True
            say(f"[{product}] 已停止采集")
            break
        except Exception as exc:
            result.errors.append(f"{stage}: {exc}")
            say(f"[{product}] {stage} 失败: {exc}")
            continue
        result.reports.append(report)
        say(
            f"[{product}] {stage} 完成: {report.conversations} 会话 / {report.messages} 消息"
            f"（{report.duration}s）"
        )
        if stop_event is not None and stop_event.is_set():
            result.stopped = True
            break
        if report.messages > 0 and (report.coverage is None or report.coverage >= 0.99):
            break
        if report.messages > 0 and report.coverage is not None and report.coverage < 0.99:
            result.errors.append(
                f"{stage} 覆盖率 {report.coverage:.1%}，继续降级补全（已采数据不回滚）"
            )

    result.duration = round(time.time() - started, 2)
    if mode == "auto" and not any(r.messages > 0 for r in result.reports):
        say("自动降级未取到消息；如仍需要，可显式执行 --mode ui（会打开网页版并等待人工登录）")
    return result


def _run_stage(
    stage: str,
    product: str,
    data_root: Any,
    config_dir: str | None,
    limit: int | None,
    capture_seconds: int,
    on_progress: Callable[[str], None] | None,
    stop_event: threading.Event | None,
) -> HarvestReport:
    if stage == "cdp":
        if product == "qwen":
            # 千问桌面端是 Chromium 内核，连上 CDP 后复用网页会话的解析逻辑；
            # 通用 cdp 通道依赖 cacheKey 规则，千问没有这套接口缓存
            from . import qwenweb

            cfg = load_product_config(product, config_dir)
            port = int((cfg.get("launch") or {}).get("cdp_port") or 9225)
            return qwenweb.harvest(
                product,
                data_root,
                config_dir=config_dir,
                limit=limit,
                on_progress=on_progress,
                stop_event=stop_event,
                cdp_url=f"http://127.0.0.1:{port}",
            )
        from . import cdp

        return cdp.harvest(
            product,
            data_root,
            config_dir=config_dir,
            limit=limit,
            capture_seconds=capture_seconds,
            on_progress=on_progress,
            stop_event=stop_event,
        )
    if stage == "replay":
        cfg = load_product_config(product, config_dir)
        ws = cfg.get("web_session") or {}
        if ws:
            driver = str(ws.get("driver") or ("qwen" if product == "qwen" else "ima"))
            if driver == "qwen":
                from . import qwenweb

                return qwenweb.harvest(
                    product,
                    data_root,
                    config_dir=config_dir,
                    limit=limit,
                    on_progress=on_progress,
                    stop_event=stop_event,
                )
            from . import imaim

            return imaim.harvest(
                product,
                data_root,
                config_dir=config_dir,
                limit=limit,
                on_progress=on_progress,
                stop_event=stop_event,
            )
        from . import replay

        return replay.harvest(
            product, data_root, config_dir=config_dir, limit=limit, stop_event=stop_event
        )
    if stage == "cache":
        from . import localcache

        return localcache.harvest(
            product, data_root, config_dir=config_dir, limit=limit, stop_event=stop_event
        )
    if stage == "ui":
        from . import ui_auto

        return ui_auto.harvest(
            product,
            data_root,
            config_dir=config_dir,
            limit=limit,
            on_progress=on_progress,
            stop_event=stop_event,
        )
    raise ValueError(stage)


def ensure_layout(data_root: Any) -> DataLayout:
    return DataLayout(data_root).ensure()
