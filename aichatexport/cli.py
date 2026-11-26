"""命令行入口。

    aichatexport detect
    aichatexport sniff    --product doubao
    aichatexport harvest  --product yuanbao --mode auto
    aichatexport normalize
    aichatexport knowledge
    aichatexport mindmap  --formats html
    aichatexport mindmap  --formats html,md,mm,xmind
    aichatexport verify
    aichatexport pipeline --product yuanbao

所有命令都支持 --data-root / --config-dir。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from .config import DataLayout, load_product_config


def _common() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-root", default=argparse.SUPPRESS, help="数据目录，默认 ./data")
    parser.add_argument("--config-dir", default=argparse.SUPPRESS, help="配置目录，默认 ./config")
    parser.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS)
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    products = _product_choices()
    parser = argparse.ArgumentParser(
        prog="aichatexport",
        description="AIchatExport：AI 对话全量导出 + 知识汇总 + 脑图（仅限本人账号，数据本地留存）",
    )
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--config-dir", default=None)
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("detect", parents=[common], help="侦测客户端安装、profile、调试端口")

    p_l = sub.add_parser("launch", parents=[common], help="带调试端口启动客户端（便于 L0）")
    p_l.add_argument("--product", required=True, choices=products)
    p_l.add_argument("--port", type=int, default=None)

    p_srv = sub.add_parser("serve", parents=[common], help="启动本地 Web 控制台")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    p_sniff = sub.add_parser("sniff", parents=[common], help="现场发现接口（需要 playwright）")
    p_sniff.add_argument("--product", required=True, choices=products)
    p_sniff.add_argument("--seconds", type=int, default=90)
    p_sniff.add_argument("--port", type=int, default=None)

    p_h = sub.add_parser("harvest", parents=[common], help="采集：auto/cdp/replay/cache/ui")
    p_h.add_argument("--product", required=True, choices=products)
    p_h.add_argument("--mode", default="auto", choices=["auto", "cdp", "replay", "cache", "ui"])
    p_h.add_argument("--limit", type=int, default=None, help="最多采集多少个会话")
    p_h.add_argument("--capture-seconds", type=int, default=45, help="L0 等待人工操作客户端的秒数")

    p_norm = sub.add_parser("normalize", parents=[common], help="staging → 标准 JSONL")
    p_norm.add_argument(
        "--product",
        default=None,
        choices=products,
        help="只处理该客户端（默认合并 staging 下全部客户端）",
    )

    p_k = sub.add_parser("knowledge", parents=[common], help="生成知识汇总（逐会话摘要 + 主题合并）")
    p_k.add_argument("--limit", type=int, default=None, help="只汇总最近 N 个会话（试跑用）")

    p_m = sub.add_parser("mindmap", parents=[common], help="基于知识汇总生成脑图")
    p_m.add_argument("--formats", default="html,md", help="html,md,mm,xmind,json")
    p_m.add_argument("--views", default="topic,conversation", choices=["topic", "conversation"])
    p_m.add_argument("--out", default=None)
    p_m.add_argument("--title", default="AIchatExport 脑图")

    p_e = sub.add_parser("export", parents=[common], help="导出会话为 Markdown")
    p_e.add_argument("--out", default=None, help="输出目录，默认 data/out/markdown")

    p_v = sub.add_parser("verify", parents=[common], help="按验收清单自检")
    p_v.add_argument("--no-idempotent-check", action="store_true")

    p_p = sub.add_parser("pipeline", parents=[common], help="normalize → knowledge → mindmap → verify")
    p_p.add_argument("--product", default=None, choices=products, help="先采集该产品")
    p_p.add_argument("--mode", default="auto", choices=["auto", "cdp", "replay", "cache", "ui"])
    p_p.add_argument("--formats", default="html,md")
    p_p.add_argument("--limit", type=int, default=None)
    return parser


def _say(message: str) -> None:
    print(message, flush=True)


def _product_choices() -> list[str]:
    from .config import list_products

    return list_products(None) or ["yuanbao", "doubao"]


def _products() -> list[str]:
    return _product_choices()


def cmd_detect(args: argparse.Namespace) -> int:
    from .harvest.detect import detect_all

    infos = detect_all(getattr(args, "config_dir", None))
    for info in infos:
        _say(f"\n== {info.display_name} ({info.product}) ==")
        _say(f"  profile      : {info.profile or '未找到'}")
        _say(f"  引擎          : {info.engine}")
        _say(f"  调试端口      : {info.cdp_port} {'（已开放）' if info.cdp_open else '（未开放）'}")
        _say(f"  客户端进程    : {'运行中' if info.running else '未运行'}")
        _say(f"  IndexedDB    : {len(info.indexeddb)} 个库")
        for path in info.indexeddb[:3]:
            _say(f"    - {path}")
        _say(f"  LocalStorage : {info.local_storage or '未找到'}")
        _say(f"  Cookies      : {info.cookies or '未找到'}")
        _say(f"  版本          : {info.version or '未知'}")
        _say(f"  应用绑定加密  : {info.app_bound_encryption}")
        for warning in info.warnings:
            _say(f"  ! {warning}")
    return 0


def cmd_launch(args: argparse.Namespace) -> int:
    from .harvest.detect import is_port_open, is_process_running, launch_with_debug_port

    cfg = load_product_config(args.product, getattr(args, "config_dir", None))
    port = int(args.port or (cfg.get("launch") or {}).get("cdp_port") or 9222)
    if is_port_open(port):
        _say(f"端口 {port} 已经开放，无需重复启动。直接跑：")
        _say(f"  python -m aichatexport harvest --product {args.product} --mode cdp")
        return 0
    process_names = (cfg.get("launch") or {}).get("process_names") or []
    if is_process_running(process_names):
        _say(f"客户端已在运行，但调试端口 {port} 未开放。")
        _say("客户端是单实例：再次启动通常只会激活已有进程，启动参数会被忽略。")
        _say("请先完全退出客户端（含托盘图标），再执行本命令。")
        return 2
    try:
        process = launch_with_debug_port(args.product, cfg, port)
    except Exception as exc:
        _say(f"启动失败: {exc}")
        return 1
    _say(f"已启动 PID {process.pid}，等待调试端口 {port} …")
    for _ in range(20):
        time.sleep(1)
        if is_port_open(port):
            _say("端口已开放，下一步：")
            _say(f"  python -m aichatexport harvest --product {args.product} --mode cdp")
            _say("（首次会在客户端里等待你滚动列表、点开一个会话，用于捕获请求头模板）")
            return 0
    _say("20 秒内端口未开放。可能被应用自身参数覆盖，改用 L1/L2，或手动确认启动参数。")
    return 1


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    serve(
        data_root=getattr(args, "data_root", None) or "data",
        config_dir=getattr(args, "config_dir", None),
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )
    return 0


def cmd_sniff(args: argparse.Namespace) -> int:
    from .harvest import cdp

    layout = DataLayout(getattr(args, "data_root", None)).ensure()
    out_path = layout.cache / f"{args.product}-sniff.json"
    _say(f"开始监听 {args.seconds}s：请在客户端里滚动会话列表、点开 1 个会话、搜索一个词。")
    records = cdp.sniff(
        args.product,
        config_dir=getattr(args, "config_dir", None),
        port=args.port,
        wait_seconds=args.seconds,
        out_path=out_path,
    )
    if not records:
        _say("没有捕获到请求。确认端口已开放，并在监听期间操作客户端。")
        return 2
    _say(f"\n捕获 {len(records)} 个接口，原始结果: {out_path}\n")
    for rec in sorted(records, key=lambda r: r.url):
        _say(f"- {rec.method} {rec.path}   [{rec.status}]")
        if rec.content_type:
            _say(f"    content-type: {rec.content_type}")
        if rec.response_text:
            _say(f"    body: {rec.response_text[:160].replace(chr(10), ' ')}")
    _say("\n把正确的两条填进 config/<product>.yaml 的 api.list / api.detail：")
    for rec in records:
        if any(k in rec.url for k in ("list", "detail", "conversation", "message")):
            _say(rec.yaml_hint())
    return 0


def cmd_harvest(args: argparse.Namespace) -> int:
    from .harvest import orchestrator

    layout = DataLayout(getattr(args, "data_root", None)).ensure()
    result = orchestrator.run(
        args.product,
        mode=args.mode,
        data_root=layout.root,
        config_dir=getattr(args, "config_dir", None),
        limit=args.limit,
        capture_seconds=args.capture_seconds,
        on_progress=_say,
    )
    path = layout.state / f"{args.product}-last-report.json"
    path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    _say("\n== 采集结果 ==")
    for report in result.reports:
        cov = f"{report.coverage:.1%}" if report.coverage is not None else "未知"
        _say(
            f"  {report.method}: {report.conversations} 会话 / {report.messages} 消息 / "
            f"{report.attachments} 附件（覆盖率 {cov}，{report.duration}s）"
        )
        for gap in report.gaps[:5]:
            _say(f"    gap: {gap}")
        for note in report.notes[:6]:
            _say(f"    note: {note}")
    for err in result.errors:
        _say(f"  ! {err}")
    _say(f"\n报告: {path}")
    return 0 if result.reports else 1


def cmd_normalize(args: argparse.Namespace) -> int:
    from .normalize import normalize

    product = getattr(args, "product", None)
    report = normalize(
        getattr(args, "data_root", None),
        getattr(args, "config_dir", None),
        products=[product] if product else None,
    )
    if product:
        _say(f"范围: 只处理 {product}")
    _say(f"会话 {report.conversations} / 消息 {report.messages} / 附件 {report.attachments}")
    if report.dropped:
        _say(f"丢弃脏记录 {report.dropped} 条")
    for warning in report.warnings[:10]:
        _say(f"! {warning}")
    _say(f"输出目录: {report.output}")
    return 0


def cmd_knowledge(args: argparse.Namespace) -> int:
    from .knowledge import build

    report = build(
        getattr(args, "data_root", None),
        config_dir=getattr(args, "config_dir", None),
        on_progress=_say,
        limit=args.limit,
    )
    counts = report["counts"]
    _say(f"\n会话 {counts['conversations']} / 主题 {counts['topics']} / 要点 {counts['points']}")
    if report.get("degraded"):
        _say("! 本次为降级摘要：配置 AI_MEMORY_LLM_* 或 data/llm.local.json 可获得完整汇总")
    for warning in report.get("warnings") or []:
        _say(f"! {warning}")
    _say(f"输出目录: {getattr(args, 'data_root', None) or 'data'}/out/knowledge")
    return 0


def cmd_mindmap(args: argparse.Namespace) -> int:
    from .mindmap import generate

    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    views = [v.strip() for v in args.views.split(",") if v.strip()]
    result = generate(
        getattr(args, "data_root", None),
        out_dir=args.out,
        formats=formats,
        views=views,
        title=args.title,
    )
    if result.get("warning"):
        _say(result["warning"])
        return 1
    for path in result["files"]:
        _say(f"- {path}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from .export import export_markdown

    try:
        result = export_markdown(getattr(args, "data_root", None), args.out)
    except FileNotFoundError as exc:
        _say(str(exc))
        return 1
    _say(f"已导出 {result['conversations']} 个会话 / {result['messages']} 条消息")
    _say(f"目录: {result['out_dir']}")
    _say(f"索引: {result['index']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .verify import verify

    result = verify(
        getattr(args, "data_root", None),
        getattr(args, "config_dir", None),
        idempotent_check=not args.no_idempotent_check,
        on_progress=_say,
    )
    _say("")
    for item in result["results"]:
        mark = "PASS" if item["ok"] else ("INFO" if item["level"] == "info" else "FAIL")
        _say(f"[{mark}] {item['name']}\n       {item['detail']}")
    _say("\n总体: " + ("通过" if result["ok"] else "未通过"))
    return 0 if result["ok"] else 1


def cmd_pipeline(args: argparse.Namespace) -> int:
    from .knowledge import build as build_knowledge
    from .mindmap import generate
    from .normalize import normalize
    from .verify import verify

    data_root = getattr(args, "data_root", None)
    config_dir = getattr(args, "config_dir", None)

    if args.product:
        from .harvest import orchestrator

        _say("== 1/4 采集 ==")
        harvest = orchestrator.run(
            args.product,
            mode=args.mode,
            data_root=data_root,
            config_dir=config_dir,
            limit=args.limit,
            on_progress=_say,
        )
        if not harvest.reports:
            _say("采集没有产出数据，后续步骤可能为空。")

    _say("\n== 2/4 归一化 ==")
    norm = normalize(data_root, config_dir)
    _say(f"会话 {norm.conversations} / 消息 {norm.messages}")

    _say("\n== 3/4 知识汇总 ==")
    knowledge = build_knowledge(data_root, config_dir=config_dir, on_progress=_say)
    _say(
        f"会话 {knowledge['counts']['conversations']} / 主题 {knowledge['counts']['topics']}"
        f" / 要点 {knowledge['counts']['points']}"
    )

    _say("\n== 4/4 脑图 ==")
    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    mind = generate(data_root, formats=formats)
    for path in mind["files"]:
        _say(f"- {path}")

    _say("\n== 验收 ==")
    result = verify(data_root, config_dir, idempotent_check=False)
    for item in result["results"]:
        mark = "PASS" if item["ok"] else ("INFO" if item["level"] == "info" else "FAIL")
        _say(f"[{mark}] {item['name']}: {item['detail']}")
    return 0 if result["ok"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "verbose", False):
        import logging

        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    handlers = {
        "detect": cmd_detect,
        "launch": cmd_launch,
        "serve": cmd_serve,
        "sniff": cmd_sniff,
        "harvest": cmd_harvest,
        "normalize": cmd_normalize,
        "knowledge": cmd_knowledge,
        "mindmap": cmd_mindmap,
        "export": cmd_export,
        "verify": cmd_verify,
        "pipeline": cmd_pipeline,
    }
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        _say("\n已中断，断点已保存")
        return 130
    except Exception as exc:
        _say(f"\n错误: {exc}")
        if getattr(args, "verbose", False):
            raise
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
