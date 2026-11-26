"""本地数据清理：按客户端删除、单文件删除、清空汇总、全部重置。

设计约束（对应方案书 7.7）：
- 只操作 data/ 下的固定子目录，路径先 resolve 再校验前缀，拒绝越界与符号链接逃逸；
- 删除是直接删除，不进回收站（由界面二次确认兜底）；
- 删除上游后，同步清理已经失效的下游产物，避免页面显示过期数据。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable, Iterable

from .config import DataLayout, list_products, load_product_config



class CleanError(RuntimeError):
    """删除参数不合法或目标不允许删除。"""


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows


def _rewrite_jsonl(path: Path, keep: Callable[[dict[str, Any]], bool]) -> int:
    """保留 keep 为真的行，返回删掉的行数；文件不存在时返回 0。"""
    if not path.is_file():
        return 0
    rows = _read_jsonl(path)
    kept = [row for row in rows if keep(row)]
    removed = len(rows) - len(kept)
    if not removed:
        return 0
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in kept:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    tmp.replace(path)
    return removed


def _count_files(path: Path) -> int:
    if path.is_file():
        return 1
    if not path.is_dir():
        return 0
    return sum(1 for item in path.rglob("*") if item.is_file())


def _count_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    try:
        with path.open("rb") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return 0


def _remove(path: Path) -> int:
    """删除文件或目录，返回删除的文件数。"""
    count = _count_files(path)
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.is_file():
        path.unlink(missing_ok=True)
    return count


def product_of(record: dict[str, Any]) -> str:
    """source 形如 yuanbao_pc / qwen_pc，取第一个下划线前的产品名。"""
    return str(record.get("source") or "").split("_")[0]


class DataCleaner:
    def __init__(self, data_root: str | Path, config_dir: str | None = None):
        self.layout = DataLayout(data_root)
        self.root = self.layout.root
        self.config_dir = config_dir

    # ------------------------------------------------------------ 统计
    def product_stats(self) -> list[dict[str, Any]]:
        layout = self.layout
        conversations = _read_jsonl(layout.out / "conversations.jsonl")
        messages = _read_jsonl(layout.out / "messages.jsonl")
        conv_count: dict[str, int] = {}
        msg_count: dict[str, int] = {}
        for row in conversations:
            key = product_of(row)
            conv_count[key] = conv_count.get(key, 0) + 1
        for row in messages:
            key = product_of(row)
            msg_count[key] = msg_count.get(key, 0) + 1

        # 采集结果落在 staging，归一化后才进 out。两者都要展示，否则采集完产物面板显示 0
        staged_conv: dict[str, int] = {}
        staged_msg: dict[str, int] = {}
        for product_dir in layout.staging.glob("*"):
            if not product_dir.is_dir():
                continue
            staged_conv[product_dir.name] = _count_lines(product_dir / "conversations.jsonl")
            staged_msg[product_dir.name] = _count_lines(product_dir / "messages.jsonl")

        products = (
            set(list_products(self.config_dir))
            | set(conv_count)
            | set(msg_count)
            | set(staged_conv)
        )
        items = []
        for product in sorted(p for p in products if p):
            staging = layout.staging / product
            try:
                display = str(load_product_config(product, self.config_dir).get("display_name") or product)
            except Exception:  # 配置缺失时退回 product 名
                display = product
            staged_c = staged_conv.get(product, 0)
            staged_m = staged_msg.get(product, 0)
            items.append(
                {
                    "product": product,
                    "display": display,
                    "conversations": conv_count.get(product, 0),
                    "messages": msg_count.get(product, 0),
                    "staged_conversations": staged_c,
                    "staged_messages": staged_m,
                    "staged": _count_files(staging) > 0,
                }
            )
        return items

    # ------------------------------------------------------------ 删除
    def delete_file(self, rel: str) -> dict[str, Any]:
        path = self._safe_file(rel)
        size = path.stat().st_size
        path.unlink()
        return {"removed_files": 1, "path": rel, "bytes": size}

    def delete_product(self, product: str) -> dict[str, Any]:
        if not product or product not in set(list_products(self.config_dir)) | {
            item["product"] for item in self.product_stats()
        }:
            raise CleanError(f"未知客户端: {product}")
        layout = self.layout
        removed = 0

        removed += _remove(layout.staging / product)
        removed += _remove(layout.raw / product)
        # 必须清理采集断点状态（{product}.json），否则旧的 done_set 会让重采时跳过已存在会话
        for pattern in (f"{product}.json", f"{product}-last-report.json", f"{product}-*.json", f"{product}-*.jsonl"):
            for path in layout.state.glob(pattern):
                removed += _remove(path)
        for path in layout.cache.glob(f"{product}-*"):
            removed += _remove(path)

        keep_other = lambda row: product_of(row) != product  # noqa: E731
        conv_removed = _rewrite_jsonl(layout.out / "conversations.jsonl", keep_other)
        msg_removed = _rewrite_jsonl(layout.out / "messages.jsonl", keep_other)
        _rewrite_jsonl(layout.out / "attachments.jsonl", keep_other)

        removed += self._remove_summary()
        removed += _remove(layout.out / "manifest.json")
        removed += _remove(layout.out / "markdown")
        return {
            "removed_files": removed,
            "conversations": conv_removed,
            "messages": msg_removed,
        }

    def clear_knowledge(self) -> dict[str, Any]:
        """清空知识汇总与脑图，保留对话库。"""
        return {"removed_files": self._remove_summary()}

    def reset_all(self) -> dict[str, Any]:
        layout = self.layout
        removed = 0
        for path in (layout.raw, layout.staging, layout.state, layout.out):
            removed += _remove(path)
        # 旧版本的图谱目录，一并清理
        removed += _remove(layout.root / "graph")
        # cache 里保留登录态（pw-<product>）与模型配置（llm.local.json 在 data 根目录，不在 cache 内）
        if layout.cache.is_dir():
            for item in layout.cache.iterdir():
                if item.name.startswith("pw-"):
                    continue
                removed += _remove(item)
        return {"removed_files": removed}

    # ------------------------------------------------------------ internal
    def _remove_summary(self) -> int:
        layout = self.layout
        removed = _remove(layout.out / "knowledge")
        removed += _remove(layout.out / "mindmap")
        return removed

    def _safe_file(self, rel: str) -> Path:
        text = (rel or "").strip().replace("\\", "/")
        if not text or text.startswith("/") or ".." in text.split("/"):
            raise CleanError("非法路径")
        candidate = (self.root / text).resolve()
        out_root = self.layout.out.resolve()
        if not candidate.is_relative_to(out_root):
            raise CleanError("只允许删除 out/ 下的产物文件")
        if candidate == out_root:
            raise CleanError("不能删除整个目录，请使用对应的清理操作")
        if not candidate.is_file():
            raise CleanError(f"文件不存在: {text}")
        return candidate
