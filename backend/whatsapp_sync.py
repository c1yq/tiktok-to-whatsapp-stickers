"""Playwright + @wppconnect/wa-js automation to sync stickers to WhatsApp Web Favorites."""
from __future__ import annotations

import asyncio
import base64
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import httpx

WHATSAPP_WEB_URL = "https://web.whatsapp.com"

WA_JS_URLS = (
    "https://cdn.jsdelivr.net/npm/@wppconnect/wa-js@latest/dist/wppconnect-wa.js",
    "https://unpkg.com/@wppconnect/wa-js@latest/dist/wppconnect-wa.js",
)
WA_JS_CACHE_MAX_AGE_SEC = 7 * 24 * 3600

# Multi-language keywords for WhatsApp Web's "Add to favorites" sticker menu item
FAVORITE_LABEL_KEYWORDS = (
    "add to favorite",
    "add to favourite",
    "zu favoriten",
    "añadir a favoritos",
    "agregar a favoritos",
    "ajouter aux favoris",
    "adicionar aos favoritos",
    "favorilere ekle",
    "aggiungi ai preferiti",
    "toevoegen aan favorieten",
    "dodaj do ulubionych",
    "в избранное",
)

OnSyncProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]
OnStatusCallback = Callable[[dict[str, Any]], Awaitable[None]]


def encode_webp_data_url(webp_path: Path) -> str:
    """Read a .webp file and return a base64 data URL for WPP.chat.sendFileMessage."""
    raw = webp_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:image/webp;base64,{b64}"


def filter_pending_stickers(
    records: list[dict[str, Any]], force_resync: bool = False
) -> list[dict[str, Any]]:
    """Return converted sticker records that have a .webp file and need WhatsApp syncing."""
    pending: list[dict[str, Any]] = []
    for rec in records:
        if rec.get("status") != "done":
            continue
        webp_path = rec.get("whatsapp_webp_path")
        if not webp_path or not Path(webp_path).exists():
            continue
        if not force_resync and rec.get("wa_synced"):
            continue
        pending.append(rec)
    return pending


_CHECK_AUTH_JS = """
() => {
    const hasChatList = !!document.querySelector('#pane-side, [data-testid="chat-list"], [aria-label="Chat list"], [aria-label="Chatliste"]');
    const wppReady = !!(window.WPP && window.WPP.isReady);
    let wppAuth = false;
    try {
        if (wppReady && window.WPP.conn && typeof window.WPP.conn.isAuthenticated === 'function') {
            wppAuth = !!window.WPP.conn.isAuthenticated();
        }
    } catch (_) {}
    return {
        authenticated: hasChatList || wppAuth,
        wppReady,
    };
}
"""

_WAIT_WPP_READY_JS = """
async () => {
    if (!window.WPP) return { ok: false, error: 'WPP not injected' };
    if (!window.WPP.isReady) {
        await new Promise((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error('Timed out waiting for WhatsApp Web')), 20000);
            const done = () => { clearTimeout(timer); resolve(); };
            if (window.WPP.webpack && typeof window.WPP.webpack.onReady === 'function') {
                window.WPP.webpack.onReady(done);
            } else if (typeof window.WPP.onReady === 'function') {
                window.WPP.onReady(done);
            } else {
                done();
            }
        });
    }
    let me = null;
    try {
        if (window.WPP.user && typeof window.WPP.user.getMaybeMePnUser === 'function') {
            me = window.WPP.user.getMaybeMePnUser();
        }
        if (!me && window.WPP.user && typeof window.WPP.user.getMaybeMeUser === 'function') {
            me = window.WPP.user.getMaybeMeUser();
        }
        if (!me && window.WPP.conn && typeof window.WPP.conn.getMyUserId === 'function') {
            me = window.WPP.conn.getMyUserId();
        }
    } catch (_) {}
    const selfJid = typeof me === 'string' ? me : (me && (me._serialized || String(me))) || null;
    return { ok: true, selfJid };
}
"""

_OPEN_SELF_CHAT_JS = """
async (selfJid) => {
    try {
        if (window.WPP && window.WPP.chat && window.WPP.chat.openChatBottom) {
            await window.WPP.chat.openChatBottom(selfJid);
            return true;
        }
    } catch (_) {}
    return false;
}
"""

_SEND_STICKER_JS = """
async ({ selfJid, dataUrl }) => {
    const res = await window.WPP.chat.sendFileMessage(selfJid, dataUrl, {
        type: 'sticker',
        waitForAck: true,
    });
    if (res && res.sendMsgResult && typeof res.sendMsgResult.then === 'function') {
        try { await res.sendMsgResult; } catch (_) {}
    }
    const rawId = res && res.id;
    const msgId = typeof rawId === 'string'
        ? rawId
        : (rawId && (rawId._serialized || String(rawId))) || '';
    return { ok: true, msgId };
}
"""

_INJECT_BLOB_SCRIPT_JS = """
async (code) => {
    const blob = new Blob([code], { type: 'application/javascript' });
    const url = URL.createObjectURL(blob);
    await new Promise((resolve, reject) => {
        const s = document.createElement('script');
        s.src = url;
        s.onload = () => { URL.revokeObjectURL(url); resolve(); };
        s.onerror = (e) => { URL.revokeObjectURL(url); reject(new Error('Blob script load failed')); };
        document.head.appendChild(s);
    });
    return true;
}
"""

# Layer 1: Try WhatsApp Web's internal Favorite Sticker module directly
_FAVORITE_INTERNAL_JS = """
async (msgId) => {
    try {
        if (!msgId) return { ok: false, reason: 'missing_msg_id' };

        let msg = null;
        if (window.WPP && window.WPP.whatsapp && window.WPP.whatsapp.MsgStore) {
            msg = window.WPP.whatsapp.MsgStore.get(msgId);
        }
        if (!msg && window.WPP && window.WPP.chat && window.WPP.chat.getMessageById) {
            msg = await window.WPP.chat.getMessageById(msgId);
        }
        if (!msg) return { ok: false, reason: 'msg_not_found' };

        // Locate WhatsApp Web's internal favorite-sticker action module
        let favMod = null;
        if (typeof window.require === 'function') {
            for (const name of ['WAWebFavoriteStickerAction', 'WAWebStickerFavoriteAction']) {
                try {
                    const m = window.require(name);
                    if (m) { favMod = m; break; }
                } catch (_) {}
            }
        }
        if (!favMod && window.WPP && window.WPP.webpack && window.WPP.webpack.search) {
            favMod = window.WPP.webpack.search((m) =>
                m && (typeof m.addStickerToFavorites === 'function' || typeof m.favoriteSticker === 'function')
            );
        }
        if (!favMod) return { ok: false, reason: 'fav_module_not_found' };

        const fn = favMod.addStickerToFavorites || favMod.favoriteSticker;
        if (typeof fn !== 'function') return { ok: false, reason: 'fav_fn_missing' };

        // Construct sticker model from msg if helper exists, otherwise pass msg directly
        let stickerArg = msg;
        if (typeof msg.toSticker === 'function') {
            stickerArg = msg.toSticker();
        } else if (typeof window.require === 'function') {
            for (const cname of ['WAWebStickerModel', 'WAWebStickerFromMsg']) {
                try {
                    const cm = window.require(cname);
                    if (cm && typeof cm.createStickerFromMsg === 'function') {
                        stickerArg = cm.createStickerFromMsg(msg);
                        break;
                    }
                    if (cm && typeof cm.stickerFromMsg === 'function') {
                        stickerArg = cm.stickerFromMsg(msg);
                        break;
                    }
                } catch (_) {}
            }
        }

        const out = await fn(stickerArg);
        if (out === false) return { ok: false, reason: 'returned_false' };
        return { ok: true, method: 'internal' };
    } catch (e) {
        return { ok: false, reason: String(e && e.message || e) };
    }
}
"""

# Layer 2 helper: click the "Add to favorites" / "Zu Favoriten hinzufügen" item in the open context menu
_CLICK_FAVORITE_MENU_ITEM_JS = """
(keywords) => {
    const items = Array.from(document.querySelectorAll(
        'div[role="application"] li, ul li, div[role="menuitem"], div[role="button"]'
    ));

    // Filter to visible popover/menu items
    const visibleMenuItems = items.filter((el) => {
        const r = el.getBoundingClientRect();
        if (r.width < 40 || r.height < 20 || r.height > 80) return false;
        const inMenu = !!el.closest('div[role="application"], ul[role="list"], [data-animate-dropdown-item], [role="menu"]');
        return inMenu;
    });

    // 1. Match by localized favorite label text
    for (const el of visibleMenuItems) {
        const text = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
        if (!text) continue;
        // Skip "remove from favorites"
        if (text.includes('remove') || text.includes('entfernen') || text.includes('quitar') || text.includes('supprimer')) {
            continue;
        }
        if (keywords.some((kw) => text.includes(kw))) {
            el.click();
            return { ok: true, matched: text };
        }
    }

    // 2. Fallback: match by star icon inside a sticker context menu
    for (const el of visibleMenuItems) {
        const hasStar = !!el.querySelector('[data-icon="star"], [data-icon="ic-star"], [data-icon*="star-outline" i]');
        const text = (el.innerText || '').trim().toLowerCase();
        if (hasStar && !text.includes('unstar') && !text.includes('remove') && !text.includes('entfernen')) {
            el.click();
            return { ok: true, matched: 'star-icon' };
        }
    }

    return { ok: false };
}
"""


class WhatsAppSyncer:
    """Manages a persistent WhatsApp Web Playwright session to send & favorite stickers."""

    def __init__(
        self,
        profile_dir: Path,
        cache_dir: Path,
        on_progress: Optional[OnSyncProgressCallback] = None,
        on_status: Optional[OnStatusCallback] = None,
    ) -> None:
        self.profile_dir = profile_dir
        self.cache_dir = cache_dir
        self.on_progress = on_progress
        self.on_status = on_status

        self._playwright = None
        self._context = None
        self._page = None
        self._running = False
        self._authenticated = False
        self._sync_task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._auth_poll_task: Optional[asyncio.Task] = None

    @property
    def is_running(self) -> bool:
        return self._running and self._context is not None

    @property
    def is_authenticated(self) -> bool:
        return self.is_running and self._authenticated

    @property
    def is_syncing(self) -> bool:
        return self._sync_task is not None and not self._sync_task.done()

    def status_dict(self) -> dict[str, Any]:
        return {
            "browser_running": self.is_running,
            "authenticated": self.is_authenticated,
            "syncing": self.is_syncing,
        }

    async def ensure_wa_js(self) -> Path:
        """Download and cache @wppconnect/wa-js locally if missing or stale."""
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = self.cache_dir / "wppconnect-wa.js"
        if cache_path.exists():
            age = time.time() - cache_path.stat().st_mtime
            if age < WA_JS_CACHE_MAX_AGE_SEC and cache_path.stat().st_size > 100_000:
                return cache_path

        last_err: Optional[Exception] = None
        async with httpx.AsyncClient(follow_redirects=True, timeout=30.0) as client:
            for url in WA_JS_URLS:
                try:
                    resp = await client.get(url)
                    if resp.status_code == 200 and len(resp.content) > 100_000:
                        cache_path.write_bytes(resp.content)
                        return cache_path
                except Exception as exc:
                    last_err = exc

        if cache_path.exists() and cache_path.stat().st_size > 100_000:
            return cache_path
        raise RuntimeError(f"Failed to download wppconnect-wa.js: {last_err}")

    async def _emit_status(self) -> None:
        if self.on_status:
            await self.on_status(self.status_dict())

    async def launch(self) -> None:
        """Open a visible persistent Chromium window to web.whatsapp.com."""
        if self.is_running and self._page is not None:
            try:
                await self._page.bring_to_front()
                await self.refresh_auth_state()
                return
            except Exception:
                await self.close()

        from playwright.async_api import async_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=False,
            bypass_csp=True,
            viewport={"width": 1240, "height": 840},
            args=["--disable-blink-features=AutomationControlled"],
        )
        self._running = True
        self._authenticated = False
        self._context.on("close", self._on_context_closed)

        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
        await self._page.goto(WHATSAPP_WEB_URL, wait_until="domcontentloaded")
        await self._emit_status()

        # Background poll until QR scan completes so UI updates automatically
        self._auth_poll_task = asyncio.create_task(self._poll_auth_loop())

    def _on_context_closed(self, _ctx: Any = None) -> None:
        self._running = False
        self._authenticated = False
        self._stop_event.set()
        self._context = None
        self._page = None
        asyncio.create_task(self._emit_status())

    async def _poll_auth_loop(self) -> None:
        while self.is_running:
            prev = self._authenticated
            await self.refresh_auth_state()
            if self._authenticated != prev:
                await self._emit_status()
            await asyncio.sleep(2.0 if not self._authenticated else 5.0)

    async def refresh_auth_state(self) -> bool:
        if not self.is_running or self._page is None:
            self._authenticated = False
            return False
        try:
            res = await self._page.evaluate(_CHECK_AUTH_JS)
            self._authenticated = bool(res and res.get("authenticated"))
        except Exception:
            self._authenticated = False
        return self._authenticated

    async def close(self) -> None:
        await self.stop_sync()
        if self._auth_poll_task and not self._auth_poll_task.done():
            self._auth_poll_task.cancel()
        self._auth_poll_task = None
        self._running = False
        self._authenticated = False
        try:
            if self._context is not None:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:
            pass
        self._context = None
        self._page = None
        self._playwright = None
        await self._emit_status()

    async def inject_wpp_and_get_self_jid(self) -> str:
        """Inject @wppconnect/wa-js into WhatsApp Web and return the user's own JID."""
        if not self.is_running or self._page is None:
            raise RuntimeError("WhatsApp Web browser is not open.")

        if not await self.refresh_auth_state():
            raise RuntimeError("WhatsApp Web is not logged in yet. Please scan the QR code first.")

        state_info = await self._page.evaluate(_CHECK_AUTH_JS)
        if not state_info.get("wppReady"):
            js_path = await self.ensure_wa_js()
            js_code = await asyncio.to_thread(js_path.read_text, encoding="utf-8")
            try:
                await self._page.add_script_tag(content=js_code)
            except Exception:
                # Fallback: load via blob: URL (permitted by WhatsApp Web's script-src blob: CSP)
                await self._page.evaluate(_INJECT_BLOB_SCRIPT_JS, js_code)

        ready = await self._page.evaluate(_WAIT_WPP_READY_JS)
        if not ready or not ready.get("ok") or not ready.get("selfJid"):
            raise RuntimeError("Could not initialize WhatsApp Web session. Try reloading WhatsApp Web.")
        return str(ready["selfJid"])

    async def _favorite_via_ui(self, page: Any, msg_id: str) -> bool:
        """Layer 2 fallback: open the sticker menu (right-click or hover chevron) and favorite it."""
        try:
            await asyncio.sleep(0.35)
            target = None
            if msg_id:
                safe_id = msg_id.replace("\\", "\\\\").replace('"', '\\"')
                loc = page.locator(f'[data-id="{safe_id}"]')
                if await loc.count() > 0:
                    target = loc.first

            if target is None:
                stickers = page.locator('#main img[src^="blob:"], #main [data-testid="sticker"]')
                cnt = await stickers.count()
                if cnt > 0:
                    target = stickers.nth(cnt - 1)

            if target is None:
                return False

            await target.scroll_into_view_if_needed(timeout=3000)

            # Attempt A: Right-click the sticker image/canvas
            inner_img = target.locator("img, canvas").first
            if await inner_img.count() > 0:
                await inner_img.click(button="right", timeout=3000)
            else:
                await target.click(button="right", timeout=3000)

            await asyncio.sleep(0.25)
            clicked = await page.evaluate(
                _CLICK_FAVORITE_MENU_ITEM_JS, list(FAVORITE_LABEL_KEYWORDS)
            )
            if clicked and clicked.get("ok"):
                return True

            await page.keyboard.press("Escape")

            # Attempt B: Hover message bubble and click its dropdown chevron menu
            await target.hover(timeout=2000)
            await asyncio.sleep(0.15)
            chevron = target.locator(
                '[data-icon="down-context"], [data-icon="ic-chevron-down-menu"], [data-testid="down-caret"]'
            ).first
            if await chevron.count() > 0:
                await chevron.click(timeout=2000)
                await asyncio.sleep(0.25)
                clicked = await page.evaluate(
                    _CLICK_FAVORITE_MENU_ITEM_JS, list(FAVORITE_LABEL_KEYWORDS)
                )
                if clicked and clicked.get("ok"):
                    return True
                await page.keyboard.press("Escape")

            return False
        except Exception:
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass
            return False

    async def send_and_favorite_one(
        self, self_jid: str, webp_path: Path, page: Any
    ) -> dict[str, Any]:
        """Send one converted .webp sticker to Message Yourself and add it to Favorites."""
        data_url = await asyncio.to_thread(encode_webp_data_url, webp_path)
        sent = await page.evaluate(_SEND_STICKER_JS, {"selfJid": self_jid, "dataUrl": data_url})
        msg_id = (sent or {}).get("msgId", "")

        # Layer 1: Internal WhatsApp Web favorite action
        fav = await page.evaluate(_FAVORITE_INTERNAL_JS, msg_id)
        if fav and fav.get("ok"):
            return {"ok": True, "msg_id": msg_id, "favorited": True, "method": "internal"}

        # Layer 2: Multi-language Playwright UI fallback
        ui_ok = await self._favorite_via_ui(page, msg_id)
        return {
            "ok": True,
            "msg_id": msg_id,
            "favorited": ui_ok,
            "method": "ui" if ui_ok else "sent_only",
        }

    async def start_sync(
        self,
        records: list[dict[str, Any]],
        on_record_synced: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        force_resync: bool = False,
        pace_seconds: float = 0.7,
    ) -> int:
        """Start syncing pending converted stickers to WhatsApp Web Favorites."""
        if not self.is_running:
            raise RuntimeError("WhatsApp Web is not open. Click 'Connect WhatsApp' first.")
        if self.is_syncing:
            raise RuntimeError("WhatsApp sync is already running.")

        pending = filter_pending_stickers(records, force_resync=force_resync)
        if not pending:
            return 0

        self_jid = await self.inject_wpp_and_get_self_jid()
        self._stop_event.clear()
        self._sync_task = asyncio.create_task(
            self._sync_loop(self_jid, pending, on_record_synced, pace_seconds)
        )
        await self._emit_status()
        return len(pending)

    async def stop_sync(self) -> None:
        self._stop_event.set()
        if self._sync_task and not self._sync_task.done():
            try:
                await asyncio.wait_for(self._sync_task, timeout=4.0)
            except Exception:
                self._sync_task.cancel()
        self._sync_task = None
        await self._emit_status()

    async def _emit_progress(self, payload: dict[str, Any]) -> None:
        if self.on_progress:
            await self.on_progress(payload)

    async def _sync_loop(
        self,
        self_jid: str,
        pending: list[dict[str, Any]],
        on_record_synced: Optional[Callable[[dict[str, Any]], Awaitable[None]]],
        pace_seconds: float,
    ) -> None:
        total = len(pending)
        synced = 0
        favorited = 0
        failed = 0

        try:
            if not self._page:
                return
            # Open "Message Yourself" chat so stickers render immediately (needed for UI fallback & visual feedback)
            await self._page.evaluate(_OPEN_SELF_CHAT_JS, self_jid)
            await asyncio.sleep(0.5)

            for idx, rec in enumerate(pending, start=1):
                if self._stop_event.is_set() or not self.is_running or self._page is None:
                    break

                webp_path = Path(rec["whatsapp_webp_path"])
                try:
                    res = await self.send_and_favorite_one(self_jid, webp_path, self._page)
                    rec["wa_synced"] = True
                    rec["wa_favorited"] = bool(res.get("favorited"))
                    rec.pop("wa_error", None)
                    synced += 1
                    if rec["wa_favorited"]:
                        favorited += 1
                    if on_record_synced:
                        await on_record_synced(rec)
                except Exception as exc:
                    failed += 1
                    rec["wa_error"] = str(exc)

                await self._emit_progress(
                    {
                        "running": True,
                        "current": idx,
                        "total": total,
                        "synced": synced,
                        "favorited": favorited,
                        "failed": failed,
                        "sticker": rec,
                    }
                )

                if idx < total and not self._stop_event.is_set():
                    await asyncio.sleep(pace_seconds)

            stopped = self._stop_event.is_set()
            await self._emit_progress(
                {
                    "running": False,
                    "stopped": stopped,
                    "current": synced + failed,
                    "total": total,
                    "synced": synced,
                    "favorited": favorited,
                    "failed": failed,
                }
            )
        finally:
            self._sync_task = None
            await self._emit_status()
