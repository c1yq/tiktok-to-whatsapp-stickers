"""FastAPI backend for TikTok to WhatsApp Sticker Converter."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.converter import (
    DEFAULT_PACK_NAME,
    DEFAULT_PUBLISHER,
    build_wastickers_packs,
    convert_sticker,
    inspect_media,
)
from backend.tiktok_collector import TikTokCollector
from backend.whatsapp_sync import WhatsAppSyncer

IS_FROZEN = bool(getattr(sys, "frozen", False))
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
FRONTEND_DIR = BASE_DIR / "frontend"


def _default_data_dir() -> Path:
    if IS_FROZEN:
        if sys.platform.startswith("win"):
            base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        else:
            base = Path.home() / ".local" / "share"
        return base / "TikTokToWhatsAppStickers"
    return Path(__file__).resolve().parent.parent / "data"


DATA_DIR = Path(os.environ.get("TIKTOK_STICKER_DATA_DIR", str(_default_data_dir())))
CAPTURE_DIR = DATA_DIR / "captured"
PROFILE_DIR = DATA_DIR / "browser_profile"
WA_PROFILE_DIR = DATA_DIR / "whatsapp_profile"
STATE_FILE = DATA_DIR / "state.json"

DEFAULT_DOWNLOADS_DIR = Path.home() / "Downloads" / "tiktok-to-whatsapp-stickers"
OUTPUT_DIR = Path(os.environ.get("TIKTOK_STICKER_OUTPUT_DIR", str(DEFAULT_DOWNLOADS_DIR)))
WHATSAPP_DIR = OUTPUT_DIR / "whatsapp_stickers"
PACKS_DIR = OUTPUT_DIR / "whatsapp_packs"

FIXED_PACK_NAME = DEFAULT_PACK_NAME
FIXED_PUBLISHER = DEFAULT_PUBLISHER

SUPPORTED_UPLOAD_EXTS = {".webp", ".gif", ".png", ".jpg", ".jpeg", ".apng", ".mp4", ".webm", ".mov"}

for _d in (DATA_DIR, CAPTURE_DIR, PROFILE_DIR, WA_PROFILE_DIR, OUTPUT_DIR, WHATSAPP_DIR, PACKS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


class ConvertRequest(BaseModel):
    sticker_ids: Optional[list[str]] = None


class AutoScrollRequest(BaseModel):
    mode: str = "chat"  # "chat" (current chat) or "all_chats" (every conversation in sidebar)


class WhatsAppSyncRequest(BaseModel):
    force_resync: bool = False


class AppState:
    def __init__(self) -> None:
        self.stickers: dict[str, dict[str, Any]] = {}
        self.packs: list[dict[str, Any]] = []
        self.subscribers: set[asyncio.Queue] = set()
        self.converting: bool = False
        self._state_lock = threading.Lock()
        self.collector = TikTokCollector(
            profile_dir=PROFILE_DIR,
            capture_dir=CAPTURE_DIR,
            on_sticker=self.on_sticker_captured,
            on_scroll_progress=self.on_scroll_progress,
            on_status=self.on_tiktok_status,
        )
        self.whatsapp = WhatsAppSyncer(
            profile_dir=WA_PROFILE_DIR,
            cache_dir=DATA_DIR,
            on_progress=self.on_wa_sync_progress,
            on_status=self.on_wa_status,
        )
        self._load_state()
        self._load_existing_packs()
        self.collector.seed_known_ids(set(self.stickers.keys()))

    def _load_state(self) -> None:
        if not STATE_FILE.exists():
            return
        try:
            saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            for item in saved:
                raw_path = Path(item.get("raw_path", ""))
                if not raw_path.exists():
                    continue
                # Reset status if converted output was manually removed from Downloads
                if item.get("status") == "done":
                    wp = Path(item.get("whatsapp_webp_path", ""))
                    if not wp.exists():
                        item["status"] = "captured"
                        item.pop("whatsapp_webp_path", None)
                        item.pop("whatsapp_webp_name", None)
                        item.pop("whatsapp_webp_bytes", None)
                elif item.get("status") == "converting":
                    item["status"] = "captured"
                self.stickers[item["id"]] = item
        except Exception:
            self.stickers = {}

    def _load_existing_packs(self) -> None:
        self.packs = []
        for p in sorted(PACKS_DIR.glob("*.wastickers")):
            kind = "animated" if "animated" in p.name.lower() else "static"
            self.packs.append(
                {
                    "filename": p.name,
                    "title": FIXED_PACK_NAME,
                    "kind": kind,
                    "bytes": p.stat().st_size,
                    "path": str(p),
                }
            )

    def _save_state(self) -> None:
        with self._state_lock:
            try:
                tmp = STATE_FILE.with_suffix(".json.tmp")
                tmp.write_text(
                    json.dumps(list(self.stickers.values()), indent=2),
                    encoding="utf-8",
                )
                os.replace(tmp, STATE_FILE)
            except Exception:
                pass

    async def broadcast(self, event_type: str, payload: Any) -> None:
        msg = {"type": event_type, "data": payload}
        dead: list[asyncio.Queue] = []
        for q in list(self.subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self.subscribers.discard(q)

    async def on_sticker_captured(self, record: dict[str, Any]) -> None:
        if record["id"] in self.stickers:
            return
        self.stickers[record["id"]] = record
        self._save_state()
        await self.broadcast("sticker_added", record)

    async def on_tiktok_status(self, running: bool) -> None:
        await self.broadcast("browser_status", {"running": running})

    async def on_scroll_progress(self, payload: dict[str, Any]) -> None:
        payload["captured"] = len(self.stickers)
        await self.broadcast("autoscroll_status", payload)

    async def on_wa_sync_progress(self, payload: dict[str, Any]) -> None:
        await self.broadcast("wa_sync_progress", payload)

    async def on_wa_status(self, payload: dict[str, Any]) -> None:
        await self.broadcast("wa_status", payload)

    async def on_wa_record_synced(self, record: dict[str, Any]) -> None:
        self.stickers[record["id"]] = record
        self._save_state()


state = AppState()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await state.collector.close()
    await state.whatsapp.close()


app = FastAPI(title="TikTok to WhatsApp Stickers", lifespan=lifespan)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>Frontend not found</h1>", status_code=404)
    return HTMLResponse(index_file.read_text(encoding="utf-8"))


@app.get("/api/info")
async def get_info() -> dict[str, Any]:
    return {
        "browser_running": state.collector.is_running,
        "autoscrolling": state.collector.is_autoscrolling,
        "autoscroll_mode": state.collector.autoscroll_mode,
        "converting": state.converting,
        "whatsapp": state.whatsapp.status_dict(),
        "pack_name": FIXED_PACK_NAME,
        "output_dir": str(OUTPUT_DIR),
        "whatsapp_dir": str(WHATSAPP_DIR),
        "packs_dir": str(PACKS_DIR),
        "packs": state.packs,
        "sticker_count": len(state.stickers),
    }


@app.post("/api/tiktok/launch")
async def tiktok_launch() -> dict[str, Any]:
    try:
        await state.collector.launch()
        await state.broadcast("browser_status", {"running": True})
        return {"ok": True, "browser_running": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to launch browser: {exc}") from exc


@app.post("/api/tiktok/scan")
async def tiktok_scan() -> dict[str, Any]:
    if not state.collector.is_running:
        raise HTTPException(status_code=400, detail="TikTok browser is not open.")
    captured = await state.collector.scan_visible_stickers()
    return {"ok": True, "newly_captured": captured, "total": len(state.stickers)}


@app.post("/api/tiktok/autoscroll/start")
async def tiktok_autoscroll_start(req: AutoScrollRequest) -> dict[str, Any]:
    if not state.collector.is_running:
        raise HTTPException(status_code=400, detail="TikTok browser is not open.")
    mode = req.mode if req.mode in ("chat", "all_chats") else "chat"
    await state.collector.start_auto_scroll(mode=mode)
    return {"ok": True, "autoscrolling": True, "mode": mode}


@app.post("/api/tiktok/autoscroll/stop")
async def tiktok_autoscroll_stop() -> dict[str, Any]:
    await state.collector.stop_auto_scroll()
    return {"ok": True, "autoscrolling": False}


@app.post("/api/tiktok/close")
async def tiktok_close() -> dict[str, Any]:
    await state.collector.close()
    await state.broadcast("browser_status", {"running": False})
    return {"ok": True, "browser_running": False}


@app.post("/api/whatsapp/launch")
async def whatsapp_launch() -> dict[str, Any]:
    try:
        await state.whatsapp.launch()
        return {"ok": True, **state.whatsapp.status_dict()}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to launch WhatsApp Web: {exc}") from exc


@app.get("/api/whatsapp/status")
async def whatsapp_status() -> dict[str, Any]:
    if state.whatsapp.is_running:
        await state.whatsapp.refresh_auth_state()
    return state.whatsapp.status_dict()


@app.post("/api/whatsapp/sync")
async def whatsapp_sync(req: Optional[WhatsAppSyncRequest] = None) -> dict[str, Any]:
    req = req or WhatsAppSyncRequest()
    if not state.whatsapp.is_running:
        raise HTTPException(status_code=400, detail="WhatsApp Web is not open. Click 'Connect WhatsApp' first.")
    if state.whatsapp.is_syncing:
        raise HTTPException(status_code=409, detail="WhatsApp sync is already in progress.")

    # Auto-convert any unconverted stickers first so syncing is truly 1-click
    unconverted = [sid for sid, rec in state.stickers.items() if rec.get("status") != "done"]
    if unconverted:
        await convert_stickers(ConvertRequest(sticker_ids=unconverted))

    try:
        queued = await state.whatsapp.start_sync(
            list(state.stickers.values()),
            on_record_synced=state.on_wa_record_synced,
            force_resync=req.force_resync,
        )
        return {"ok": True, "queued": queued, **state.whatsapp.status_dict()}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to sync to WhatsApp: {exc}") from exc


@app.post("/api/whatsapp/sync/stop")
async def whatsapp_sync_stop() -> dict[str, Any]:
    await state.whatsapp.stop_sync()
    return {"ok": True, **state.whatsapp.status_dict()}


@app.post("/api/whatsapp/close")
async def whatsapp_close() -> dict[str, Any]:
    await state.whatsapp.close()
    return {"ok": True, **state.whatsapp.status_dict()}


def _ingest_uploaded_bytes(raw_bytes: bytes, orig_filename: str) -> Optional[dict[str, Any]]:
    ext = Path(orig_filename).suffix.lower()
    if ext not in SUPPORTED_UPLOAD_EXTS:
        return None
    if ext == ".apng":
        ext = ".png"

    digest = hashlib.sha256(raw_bytes).hexdigest()
    short_id = digest[:12]
    if short_id in state.stickers:
        return state.stickers[short_id]

    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(orig_filename).stem).strip("_") or "upload"
    dest = CAPTURE_DIR / f"{safe_stem}_{short_id}{ext}"
    dest.write_bytes(raw_bytes)

    try:
        info = inspect_media(dest)
    except Exception:
        dest.unlink(missing_ok=True)
        return None

    record = {
        "id": short_id,
        "name": safe_stem,
        "source": "upload",
        "source_url": "",
        "raw_path": str(dest),
        "filename": dest.name,
        "is_animated": info.is_animated,
        "width": info.width,
        "height": info.height,
        "n_frames": info.n_frames,
        "raw_bytes": len(raw_bytes),
        "status": "captured",
    }
    state.stickers[short_id] = record
    return record


@app.post("/api/upload")
async def upload_files(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    added: list[dict[str, Any]] = []
    for f in files:
        content = await f.read()
        fname = f.filename or "sticker.webp"
        if fname.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as zf:
                    for member in zf.infolist():
                        if member.is_dir():
                            continue
                        member_bytes = zf.read(member.filename)
                        rec = _ingest_uploaded_bytes(member_bytes, Path(member.filename).name)
                        if rec:
                            added.append(rec)
            except zipfile.BadZipFile:
                continue
        else:
            rec = _ingest_uploaded_bytes(content, fname)
            if rec:
                added.append(rec)

    state._save_state()
    for rec in added:
        await state.broadcast("sticker_added", rec)
    return {"ok": True, "added": len(added), "stickers": added}


@app.get("/api/stickers")
async def list_stickers() -> dict[str, Any]:
    return {
        "stickers": list(state.stickers.values()),
        "packs": state.packs,
        "pack_name": FIXED_PACK_NAME,
        "browser_running": state.collector.is_running,
        "autoscrolling": state.collector.is_autoscrolling,
        "autoscroll_mode": state.collector.autoscroll_mode,
        "converting": state.converting,
        "whatsapp": state.whatsapp.status_dict(),
    }


@app.delete("/api/stickers/{sticker_id}")
async def delete_sticker(sticker_id: str) -> dict[str, Any]:
    rec = state.stickers.pop(sticker_id, None)
    if not rec:
        raise HTTPException(status_code=404, detail="Sticker not found")
    for key in ("raw_path", "whatsapp_webp_path"):
        p = rec.get(key)
        if p:
            Path(p).unlink(missing_ok=True)
    state.collector._seen_ids.discard(sticker_id)
    state._save_state()
    await state.broadcast("sticker_deleted", {"id": sticker_id})
    return {"ok": True}


@app.post("/api/stickers/clear")
async def clear_stickers() -> dict[str, Any]:
    for rec in list(state.stickers.values()):
        for key in ("raw_path", "whatsapp_webp_path"):
            p = rec.get(key)
            if p:
                Path(p).unlink(missing_ok=True)
    for p in PACKS_DIR.glob("*.wastickers"):
        p.unlink(missing_ok=True)
    state.stickers.clear()
    state.packs.clear()
    state.collector.reset_dedup()
    state._save_state()
    await state.broadcast("cleared", {})
    return {"ok": True}


@app.post("/api/convert")
async def convert_stickers(req: Optional[ConvertRequest] = None) -> dict[str, Any]:
    if state.converting:
        raise HTTPException(status_code=409, detail="Conversion already in progress.")

    req = req or ConvertRequest()
    target_ids = req.sticker_ids if req.sticker_ids is not None else list(state.stickers.keys())
    targets = [state.stickers[sid] for sid in target_ids if sid in state.stickers]
    if not targets:
        return {"ok": True, "converted": 0, "errors": 0, "packs": []}

    state.converting = True
    converted = 0
    errors = 0
    done_count = 0
    total = len(targets)
    workers = min(6, max(2, os.cpu_count() or 4))
    sem = asyncio.Semaphore(workers)
    progress_lock = asyncio.Lock()

    async def _convert_one(rec: dict[str, Any]) -> None:
        nonlocal converted, errors, done_count
        async with sem:
            rec["status"] = "converting"
            try:
                raw_path = Path(rec["raw_path"])
                result = await asyncio.to_thread(
                    convert_sticker,
                    raw_path,
                    WHATSAPP_DIR,
                    f"{rec['name']}_{rec['id']}",
                    FIXED_PACK_NAME,
                    FIXED_PUBLISHER,
                )
                rec["status"] = "done"
                rec["is_animated"] = result.is_animated
                rec["whatsapp_webp_path"] = str(result.whatsapp_webp_path)
                rec["whatsapp_webp_name"] = result.whatsapp_webp_path.name
                rec["whatsapp_webp_bytes"] = result.whatsapp_webp_bytes
                rec["within_whatsapp_limit"] = result.within_whatsapp_limit
                rec.pop("error", None)
                async with progress_lock:
                    converted += 1
                    done_count += 1
                    cur = done_count
            except Exception as exc:
                rec["status"] = "error"
                rec["error"] = str(exc)
                async with progress_lock:
                    errors += 1
                    done_count += 1
                    cur = done_count

            await state.broadcast(
                "convert_progress",
                {"current": cur, "total": total, "sticker": rec},
            )

    try:
        await asyncio.gather(*(_convert_one(rec) for rec in targets))
        state.packs = await asyncio.to_thread(
            build_wastickers_packs,
            list(state.stickers.values()),
            PACKS_DIR,
            FIXED_PACK_NAME,
            FIXED_PUBLISHER,
        )
        state._save_state()
    finally:
        state.converting = False
        await state.broadcast(
            "convert_complete",
            {"converted": converted, "errors": errors, "total": total, "packs": state.packs},
        )

    return {"ok": True, "converted": converted, "errors": errors, "packs": state.packs}


@app.get("/api/media/{kind}/{filename}")
async def serve_media(kind: str, filename: str) -> FileResponse:
    dirs = {"raw": CAPTURE_DIR, "webp": WHATSAPP_DIR, "pack": PACKS_DIR}
    base = dirs.get(kind)
    if base is None:
        raise HTTPException(status_code=404, detail="Unknown media kind")
    safe_name = Path(filename).name
    target = base / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(target)


@app.post("/api/open-folder")
async def open_output_folder() -> dict[str, Any]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(OUTPUT_DIR))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(OUTPUT_DIR)])
        else:
            subprocess.Popen(["xdg-open", str(OUTPUT_DIR)])
        return {"ok": True, "path": str(OUTPUT_DIR)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/export/zip")
async def export_zip() -> StreamingResponse:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(WHATSAPP_DIR.glob("*.webp")):
            zf.write(p, f"whatsapp_stickers/{p.name}")
        for p in sorted(PACKS_DIR.glob("*.wastickers")):
            zf.write(p, f"whatsapp_packs/{p.name}")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="tiktok_whatsapp_stickers.zip"'},
    )


@app.get("/api/events")
async def sse_events() -> StreamingResponse:
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    state.subscribers.add(queue)

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'data': {'browser_running': state.collector.is_running, 'autoscrolling': state.collector.is_autoscrolling}})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            state.subscribers.discard(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
