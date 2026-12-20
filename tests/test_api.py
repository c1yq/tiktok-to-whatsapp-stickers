"""Integration tests for the FastAPI backend endpoints."""
from __future__ import annotations

import importlib
import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.converter import DEFAULT_PACK_NAME, read_whatsapp_exif


def _png_bytes() -> bytes:
    img = Image.new("RGBA", (600, 400), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((50, 50, 550, 350), fill=(254, 44, 85, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _animated_webp_bytes() -> bytes:
    frames = []
    for i in range(6):
        img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle((20 + i * 10, 40, 100 + i * 10, 160), fill=(37, 211, 102, 255))
        frames.append(img)
    buf = io.BytesIO()
    frames[0].save(buf, "WEBP", save_all=True, append_images=frames[1:], duration=90, loop=0)
    return buf.getvalue()


def test_full_upload_convert_and_zip_export(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TIKTOK_STICKER_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("TIKTOK_STICKER_DATA_DIR", str(tmp_path / "data"))

    import backend.app as app_module
    app_module = importlib.reload(app_module)

    assert app_module.DEFAULT_DOWNLOADS_DIR == Path.home() / "Downloads" / "tiktok-to-whatsapp-stickers"
    assert app_module.FIXED_PACK_NAME == "github.com/c1yq/tiktok-to-whatsapp-stickers"

    with TestClient(app_module.app) as client:
        r = client.get("/")
        assert r.status_code == 200
        assert "Sticker Maker Studio" in r.text

        files = [
            ("files", ("hello.png", _png_bytes(), "image/png")),
            ("files", ("dance.webp", _animated_webp_bytes(), "image/webp")),
        ]
        up = client.post("/api/upload", files=files)
        assert up.status_code == 200
        assert up.json()["added"] == 2

        conv = client.post("/api/convert", json={})
        assert conv.status_code == 200
        body = conv.json()
        assert body["converted"] == 2
        assert body["errors"] == 0
        assert len(body.get("packs", [])) == 2

        listed = client.get("/api/stickers").json()["stickers"]
        assert len(listed) == 2
        for s in listed:
            assert s["whatsapp_webp_name"].endswith(".webp")
            assert "gif_name" not in s
            exif = read_whatsapp_exif(Path(s["whatsapp_webp_path"]))
            assert exif is not None
            assert exif["sticker-pack-name"] == DEFAULT_PACK_NAME

        # Verify ZIP export contains whatsapp_stickers and .wastickers packs (no gifs/)
        zres = client.get("/api/export/zip")
        assert zres.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zres.content)) as zf:
            names = zf.namelist()
            assert any(n.startswith("whatsapp_stickers/") and n.endswith(".webp") for n in names)
            assert not any(n.startswith("gifs/") for n in names)
            pack_entries = [n for n in names if n.startswith("whatsapp_packs/") and n.endswith(".wastickers")]
            assert len(pack_entries) == 2

            for entry in pack_entries:
                with zipfile.ZipFile(io.BytesIO(zf.read(entry))) as pf:
                    pnames = set(pf.namelist())
                    assert {"title.txt", "author.txt", "tray.png", "1.webp"}.issubset(pnames)
                    assert pf.read("title.txt").decode("utf-8") == DEFAULT_PACK_NAME
                    with Image.open(io.BytesIO(pf.read("tray.png"))) as tray:
                        assert tray.size == (96, 96)

        sc1 = client.post("/api/tiktok/autoscroll/start", json={"mode": "chat"})
        sc2 = client.post("/api/tiktok/autoscroll/start", json={"mode": "all_chats"})
        assert sc1.status_code == 400
        assert sc2.status_code == 400

        # WhatsApp Web endpoints behave cleanly when browser isn't open
        ws = client.get("/api/whatsapp/status")
        assert ws.status_code == 200
        assert ws.json() == {"browser_running": False, "authenticated": False, "syncing": False}

        wsync = client.post("/api/whatsapp/sync", json={})
        assert wsync.status_code == 400

        wstop = client.post("/api/whatsapp/sync/stop")
        assert wstop.status_code == 200
        assert wstop.json()["ok"] is True

        # Verify state recovery if a converted file is deleted externally before restart
        first_webp = Path(listed[0]["whatsapp_webp_path"])
        first_webp.unlink()
        app_module = importlib.reload(app_module)
        recovered = app_module.state.stickers[listed[0]["id"]]
        assert recovered["status"] == "captured"
        assert listed[0]["id"] in app_module.state.collector._seen_ids
