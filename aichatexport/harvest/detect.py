"""客户端与环境侦测（方案书 3.2）。

只读探测：不修改客户端文件，不注入 DLL，不 hook 进程。
方案书里的路径是示例值，实际安装位置差异很大，这里做多候选 + glob 匹配。
"""

from __future__ import annotations

import glob
import json
import os
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ConfigError, expand_path, load_product_config


@dataclass
class ClientInfo:
    product: str
    display_name: str
    engine: str
    profile: Path | None = None
    profile_exists: bool = False
    indexeddb: list[str] = field(default_factory=list)
    local_storage: str | None = None
    cookies: str | None = None
    local_state: str | None = None
    version: str | None = None
    app_bound_encryption: bool | None = None
    running: bool = False
    cdp_port: int = 9222
    cdp_open: bool = False
    install_path: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = self.__dict__.copy()
        data["profile"] = str(self.profile) if self.profile else None
        return data


def _first_existing(candidates: list[str]) -> Path | None:
    for raw in candidates:
        path = expand_path(raw)
        if str(path) and path.is_dir():
            return path
    return None


def _find_child(base: Path, patterns: list[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        for hit in glob.glob(str(base / pattern)):
            path = Path(hit)
            if path.is_dir() and path not in found:
                found.append(path)
    return found


def _read_text(path: Path, limit: int = 200) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()[:limit]
    except OSError:
        return None


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def is_process_running(names: list[str]) -> bool:
    if os.name != "nt" or not names:
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        ).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False
    return any(name.lower() in out for name in names)


def _registry_install_path(cfg: dict[str, Any]) -> str | None:
    """候选路径都找不到时，从卸载注册表回退（自定义安装目录也能识别）。"""
    if os.name != "nt":
        return None
    try:
        import winreg
    except ImportError:
        return None

    def read(entry: Any, name: str) -> str | None:
        try:
            value = winreg.QueryValueEx(entry, name)[0]
        except OSError:
            return None
        text = str(value).strip()
        return text or None

    def icon_path(raw: str | None) -> str | None:
        if not raw:
            return None
        path = raw.strip().strip('"')
        if "," in path:  # DisplayIcon 常带 ",0" 的图标索引
            head, tail = path.rsplit(",", 1)
            if tail.strip().lstrip("-").isdigit():
                path = head.strip().strip('"')
        return path or None

    launch = cfg.get("launch") or {}
    exe_names = {
        str(name).lower()
        for name in (launch.get("process_names") or [])
        if str(name).lower().endswith(".exe")
    }
    display_name = str(cfg.get("display_name") or "").strip().lower()
    subkey = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as root:
                count = winreg.QueryInfoKey(root)[0]
                for index in range(count):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as entry:
                            display = (read(entry, "DisplayName") or "").lower()
                            icon = icon_path(read(entry, "DisplayIcon"))
                            location = read(entry, "InstallLocation")
                    except OSError:
                        continue
                    exe = icon if icon and icon.lower().endswith(".exe") else None
                    # 进程名命中 DisplayIcon 算强匹配；显示名只做完整相等匹配，避免短名误伤其他软件
                    if not (exe and Path(exe).name.lower() in exe_names):
                        if not display_name or display != display_name:
                            continue
                    if exe and Path(exe).is_file():
                        return exe
                    # 没有 InstallLocation 时，用图标所在目录（有的客户端 DisplayIcon 指向 .ico）
                    bases = [Path(location)] if location else ([Path(icon).parent] if icon else [])
                    for base in bases:
                        try:
                            subdirs = [base] + [p for p in base.iterdir() if p.is_dir()]
                        except OSError:
                            continue
                        for folder in subdirs:
                            for name in sorted(exe_names):
                                candidate = folder / name
                                if candidate.is_file():
                                    return str(candidate)
        except OSError:
            continue
    return None


def find_install_path(cfg: dict[str, Any]) -> str | None:
    launch = cfg.get("launch") or {}
    candidates = launch.get("install_candidates") or []
    for raw in candidates:
        path = expand_path(raw)
        if path.is_file():
            return str(path)
    return _registry_install_path(cfg)


def detect_product(product: str, cfg: dict[str, Any] | None = None, config_dir: str | None = None) -> ClientInfo:
    cfg = cfg or load_product_config(product, config_dir)
    info = ClientInfo(
        product=product,
        display_name=str(cfg.get("display_name") or product),
        engine=str(cfg.get("engine") or ("webview2" if product == "yuanbao" else "chromium")),
    )
    profile = _first_existing(list(cfg.get("profiles") or []))
    if profile is None:
        info.warnings.append("未找到客户端 profile 目录（可能未安装，或安装在自定义路径）")
        info.cdp_port = int((cfg.get("launch") or {}).get("cdp_port") or 9222)
        info.running = is_process_running((cfg.get("launch") or {}).get("process_names") or [])
        info.cdp_open = is_port_open(info.cdp_port)
        info.install_path = find_install_path(cfg)
        return info

    info.profile = profile
    info.profile_exists = True
    cache_cfg = cfg.get("cache") or {}

    idb_patterns = list(cache_cfg.get("indexeddb_patterns") or ["IndexedDB/*.indexeddb.leveldb"])
    info.indexeddb = [str(p) for p in _find_child(profile, idb_patterns)]

    ls_pattern = cache_cfg.get("local_storage_pattern") or "Local Storage/leveldb"
    ls_path = profile / ls_pattern
    info.local_storage = str(ls_path) if ls_path.is_dir() else None

    for candidate in (profile / "Network" / "Cookies", profile / "Cookies"):
        if candidate.is_file():
            info.cookies = str(candidate)
            break

    local_state = profile.parent / "Local State"
    if local_state.is_file():
        info.local_state = str(local_state)
        try:
            data = json.loads(local_state.read_text(encoding="utf-8", errors="ignore"))
            os_crypt = data.get("os_crypt") or {}
            info.app_bound_encryption = bool(os_crypt.get("app_bound_encrypted_key"))
        except (OSError, json.JSONDecodeError):
            info.warnings.append("Local State 解析失败")
    else:
        info.warnings.append("缺少 Local State，L1 cookie 解密不可用，请走 CDP")

    for version_file in (profile.parent / "Last Version", profile / "Last Version"):
        text = _read_text(version_file)
        if text:
            info.version = text
            break
    if not info.version:
        info.version = _read_text(profile.parent / "Last Browser", 80)

    launch = cfg.get("launch") or {}
    info.cdp_port = int(launch.get("cdp_port") or 9222)
    info.running = is_process_running(launch.get("process_names") or [])
    info.cdp_open = is_port_open(info.cdp_port)
    info.install_path = find_install_path(cfg)

    if info.app_bound_encryption:
        info.warnings.append("检测到 app_bound_encrypted_key：DPAPI 解不出 cookie，必须走 CDP")
    if info.running and info.indexeddb:
        info.warnings.append("客户端正在运行，L2 读取前必须先退出，否则 LevelDB 可能撕裂")
    return info


def detect_all(config_dir: str | None = None) -> list[ClientInfo]:
    from ..config import list_products

    out: list[ClientInfo] = []
    for product in list_products(config_dir) or ["yuanbao", "doubao"]:
        try:
            out.append(detect_product(product, config_dir=config_dir))
        except ConfigError as exc:  # 配置缺失不影响其他产品
            info = ClientInfo(product=product, display_name=product, engine="unknown")
            info.warnings.append(str(exc))
            out.append(info)
    return out


def launch_with_debug_port(product: str, cfg: dict[str, Any], port: int | None = None) -> subprocess.Popen:
    """按方案书 3.3.1 启动客户端（不修改任何二进制）。

    WebView2 用环境变量，Chromium/Electron 用启动参数。
    """
    launch = cfg.get("launch") or {}
    configured = int(launch.get("cdp_port") or 9222)
    port = int(port or configured)
    exe = find_install_path(cfg)
    if not exe:
        raise ConfigError(f"{product}: 找不到可执行文件，请手动启动并加 --remote-debugging-port={port}")

    env = os.environ.copy()
    webview_env = launch.get("webview2_env") or {}
    for key, value in webview_env.items():
        env[key] = str(value).replace(str(configured), str(port))

    args = [exe]
    for arg in launch.get("cdp_args") or []:
        args.append(str(arg).replace(str(configured), str(port)))

    return subprocess.Popen(args, env=env)
