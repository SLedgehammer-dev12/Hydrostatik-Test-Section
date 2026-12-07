from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO

import uvicorn

from backend.main import app
from section_engine.parsers.dwg_dxf_parser import find_dwg2dxf_binary
from section_engine.version import APP_VERSION

_STDIO_LOG_STREAM: TextIO | None = None
_STDIN_NULL_STREAM: TextIO | None = None


def _harden_windows_process() -> None:
    """Suppress Windows critical error modals and bypass local loopback proxies."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = getattr(ctypes, "windll", None) and ctypes.windll.kernel32  # type: ignore[attr-defined]
        if kernel32 is not None:
            kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    except Exception:
        pass
    os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
    os.environ.setdefault("no_proxy", "127.0.0.1,localhost")


def _log_file_path() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Logs" / "HydroSection"
    elif sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        root = Path(local_app) if local_app else Path.home() / "AppData" / "Local"
        base = root / "HydroSection" / "logs"
    else:
        base = Path.home() / ".local" / "state" / "HydroSection"
    return base / "hydrosection.log"


def _configure_logging() -> Path:
    global _STDIO_LOG_STREAM, _STDIN_NULL_STREAM
    log_path = _log_file_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if getattr(sys, "frozen", False):
            if sys.stdout is None or sys.stderr is None:
                stdio_path = log_path.with_name("stdio.log")
                stream = open(stdio_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
                _STDIO_LOG_STREAM = stream
                if sys.stdout is None:
                    sys.stdout = stream
                if sys.stderr is None:
                    sys.stderr = stream
            if sys.stdin is None:
                stdin_stream = open(os.devnull, "r", encoding="utf-8")  # noqa: SIM115
                _STDIN_NULL_STREAM = stdin_stream
                sys.stdin = stdin_stream
        root_logger = logging.getLogger()
        if not any(isinstance(h, RotatingFileHandler) for h in root_logger.handlers):
            handler = RotatingFileHandler(
                log_path,
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(
                logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
            )
            root_logger.addHandler(handler)
            if root_logger.level == logging.NOTSET:
                root_logger.setLevel(logging.INFO)
    except OSError:
        # Log klasörüne yazılamasa bile masaüstü açılışı kesilmez.
        pass
    return log_path


def _pick_free_port(host: str, preferred_port: int) -> int:
    for candidate in range(preferred_port, preferred_port + 31):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return preferred_port


def _is_hydrosection_running(host: str, port: int, timeout_s: float = 0.5) -> bool:
    url = f"http://{host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) != 200:
                return False
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
            return isinstance(data, dict) and data.get("status") == "ok"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _can_reuse_running_instance(host: str, port: int, timeout_s: float = 0.5) -> bool:
    """Reuse an already-running server only if its version and DWG capability match this binary."""
    url = f"http://{host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) != 200:
                return False
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
            if not isinstance(data, dict) or data.get("status") != "ok":
                return False
            if data.get("version") != APP_VERSION:
                return False
            return bool(data.get("dwg2dxf")) or find_dwg2dxf_binary() is None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _wait_for_health(
    host: str,
    port: int,
    timeout_s: float = 15.0,
    interval_s: float = 0.25,
) -> bool:
    deadline = time.monotonic() + max(timeout_s, 0.1)
    while time.monotonic() < deadline:
        if _is_hydrosection_running(host, port, timeout_s=min(0.5, interval_s)):
            return True
        time.sleep(interval_s)
    return _is_hydrosection_running(host, port, timeout_s=0.5)


def _open_browser_when_ready(host: str, port: int, timeout_s: float = 15.0) -> None:
    _wait_for_health(host, port, timeout_s=timeout_s)
    webbrowser.open(f"http://{host}:{port}")


def main() -> None:
    parser = argparse.ArgumentParser(description="HydroSection yerel web uygulaması")
    parser.add_argument("--host", default="127.0.0.1", help="Varsayılan: 127.0.0.1 (yalnızca yerel)")
    parser.add_argument("--port", type=int, default=8090, help="Varsayılan: 8090")
    parser.add_argument("--no-browser", action="store_true", help="Tarayıcıyı otomatik açma")
    parser.add_argument(
        "--new-instance",
        action="store_true",
        help="Çalışan oturumu yeniden kullanmak yerine yeni yerel örnek başlat",
    )
    args = parser.parse_args()

    had_no_stdio = sys.stdout is None or sys.stderr is None
    _harden_windows_process()
    _configure_logging()

    if not args.new_instance and _can_reuse_running_instance(args.host, args.port):
        if not args.no_browser:
            webbrowser.open(f"http://{args.host}:{args.port}")
        return

    port = _pick_free_port(args.host, args.port)
    if not args.no_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(args.host, port),
            daemon=True,
        ).start()

    uvicorn_kwargs: dict = {"host": args.host, "port": port, "reload": False}
    if getattr(sys, "frozen", False) and had_no_stdio:
        uvicorn_kwargs["log_config"] = None

    uvicorn.run(app, **uvicorn_kwargs)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
