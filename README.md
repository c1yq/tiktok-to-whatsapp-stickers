# TikTok to WhatsApp Stickers

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)

A fast, minimal local web app that automatically scans your TikTok Messages chats, converts all captured stickers (static, animated, GIF, and video stickers) into WhatsApp-ready `.webp` stickers, and **automatically adds them to your WhatsApp Favorite Stickers on PC** via WhatsApp Web — syncing straight to your phone with zero phone apps required.

---

## Features

- **100% Automatic PC → WhatsApp Favorites Sync**:
  - Connects to **WhatsApp Web (`web.whatsapp.com`)** in a persistent Chromium window (scan QR once).
  - Sends both **static and animated `.webp`** stickers directly to your private **"Message Yourself"** chat using [`@wppconnect/wa-js`](https://github.com/wppconnect-team/wa-js).
  - **Automatically adds every sent sticker to your Favorite Stickers** (which WhatsApp Multi-Device syncs straight to your iPhone/Android Favorites tray).
  - Tracks synced stickers so re-running never duplicates stickers.
- **Fast Auto-Scroll & Parallel TikTok Capture**:
  - **Auto-Scroll Chat**: Rapidly scrolls upward through any open TikTok chat and captures every sticker automatically.
  - **Scan All Chats**: Automatically steps through every conversation in your TikTok Messages sidebar and scrolls each one.
  - **Drag-and-Drop Fallback**: Drop local `.webp`, `.gif`, `.png`, `.mp4`, or `.zip` files anywhere on the page.
- **WhatsApp-Compliant Conversion (Parallelized)**:
  - **Static stickers**: `512×512` transparent `.webp`, adaptively compressed to **≤ 100 KB**, with WhatsApp EXIF metadata.
  - **Animated stickers**: `512×512` transparent-padded animated `.webp`, looping, ≤ 10s, adaptively compressed to **≤ 500 KB**, with WhatsApp EXIF metadata.
- **Backup `.wastickers` Packs**: Also saves ready-to-import `.wastickers` packs (up to 30 stickers per pack, named `github.com/c1yq/tiktok-to-whatsapp-stickers`) in your **Downloads** folder.
- **Zero External FFmpeg Setup**: Bundles FFmpeg automatically via `imageio-ffmpeg`.
- **100% Local & Private**: Runs locally on `http://127.0.0.1:8765`. Your TikTok & WhatsApp browser profiles stay local in `data/` (git-ignored).

---

## Quick Start

### Option 1: Single Windows Executable (Easiest — No Python Required)
1. Download **`TikTokToWhatsAppStickers.exe`** from [GitHub Releases](https://github.com/c1yq/tiktok-to-whatsapp-stickers/releases).
2. Double-click it — it opens automatically in your browser at `http://127.0.0.1:8765` and uses your existing Chrome or Microsoft Edge (no extra installs needed).

*(To build the `.exe` yourself locally on Windows, just double-click `build_exe.bat` — it outputs `dist\TikTokToWhatsAppStickers.exe`.)*

### Option 2: Run from Source (Windows / macOS / Linux)
Requires **Python 3.10+** on your `PATH`.

**Windows:** double-click `start.bat`.

**macOS / Linux:**
```bash
chmod +x start.sh
./start.sh
```

Or run manually on any OS:
```bash
python -m venv venv
# Windows: venv\Scripts\activate
# macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python run.py
```

The web UI opens automatically at `http://127.0.0.1:8765`.

---

## How to Use

1. Click **Connect TikTok** — log into `tiktok.com/messages`, open a chat, and click **Auto-Scroll Chat** (or **Scan All Chats**).
   > **Tip for Favorite Stickers:** TikTok Web on PC does not show your mobile app's Favorites sticker tab. To export favorite stickers you haven't sent yet, send them to any chat on the TikTok mobile app first, then open that chat on PC and click **Auto-Scroll Chat**.
2. Click **Connect WhatsApp** and scan the QR code once in the Chromium window.
3. Click **Sync to WhatsApp Favorites** — every sticker is converted, sent to your private *Message Yourself* chat, and automatically added to your WhatsApp **Favorite Stickers** (syncing to your phone automatically).

### Where Files Are Saved
Converted stickers and backup packs are saved in your **Downloads** folder:
```text
~/Downloads/tiktok-to-whatsapp-stickers/
├── whatsapp_packs/      # Backup .wastickers packs (for Sticker Maker Studio / Sticker Maker)
└── whatsapp_stickers/   # Individual 512x512 WhatsApp .webp files
```
*(Override the save location with the `TIKTOK_STICKER_OUTPUT_DIR` environment variable if needed.)*

### Optional: Manual Pack Import on Phone
If you prefer importing `.wastickers` packs manually instead of WhatsApp Web sync:
- **iOS**: Install **Sticker Maker Studio** (by Tamara Vandaryan), send a `.wastickers` file from `Downloads/tiktok-to-whatsapp-stickers/whatsapp_packs/` to your phone, open it in Sticker Maker Studio, and tap **Add to WhatsApp**.
- **Android**: Use **Sticker Maker** for `.wastickers` packs, or **Personal Stickers for WhatsApp** for the `whatsapp_stickers/` folder.

---

## Running Tests

```bash
pytest -v
```

---

## License

MIT License — see [LICENSE](LICENSE).
