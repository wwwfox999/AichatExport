"""LLM 客户端（OpenAI 兼容协议）+ 磁盘缓存（方案书 6.4）。

只依赖 requests，不绑定任何 SDK。**不自带任何密钥**：用户必须自己配置
（控制台「大模型配置」面板，或手写 data/llm.local.json，或环境变量）。
没有配置时 `LLMConfig.load()` 返回 None，上层自动降级为规则抽取。

配置优先级：环境变量 > data/llm.local.json：
  AI_MEMORY_LLM_BASE_URL   例如 https://api.openai.com/v1
  AI_MEMORY_LLM_API_KEY
  AI_MEMORY_LLM_MODEL      例如 gpt-4o-mini
  AI_MEMORY_LLM_TIMEOUT    默认 120（长正文摘要需要更久）
  AI_MEMORY_LLM_DISABLE    设为 1 可强制离线（测试用）

本地配置文件 data/llm.local.json：
  {"base_url": "https://xxx/v1", "api_key": "sk-...", "model": "xxx", "timeout": 120}
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

PROMPT_VERSION = "kg-extract-v1"
CONFIG_FILENAME = "llm.local.json"


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    timeout: float = 120.0
    temperature: float = 0.0

    @classmethod
    def from_env(cls) -> "LLMConfig | None":
        base = os.environ.get("AI_MEMORY_LLM_BASE_URL", "").strip()
        key = os.environ.get("AI_MEMORY_LLM_API_KEY", "").strip()
        model = os.environ.get("AI_MEMORY_LLM_MODEL", "").strip()
        if not (base and key and model):
            return None
        return cls(
            base_url=base.rstrip("/"),
            api_key=key,
            model=model,
            timeout=float(os.environ.get("AI_MEMORY_LLM_TIMEOUT", "120")),
        )

    @classmethod
    def from_file(cls, data_root: str | Path | None) -> "LLMConfig | None":
        if data_root is None:
            return None
        path = Path(data_root) / CONFIG_FILENAME
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        base = str(raw.get("base_url") or "").strip()
        key = str(raw.get("api_key") or "").strip()
        model = str(raw.get("model") or "").strip()
        if not (base and key and model):
            return None
        try:
            timeout = float(raw.get("timeout") or 120)
        except (TypeError, ValueError):
            timeout = 120.0
        return cls(base_url=base.rstrip("/"), api_key=key, model=model, timeout=timeout)

    @classmethod
    def load(cls, data_root: str | Path | None = None) -> "LLMConfig | None":
        """环境变量 > data/llm.local.json；都没有则返回 None（上层走规则抽取）。"""
        if os.environ.get("AI_MEMORY_LLM_DISABLE", "").strip().lower() in {"1", "true", "yes"}:
            return None
        return cls.from_env() or cls.from_file(data_root)


def load_with_source(data_root: str | Path | None = None) -> tuple[LLMConfig | None, str]:
    """返回 (配置, 来源)。来源：env / file / disabled / none。"""
    if os.environ.get("AI_MEMORY_LLM_DISABLE", "").strip().lower() in {"1", "true", "yes"}:
        return None, "disabled"
    env = LLMConfig.from_env()
    if env is not None:
        return env, "env"
    lined = LLMConfig.from_file(data_root)
    if lined is not None:
        return lined, "file"
    return None, "none"


def mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:3]}…{key[-4:]}"


def config_path(data_root: str | Path) -> Path:
    return Path(data_root) / CONFIG_FILENAME


def save_config(
    data_root: str | Path,
    base_url: str,
    api_key: str,
    model: str,
    timeout: float = 120.0,
) -> LLMConfig:
    """写入 data/llm.local.json。api_key 留空时保留已保存的密钥。"""
    base = (base_url or "").strip().rstrip("/")
    model = (model or "").strip()
    key = (api_key or "").strip()
    if not base:
        raise ValueError("请填写服务地址 base_url")
    if not base.startswith(("http://", "https://")):
        raise ValueError("base_url 需要以 http:// 或 https:// 开头")
    if not model:
        raise ValueError("请填写模型名称")
    path = config_path(data_root)
    if not key:
        existing = LLMConfig.from_file(data_root)
        if existing is None:
            raise ValueError("请填写 API Key")
        key = existing.api_key
    try:
        timeout_value = float(timeout or 120)
    except (TypeError, ValueError):
        raise ValueError("超时时间需要是数字") from None
    if not 5 <= timeout_value <= 600:
        raise ValueError("超时时间建议在 5~600 秒之间")
    payload = {
        "base_url": base,
        "api_key": key,
        "model": model,
        "timeout": timeout_value,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:  # 尽量收紧权限，仅当前用户可读
        os.chmod(path, 0o600)
    except OSError:
        pass
    return LLMConfig(base_url=base, api_key=key, model=model, timeout=timeout_value)


def clear_config(data_root: str | Path) -> bool:
    path = config_path(data_root)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ValueError(f"删除配置失败：{exc}") from None


def test_connection(config: LLMConfig, timeout: float = 30.0) -> tuple[bool, str]:
    """发一条极小的请求验证地址 / 密钥 / 模型是否可用。"""
    payload = {
        "model": config.model,
        "temperature": 0,
        "max_tokens": 8,
        "messages": [{"role": "user", "content": "ping"}],
    }
    headers = {
        "authorization": f"Bearer {config.api_key}",
        "content-type": "application/json",
    }
    try:
        resp = requests.post(
            f"{config.base_url}/chat/completions",
            headers=headers,
            json=payload,
            timeout=min(float(timeout or 30), 30),
        )
    except requests.Timeout:
        return False, "连接超时：检查网络或稍后重试"
    except requests.RequestException as exc:
        return False, f"连接失败：{exc}"
    if resp.status_code == 200:
        return True, f"连接正常（{config.model}）"
    hints = {
        401: "API Key 无效或已过期",
        403: "Key 没有该模型的权限",
        404: "base_url 或模型名不对（应形如 https://xxx/v1）",
        429: "请求过于频繁或额度不足",
    }
    hint = hints.get(resp.status_code)
    detail = resp.text[:200].replace("\n", " ")
    return False, f"HTTP {resp.status_code}{'：' + hint if hint else ''}｜{detail}"


def _extract_json(text: str) -> Any:
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, ch in enumerate(text):
        if ch not in "{[":
            continue
        try:
            obj, _ = decoder.raw_decode(text, index)
            if isinstance(obj, (dict, list)):
                return obj
        except json.JSONDecodeError:
            continue
    return None


class LLMClient:
    def __init__(self, config: LLMConfig, cache_dir: str | Path):
        self.config = config
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.calls = 0
        self.cache_hits = 0

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def chat_json(self, system: str, user: str) -> tuple[Any, str]:
        key = hashlib.sha1(
            f"{self.config.model}|{PROMPT_VERSION}|{system}|{user}".encode("utf-8")
        ).hexdigest()
        path = self._cache_path(key)
        if path.is_file():
            try:
                with path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                self.cache_hits += 1
                return data.get("parsed"), data.get("response", "")
            except (OSError, json.JSONDecodeError):
                pass

        payload = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_object"},
        }
        headers = {
            "authorization": f"Bearer {self.config.api_key}",
            "content-type": "application/json",
        }
        try:
            resp = requests.post(
                f"{self.config.base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=self.config.timeout,
            )
        except requests.RequestException as exc:
            return None, f"request error: {exc}"
        self.calls += 1
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:300]}"
        try:
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError) as exc:
            return None, f"响应结构异常: {exc}"

        parsed = _extract_json(content)
        with path.open("w", encoding="utf-8") as fh:
            json.dump(
                {
                    "key": key,
                    "model": self.config.model,
                    "prompt_version": PROMPT_VERSION,
                    "created_at": int(time.time()),
                    "response": content,
                    "parsed": parsed,
                    "usage": body.get("usage"),
                },
                fh,
                ensure_ascii=False,
            )
        return parsed, content
