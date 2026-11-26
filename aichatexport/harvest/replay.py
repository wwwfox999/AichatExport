"""L1：凭证重放（方案书 3.4）。

补齐方案书里的三个实际问题：
 1. cookie 加密格式随 Chromium 版本变化：v10/v11 是 AES-GCM，v20 是应用绑定（解不出），
    Chrome 130+ 还会在明文前加 32 字节 host hash —— 直接 decode 会得到乱码前缀。
 2. 只删 header 名里带 sign/token 的项做签名探测不够；真实签名常常叫 x-xxx 或藏在 query 里。
    这里按配置清单逐个摘，并对比响应体长度，避免"删了也没报错但返回空"的假阴性。
 3. 重放需要和真实客户端一致的 UA / Referer / sec-ch-ua，否则同样会被风控。
    因此 headers 优先从 sniff 捕获结果里取。
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import requests

from ..config import DataLayout, load_product_config
from .adapters import get_adapter
from .cdp import CapturedRequest, RequestTemplate
from .runner import HarvestError, HarvestReport, HarvestRunner, Response, Transport

try:  # Windows 专用
    import ctypes.wintypes as wt
except (ImportError, ValueError):  # pragma: no cover
    wt = None  # type: ignore


DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
)


class CookieError(RuntimeError):
    pass


class AppBoundCookieError(CookieError):
    pass


# --------------------------------------------------------------------- DPAPI
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_unprotect(blob: bytes) -> bytes:
    if os.name != "nt":
        raise CookieError("DPAPI 仅 Windows 可用")
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_bool

    buffer = ctypes.create_string_buffer(blob, len(blob))
    in_blob = _DataBlob(len(blob), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
    )
    if not ok:
        raise CookieError("CryptUnprotectData 失败（可能不是同一用户 / 被应用绑定加密）")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def local_state_path(profile: Path) -> Path | None:
    for candidate in (profile.parent / "Local State", profile / "Local State"):
        if candidate.is_file():
            return candidate
    return None


def local_state_key(profile: str | Path) -> bytes:
    path = local_state_path(Path(profile))
    if path is None:
        raise CookieError(f"找不到 Local State: {profile}")
    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        state = json.load(fh)
    os_crypt = state.get("os_crypt") or {}
    if os_crypt.get("app_bound_encrypted_key"):
        raise AppBoundCookieError(
            "检测到 app_bound_encrypted_key（Chrome 127+ 应用绑定加密），DPAPI 无法解密；"
            "请改用 CDP（L0）取 cookie"
        )
    raw = os_crypt.get("encrypted_key")
    if not raw:
        raise CookieError("Local State 里没有 os_crypt.encrypted_key")
    blob = base64.b64decode(raw)
    if blob[:5] == b"DPAPI":
        blob = blob[5:]
    return dpapi_unprotect(blob)


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover
        raise CookieError("解密 cookie 需要 cryptography：pip install cryptography") from exc
    return AESGCM


def _strip_host_hash(plain: bytes) -> bytes:
    """Chrome 130+ 在明文前追加 32 字节 SHA256(host_key)。"""
    if len(plain) <= 32:
        return plain
    head, tail = plain[:32], plain[32:]
    try:
        head.decode("utf-8")
        return plain
    except UnicodeDecodeError:
        pass
    try:
        tail.decode("utf-8")
        return tail
    except UnicodeDecodeError:
        return plain


def decrypt_cookie_value(blob: bytes, key: bytes) -> str:
    if not blob:
        return ""
    if blob[:3] == b"v20":
        raise AppBoundCookieError("v20 前缀是应用绑定加密，必须走 CDP")
    if blob[:3] in (b"v10", b"v11"):
        nonce, payload = blob[3:15], blob[15:]
        if len(payload) < 16:
            return ""
        AESGCM = _aesgcm()
        try:
            plain = AESGCM(key).decrypt(nonce, payload, None)
        except Exception as exc:
            raise CookieError(f"AES-GCM 解密失败: {exc}") from exc
        return _strip_host_hash(plain).decode("utf-8", "ignore")
    # 老版本或部分 Electron 直接 DPAPI
    return dpapi_unprotect(blob).decode("utf-8", "ignore")


# ------------------------------------------------------------------- cookies
@dataclass
class Cookie:
    name: str
    value: str
    domain: str = ""
    path: str = "/"
    secure: bool = False
    http_only: bool = False
    expires: int | None = None


def _domain_match(host_key: str, domains: Iterable[str]) -> bool:
    host = host_key.lstrip(".").lower()
    for domain in domains:
        target = str(domain).lstrip(".").lower()
        if host == target or host.endswith("." + target):
            return True
    return False


def read_cookies(profile: str | Path, domains: Iterable[str]) -> list[Cookie]:
    """复制一份 Cookie 数据库再读，避免占用锁。"""
    profile = Path(profile)
    db = profile / "Network" / "Cookies"
    if not db.is_file():
        db = profile / "Cookies"
    if not db.is_file():
        raise CookieError(f"找不到 Cookies 数据库: {profile}")

    key = local_state_key(profile)
    with tempfile.TemporaryDirectory(prefix="aichatexport-cookies-") as tmp:
        copy = Path(tmp) / "Cookies"
        shutil.copy2(db, copy)
        for suffix in ("-wal", "-shm"):
            extra = db.with_name(db.name + suffix)
            if extra.is_file():
                shutil.copy2(extra, copy.with_name(copy.name + suffix))
        conn = sqlite3.connect(str(copy))
        try:
            rows = conn.execute(
                "SELECT host_key, name, encrypted_value, value, path, is_secure, is_httponly, expires_utc FROM cookies"
            ).fetchall()
        finally:
            conn.close()

    cookies: list[Cookie] = []
    for host_key, name, enc, value, path, secure, http_only, expires in rows:
        if not _domain_match(host_key, domains):
            continue
        if not value and enc:
            try:
                value = decrypt_cookie_value(bytes(enc), key)
            except AppBoundCookieError:
                raise
            except CookieError:
                continue
        if not value:
            continue
        cookies.append(
            Cookie(
                name=name,
                value=value,
                domain=host_key,
                path=path or "/",
                secure=bool(secure),
                http_only=bool(http_only),
                expires=int(expires / 1_000_000 - 11644473600) if expires else None,
            )
        )
    return cookies


def cookies_via_cdp(context: Any, domains: Iterable[str] = ()) -> list[Cookie]:
    """Playwright context.cookies() 天然包含 httpOnly，且不受应用绑定加密影响。"""
    raw = context.cookies() or []
    out = []
    for item in raw:
        domain = item.get("domain") or ""
        if domains and not _domain_match(domain, domains):
            continue
        out.append(
            Cookie(
                name=item.get("name", ""),
                value=item.get("value", ""),
                domain=domain,
                path=item.get("path", "/"),
                secure=bool(item.get("secure")),
                http_only=bool(item.get("httpOnly")),
                expires=int(item["expires"]) if item.get("expires", -1) > 0 else None,
            )
        )
    return out


def cookie_header(cookies: Iterable[Cookie]) -> str:
    return "; ".join(f"{c.name}={c.value}" for c in cookies if c.name)


def cookies_from_running_client(
    product: str,
    config_dir: str | None,
    domains: Iterable[str] = (),
    port: int | None = None,
) -> list[Cookie]:
    """调试端口开放时，直接从运行中的客户端取 cookie。

    Chrome 127+ 的 app_bound 加密解不出来，但 CDP 里的 context.cookies()
    拿到的是明文，不受加密格式影响。
    """
    from . import cdp
    from .detect import detect_product

    info = detect_product(product, config_dir=config_dir)
    port = int(port or info.cdp_port)
    if not info.cdp_open:
        return []
    p, browser, page = cdp.connect(port, product)
    try:
        return cookies_via_cdp(page.context, domains)
    finally:
        try:
            browser.close()
        finally:
            p.stop()


# ---------------------------------------------------------------- 请求头模板
def load_capture(path: str | Path) -> list[CapturedRequest]:
    path = Path(path)
    if not path.is_file():
        raise CookieError(f"找不到 sniff 结果: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    out = []
    for item in data:
        out.append(
            CapturedRequest(
                method=item.get("method", "GET"),
                url=item.get("url", ""),
                resource_type=item.get("resource_type", "xhr"),
                headers=item.get("headers") or {},
                post_data=item.get("post_data"),
                status=item.get("status"),
                response_text=item.get("response_text"),
                content_type=item.get("content_type"),
            )
        )
    return out


def template_from_capture(
    captures: list[CapturedRequest], path_contains: str = "", fallback_url: str = ""
) -> RequestTemplate:
    if not captures:
        return RequestTemplate(url=fallback_url, method="GET", headers={"user-agent": DEFAULT_UA})
    chosen = None
    for item in captures:
        if path_contains and path_contains in item.url:
            chosen = item
            break
    chosen = chosen or max(captures, key=lambda c: len(c.headers or {}))
    return RequestTemplate.from_capture(chosen.url, chosen.method, chosen.headers or {}, chosen.post_data)


# ------------------------------------------------------------------ 签名探测
@dataclass
class ProbeResult:
    verdict: str
    baseline_status: int
    required_headers: list[str] = field(default_factory=list)
    details: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def probe_signature(
    session: requests.Session,
    url: str,
    headers: dict[str, str] | None = None,
    candidates: Iterable[str] = (),
) -> ProbeResult:
    """方案书 3.4.3 的可执行版：逐个摘头并对比状态码 + 响应体长度。"""
    base_headers = dict(headers or {})
    base = session.get(url, headers=base_headers, timeout=20)
    payload = {"status": base.status_code, "len": len(base.content), "removed": None}
    details = [payload]
    if base.status_code != 200:
        return ProbeResult("unknown", base.status_code, details=details)

    required: list[str] = []
    for name in candidates:
        match = next((k for k in base_headers if k.lower() == name.lower()), None)
        if not match:
            continue
        trial_headers = {k: v for k, v in base_headers.items() if k != match}
        try:
            resp = session.get(url, headers=trial_headers, timeout=20)
        except requests.RequestException as exc:
            details.append({"remove": match, "error": str(exc)})
            continue
        detail = {
            "remove": match,
            "status": resp.status_code,
            "len": len(resp.content),
            "removed": True,
        }
        details.append(detail)
        # 状态变化 或 返回体为空（200 但空数据也是签名失败的典型表现）
        if resp.status_code != 200 or (resp.status_code == 200 and len(resp.content) < 20):
            required.append(match)

    verdict = "签名必需: " + ", ".join(required) if required else "L1 可用（未发现强签名）"
    return ProbeResult(verdict, base.status_code, required, details)


# ------------------------------------------------------------------- transport
class ReplayTransport:
    name = "replay"

    def __init__(
        self,
        cookies: Iterable[Cookie] = (),
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ):
        self.session = requests.Session()
        for cookie in cookies:
            self.session.cookies.set(cookie.name, cookie.value, domain=cookie.domain, path=cookie.path)
        self.headers = {k: v for k, v in (headers or {}).items() if k.lower() != "cookie"}
        self.headers.setdefault("user-agent", DEFAULT_UA)
        self.timeout = timeout

    def request(self, method: str, url: str, params: dict[str, Any] | None = None, body: Any = None) -> Response:
        data = None
        headers = dict(self.headers)
        if body is not None:
            data = body if isinstance(body, (str, bytes)) else json.dumps(body, ensure_ascii=False)
            headers.setdefault("content-type", "application/json")
        try:
            resp = self.session.request(
                method.upper(), url, params=params, data=data, headers=headers, timeout=self.timeout
            )
        except requests.RequestException as exc:
            return Response(status=0, text=str(exc), url=url)
        parsed = None
        if "json" in (resp.headers.get("content-type") or ""):
            try:
                parsed = resp.json()
            except ValueError:
                parsed = None
        return Response(status=resp.status_code, text=resp.text, payload=parsed, url=resp.url)

    def close(self) -> None:
        self.session.close()


def harvest(
    product: str,
    data_root: str | Path,
    config_dir: str | None = None,
    profile: str | Path | None = None,
    capture_file: str | Path | None = None,
    limit: int | None = None,
    probe: bool = False,
    resume: bool = True,
    stop_event: threading.Event | None = None,
) -> HarvestReport:
    from .detect import detect_product

    cfg = load_product_config(product, config_dir)
    adapter = get_adapter(product, cfg, config_dir)
    if profile is None:
        info = detect_product(product, cfg, config_dir)
        if not info.profile:
            raise CookieError("没有找到客户端 profile，无法读取 cookie")
        profile = info.profile

    domains = (cfg.get("auth") or {}).get("cookie_domains") or [""]
    try:
        cookies = read_cookies(profile, domains)
    except CookieError as exc:
        # 应用绑定加密 / DPAPI 失败时，改用运行中客户端的 CDP cookie
        cookies = cookies_from_running_client(product, config_dir, domains)
        if not cookies:
            raise CookieError(
                f"{exc}；调试端口未开放，无法经 CDP 取 cookie（先用 launch 带端口启动客户端）"
            ) from exc
    if not cookies:
        raise CookieError("没有读到任何 cookie，可能已退出登录")

    headers: dict[str, str] = {}
    if capture_file:
        template = template_from_capture(load_capture(capture_file), fallback_url=adapter.base_url)
        headers = dict(template.headers)
    headers.setdefault("referer", str((cfg.get("web") or {}).get("origin") or adapter.base_url) + "/")

    transport = ReplayTransport(cookies, headers)
    adapter.collect_method = "replay"

    if probe:
        sample = adapter.list_url(None, int(getattr(adapter, "page_size", 30)))
        result = probe_signature(
            transport.session,
            sample,
            headers=transport.headers,
            candidates=(cfg.get("auth") or {}).get("signature_headers") or (),
        )
        if "L1 可用" not in result.verdict:
            raise HarvestError(f"签名探测未通过：{result.verdict}（建议改用 L0 CDP）")

    runner = HarvestRunner(adapter, transport, DataLayout(data_root), resume=resume, stop_event=stop_event)
    variants = [
        str(item.get("path"))
        for item in (cfg.get("api") or {}).get("list_variants") or []
        if isinstance(item, dict) and item.get("path")
    ]
    return runner.run(max_conversations=limit, variants=variants)
