"""配置与路径解析。

产品差异（接口路径、字段映射、分页方式、角色枚举）全部放在 config/*.yaml 里，
代码只做解释。方案书里写死的接口路径属于"实测结论"，一旦客户端升级就会失效，
因此这里不给任何路径兜底，缺失时直接报 ConfigError 并提示用 sniff 重新抓。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_DATA_ROOT = PROJECT_ROOT / "data"

_ENV_PATTERN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

COLLECT_PRIORITY = {"cdp": 4, "replay": 3, "cache": 2, "ui": 1}


class ConfigError(RuntimeError):
    pass


def expand_path(value: str | Path) -> Path:
    text = str(value)
    text = _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), ""), text)
    text = os.path.expandvars(os.path.expanduser(text))
    return Path(text)


def expand_optional_path(value: str | Path | None) -> Path | None:
    if not value:
        return None
    path = expand_path(value)
    text = str(path)
    if not text or text.strip() in {".", ""}:
        return None
    return path


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件格式错误（顶层应为 mapping）: {path}")
    return data


def load_product_config(product: str, config_dir: str | Path | None = None) -> dict[str, Any]:
    base = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
    candidates = [base / f"{product}.yaml", base / f"{product}.yml"]
    for path in candidates:
        if path.is_file():
            cfg = load_yaml(path)
            cfg.setdefault("product", product)
            if "api" not in cfg:
                raise ConfigError(f"{path} 缺少 api 段：采集层无法工作（先跑 sniff 生成）")
            return cfg
    raise ConfigError(f"找不到 {product} 的配置，已尝试: {', '.join(str(c) for c in candidates)}")


def list_products(config_dir: str | Path | None = None) -> list[str]:
    """列出所有带 api 段的产品配置，作为 CLI / 侦测 / 控制台的唯一产品清单。"""
    base = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
    if not base.is_dir():
        return []
    found: list[str] = []
    for path in sorted(base.glob("*.yaml")) + sorted(base.glob("*.yml")):
        try:
            cfg = load_yaml(path)
        except ConfigError:
            continue
        if isinstance(cfg, dict) and isinstance(cfg.get("api"), dict):
            found.append(str(cfg.get("product") or path.stem))
    return sorted(dict.fromkeys(found))


def resolve_data_root(value: str | Path | None) -> Path:
    root = expand_path(value) if value else DEFAULT_DATA_ROOT
    return root.resolve()


class DataLayout:
    """data/ 目录布局（对应方案书 4.1）。"""

    def __init__(self, root: str | Path):
        self.root = resolve_data_root(root)
        self.raw = self.root / "raw"
        self.staging = self.root / "staging"
        self.state = self.root / "state"
        self.out = self.root / "out"
        self.cache = self.root / "cache"

    def ensure(self) -> "DataLayout":
        for path in (self.raw, self.staging, self.state, self.out, self.cache):
            path.mkdir(parents=True, exist_ok=True)
        return self

    def raw_dir(self, product: str, kind: str) -> Path:
        path = self.raw / product / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    def staging_dir(self, product: str) -> Path:
        path = self.staging / product
        path.mkdir(parents=True, exist_ok=True)
        return path

    def product_state(self, product: str) -> Path:
        self.state.mkdir(parents=True, exist_ok=True)
        return self.state / f"{product}.json"

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"DataLayout({self.root})"


def absolute(base: str, path: str) -> str:
    if path.startswith(("http://", "https://")):
        return path
    return base.rstrip("/") + "/" + path.lstrip("/")
