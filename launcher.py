"""便携启动器：双击 start.bat 后由它启动本地 Web 控制台。

不依赖命令行参数，也不要求用户懂 Python：
1. 若已有实例在运行，直接打开浏览器；
2. 否则选一个可用端口，启动服务并自动打开浏览器；
3. 关闭窗口即退出（数据保存在程序目录的 data/，不可写时退回 %LOCALAPPDATA%）。
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
RUN_FILE = BASE / ".run-port"
PREFERRED_PORT = 8765


def _opener():
    # 不走系统代理，避免 localhost 被代理拦掉
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def console_alive(port: int, timeout: float = 0.8) -> bool:
    if port <= 0:
        return False
    try:
        with _opener().open(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def read_running_port(base: Path = BASE) -> int | None:
    path = base / ".run-port"
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def pick_port(preferred: int = PREFERRED_PORT) -> int:
    """优先用 8765，被占用则让系统分配一个空闲端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def pick_data_root(base: Path = BASE) -> Path:
    """优先写在程序目录；没有写权限时退回用户目录。"""
    candidate = base / "data"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return candidate
    except OSError:
        fallback = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AIchatExport" / "data"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _banner(data_root: Path, url: str) -> None:
    line = "=" * 62
    print(line)
    print(" AIchatExport 本地控制台")
    print(line)
    print(f" 访问地址：{url}")
    print(f" 数据目录：{data_root}")
    print("")
    print(" 使用步骤：")
    print("   1. 先完全退出元宝 / 豆包 / ima / 千问（包括托盘图标）")
    print("   2. 浏览器里点「侦测客户端」→「开始采集」(cache；ima/千问在线采集选 replay)")
    print("   3. 依次点「归一化 → 知识汇总 → 生成脑图 → 导出对话」")
    print("")
    print(" 关闭此窗口即退出程序。数据只保存在本机。")
    print(line)
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--port", type=int, default=0, help="0 表示自动选择")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data-root", default=None)
    args = parser.parse_args(argv)

    # 已有实例：直接打开，不再起第二个服务
    running = read_running_port()
    if running and console_alive(running):
        url = f"http://127.0.0.1:{running}/"
        print(f"控制台已在运行：{url}")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    data_root = Path(args.data_root).resolve() if args.data_root else pick_data_root(BASE)
    port = args.port or pick_port()

    sys.path.insert(0, str(BASE))
    try:
        from aichatexport.server import serve
    except ImportError:
        print("缺少程序文件：请确认 aichatexport 目录与 launcher.py 在同一文件夹。")
        return 2

    url = f"http://127.0.0.1:{port}/"
    _banner(data_root, url)
    try:
        RUN_FILE.write_text(str(port), encoding="utf-8")
    except OSError:
        pass
    try:
        serve(
            data_root=data_root,
            port=port,
            open_browser=not args.no_browser,
        )
    finally:
        try:
            RUN_FILE.unlink()
        except OSError:
            pass
    print("\n服务已停止，可以关闭窗口。")
    time.sleep(0.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
