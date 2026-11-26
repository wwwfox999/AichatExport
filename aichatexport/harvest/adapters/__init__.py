from __future__ import annotations

from typing import Any

from ...config import load_product_config
from .doubao import DoubaoAdapter
from .generic import GenericAdapter
from .yuanbao import YuanbaoAdapter

_REGISTRY: dict[str, type[GenericAdapter]] = {
    "doubao": DoubaoAdapter,
    "yuanbao": YuanbaoAdapter,
}


def get_adapter(product: str, cfg: dict[str, Any] | None = None, config_dir: str | None = None) -> GenericAdapter:
    cfg = cfg or load_product_config(product, config_dir)
    cls = _REGISTRY.get(product, GenericAdapter)
    return cls(product, cfg)


__all__ = ["GenericAdapter", "DoubaoAdapter", "YuanbaoAdapter", "get_adapter"]
