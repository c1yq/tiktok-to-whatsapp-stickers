"""Launcher for TikTok to WhatsApp Stickers (works from source and frozen .exe)."""
from __future__ import annotations

import socket
import threading
import time
import webbrowser

import uvicorn

from backend.app import app

HOST = "127.0.0.1"
PORT = 8765


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _open_browser() -> None:
    time.sleep(1.1)
    webbrowser.open(f"http://{HOST}:{PORT}")


def main() -> None:
    url = f"http://{HOST}:{PORT}"
    if _is_port_in_use(HOST, PORT):
        print(f"TikTok to WhatsApp Stickers is already running at {url}. Opening browser...")
        webbrowser.open(url)
        return

    print("=" * 56)
    print("  TikTok to WhatsApp Stickers")
    print(f"  Open in browser: {url}")
    print("  Close this window anytime to stop the app.")
    print("=" * 56)

    threading.Thread(target=_open_browser, daemon=True).start()
    uvicorn.run(app, host=HOST, port=PORT, reload=False, log_level="warning")


if __name__ == "__main__":
    main()
