"""Unit tests for the WhatsApp Web sync module (mocked Playwright page)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from PIL import Image

from backend.whatsapp_sync import (
    WhatsAppSyncer,
    encode_webp_data_url,
    filter_pending_stickers,
)


def _make_webp(path: Path) -> Path:
    img = Image.new("RGBA", (64, 64), (34, 197, 94, 255))
    img.save(path, "WEBP")
    return path


def test_encode_webp_data_url(tmp_path: Path) -> None:
    p = _make_webp(tmp_path / "s.webp")
    url = encode_webp_data_url(p)
    assert url.startswith("data:image/webp;base64,")
    assert len(url) > 40


def test_filter_pending_stickers_skips_synced_and_missing(tmp_path: Path) -> None:
    p1 = _make_webp(tmp_path / "a.webp")
    p2 = _make_webp(tmp_path / "b.webp")
    records = [
        {"id": "1", "status": "done", "whatsapp_webp_path": str(p1), "wa_synced": False},
        {"id": "2", "status": "done", "whatsapp_webp_path": str(p2), "wa_synced": True},
        {"id": "3", "status": "captured", "whatsapp_webp_path": str(p1)},
        {"id": "4", "status": "done", "whatsapp_webp_path": str(tmp_path / "missing.webp")},
    ]

    pending = filter_pending_stickers(records, force_resync=False)
    assert [r["id"] for r in pending] == ["1"]

    forced = filter_pending_stickers(records, force_resync=True)
    assert [r["id"] for r in forced] == ["1", "2"]


class _FakeLocator:
    def __init__(self, count_val: int = 1) -> None:
        self._count = count_val
        self.first = self

    async def count(self) -> int:
        return self._count

    def nth(self, _idx: int) -> "_FakeLocator":
        return self

    def locator(self, _sel: str) -> "_FakeLocator":
        return self

    async def scroll_into_view_if_needed(self, timeout: int = 3000) -> None:
        return None

    async def hover(self, timeout: int = 2000) -> None:
        return None

    async def click(self, button: str = "left", timeout: int = 3000) -> None:
        return None


class _FakeKeyboard:
    async def press(self, _key: str) -> None:
        return None


class _FakePage:
    def __init__(self, internal_fav_succeeds: bool) -> None:
        self.internal_fav_succeeds = internal_fav_succeeds
        self.keyboard = _FakeKeyboard()
        self.calls: list[str] = []

    def locator(self, _sel: str) -> _FakeLocator:
        return _FakeLocator(1)

    async def evaluate(self, script: str, arg: Any = None) -> Any:
        if "sendFileMessage" in script:
            self.calls.append("send")
            return {"ok": True, "msgId": "true_12345@c.us_ABCDEF"}
        if "WAWebFavoriteStickerAction" in script:
            self.calls.append("fav_internal")
            return {"ok": self.internal_fav_succeeds, "method": "internal"}
        if "visibleMenuItems" in script:
            self.calls.append("fav_ui")
            return {"ok": True, "matched": "zu favoriten hinzufügen"}
        return {"ok": True}


def test_send_and_favorite_internal_path(tmp_path: Path) -> None:
    webp = _make_webp(tmp_path / "s1.webp")
    syncer = WhatsAppSyncer(profile_dir=tmp_path / "prof", cache_dir=tmp_path / "cache")
    page = _FakePage(internal_fav_succeeds=True)

    res = asyncio.run(syncer.send_and_favorite_one("12345@c.us", webp, page))
    assert res["ok"] is True
    assert res["favorited"] is True
    assert res["method"] == "internal"
    assert page.calls == ["send", "fav_internal"]


def test_send_and_favorite_ui_fallback_path(tmp_path: Path) -> None:
    webp = _make_webp(tmp_path / "s2.webp")
    syncer = WhatsAppSyncer(profile_dir=tmp_path / "prof", cache_dir=tmp_path / "cache")
    page = _FakePage(internal_fav_succeeds=False)

    res = asyncio.run(syncer.send_and_favorite_one("12345@c.us", webp, page))
    assert res["ok"] is True
    assert res["favorited"] is True
    assert res["method"] == "ui"
    assert page.calls == ["send", "fav_internal", "fav_ui"]
