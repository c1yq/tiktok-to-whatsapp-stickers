"""Launcher for the TikTok to WhatsApp Sticker & GIF Converter."""
import threading
import time
import webbrowser

import uvicorn


HOST = "127.0.0.1"
PORT = 8765


def _open_browser() -> None:
    time.sleep(1.2)
    webbrowser.open(f"http://{HOST}:{PORT}")


def main() -> None:
    print(f"Starting TikTok -> WhatsApp Sticker Converter on http://{HOST}:{PORT}")
    threading.Thread(target=_open_browser, daemon=True).start()
    uvicorn.run("backend.app:app", host=HOST, port=PORT, reload=False)


if __name__ == "__main__":
    main()
