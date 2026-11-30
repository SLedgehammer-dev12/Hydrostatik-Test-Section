from __future__ import annotations

import argparse
import multiprocessing
import socket
import sys
import threading
import webbrowser

import uvicorn

from backend.main import app


def _pick_free_port(host: str, preferred_port: int) -> int:
    for candidate in range(preferred_port, preferred_port + 31):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return preferred_port


def main() -> None:
    parser = argparse.ArgumentParser(description="HydroSection yerel web uygulaması")
    parser.add_argument("--host", default="127.0.0.1", help="Varsayılan: 127.0.0.1 (yalnızca yerel)")
    parser.add_argument("--port", type=int, default=8090, help="Varsayılan: 8090")
    parser.add_argument("--no-browser", action="store_true", help="Tarayıcıyı otomatik açma")
    args = parser.parse_args()

    port = _pick_free_port(args.host, args.port)
    if not args.no_browser:
        url = f"http://{args.host}:{port}"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    uvicorn_kwargs: dict = {"host": args.host, "port": port, "reload": False}
    if getattr(sys, "frozen", False) and (sys.stdout is None or sys.stderr is None):
        uvicorn_kwargs["log_config"] = None

    uvicorn.run(app, **uvicorn_kwargs)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
