"""Playwright-based visible browser collector for TikTok chat stickers & GIFs."""
from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlparse

from backend.converter import inspect_media

TIKTOK_MESSAGES_URL = "https://www.tiktok.com/messages"

# URL substrings that strongly indicate sticker/GIF JSON API responses
STICKER_API_KEYWORDS = (
    "sticker",
    "emoji",
    "favourite",
    "favorite",
    "giphy",
    "tenor",
    "/im/v1/",
    "/im/sticker",
    "set/list",
)

# URL substrings to exclude (avatars, video covers, UI chrome)
EXCLUDE_URL_KEYWORDS = (
    "avatar",
    "avt-",
    "user-avatar",
    "favicon",
    "logo",
    "tiktok-web-static",
    "obj/tiktok-web",
    "aweme-avatar",
    "musically-maliva-obj/1594805258216454",
    "video_cover",
    "origin_cover",
)

STICKER_MEDIA_URL_HINTS = (
    "sticker",
    "emoji",
    "im-",
    "im_",
    "giphy",
    "tenor",
    "gif",
    "webp",
    "chat",
    "aigc-sticker",
    "tos-",
)

ALLOWED_CONTENT_TYPES = {
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/png": ".png",
    "image/apng": ".png",
    "image/jpeg": ".jpg",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}

OnStickerCallback = Callable[[dict[str, Any]], Awaitable[None]]
OnScrollProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]
OnBrowserStatusCallback = Callable[[bool], Awaitable[None]]


def _guess_extension(url: str, content_type: str = "") -> str:
    ct = content_type.split(";")[0].strip().lower()
    if ct in ALLOWED_CONTENT_TYPES:
        return ALLOWED_CONTENT_TYPES[ct]
    path = urlparse(url).path.lower()
    for ext in (".webp", ".gif", ".png", ".apng", ".jpg", ".jpeg", ".mp4", ".webm"):
        if path.endswith(ext):
            return ".png" if ext == ".apng" else ext
    guessed, _ = mimetypes.guess_type(path)
    if guessed and guessed in ALLOWED_CONTENT_TYPES:
        return ALLOWED_CONTENT_TYPES[guessed]
    return ".webp"


def _pick_url_from_obj(obj: Any) -> Optional[str]:
    if isinstance(obj, str) and obj.startswith(("http://", "https://")):
        return obj
    if isinstance(obj, dict):
        for key in ("url_list", "urls"):
            lst = obj.get(key)
            if isinstance(lst, list):
                for item in lst:
                    if isinstance(item, str) and item.startswith(("http://", "https://")):
                        return item
        for key in ("url", "uri", "src"):
            val = obj.get(key)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
    return None


def extract_sticker_candidates_from_json(data: Any) -> list[dict[str, str]]:
    """Recursively extract sticker candidate dicts (url, name, id) from TikTok JSON."""
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return

        url = None
        for anim_key in (
            "animate_url",
            "animated_url",
            "animation_url",
            "dynamic_url",
            "sticker_url",
            "origin_url",
            "static_url",
            "image_url",
        ):
            if anim_key in node:
                url = _pick_url_from_obj(node[anim_key])
                if url:
                    break

        if not url and isinstance(node.get("images"), dict):
            orig = node["images"].get("original") or node["images"].get("fixed_height")
            if isinstance(orig, dict):
                url = _pick_url_from_obj(orig)

        if url and url not in seen_urls:
            lower_url = url.lower()
            if not any(bad in lower_url for bad in EXCLUDE_URL_KEYWORDS):
                seen_urls.add(url)
                sid = str(
                    node.get("id")
                    or node.get("sticker_id")
                    or node.get("set_id")
                    or hashlib.md5(url.encode("utf-8")).hexdigest()[:10]
                )
                name = str(
                    node.get("display_name")
                    or node.get("name")
                    or node.get("title")
                    or f"tiktok_{sid}"
                )
                results.append({"id": sid, "name": name, "url": url})

        for value in node.values():
            if isinstance(value, (dict, list)):
                _walk(value)

    _walk(data)
    return results


# JS snippet that locates the active TikTok chat message list and steps upward rapidly
_SCROLL_CHAT_STEP_JS = """
() => {
    const isScrollable = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        const oy = style.overflowY;
        if (oy !== 'auto' && oy !== 'scroll' && oy !== 'overlay') return false;
        return el.scrollHeight > el.clientHeight + 24;
    };

    const candidates = [];
    for (const el of document.querySelectorAll('div, section, ul, main')) {
        if (!isScrollable(el)) continue;
        const rect = el.getBoundingClientRect();
        if (rect.width < 200 || rect.height < 180) continue;
        const classHint = (el.className || '').toString().toLowerCase();
        candidates.push({
            el,
            rect,
            classHint,
            area: rect.width * rect.height,
        });
    }

    if (!candidates.length) {
        return { found: false, reason: 'No scrollable chat pane found on page' };
    }

    // Prefer the main chat message pane (to the right of the conversation sidebar)
    const nonSidebar = candidates.filter((c) => c.rect.left >= 180 && c.rect.width >= 320);
    const pool = nonSidebar.length ? nonSidebar : candidates;
    pool.sort((a, b) => {
        const scoreA = a.area + (a.classHint.includes('chat') || a.classHint.includes('message') ? 500000 : 0);
        const scoreB = b.area + (b.classHint.includes('chat') || b.classHint.includes('message') ? 500000 : 0);
        return scoreB - scoreA;
    });

    const el = pool[0].el;
    const prevTop = el.scrollTop;
    const prevHeight = el.scrollHeight;
    const stepSize = Math.max(300, Math.floor(el.clientHeight * 0.92));

    el.scrollTop = Math.max(0, el.scrollTop - stepSize);

    // Harvest rendered sticker/GIF media inside the chat pane
    const urls = new Set();
    for (const media of el.querySelectorAll('img, video source, video')) {
        const src = media.currentSrc || media.src || media.getAttribute('src');
        if (!src || !src.startsWith('http')) continue;
        const r = media.getBoundingClientRect();
        if (r.width < 44 || r.height < 44 || r.width > 540) continue;
        const ratio = r.width / Math.max(1, r.height);
        if (ratio < 0.45 || ratio > 2.2) continue;
        urls.add(src);
    }

    return {
        found: true,
        scrollTop: el.scrollTop,
        prevTop,
        scrollHeight: el.scrollHeight,
        prevHeight,
        atTop: el.scrollTop <= 4,
        urls: Array.from(urls),
    };
}
"""

# JS snippet to locate and click the N-th conversation item in the TikTok Messages left sidebar
_CLICK_CONVERSATION_JS = """
(index) => {
    const isScrollable = (el) => {
        const style = window.getComputedStyle(el);
        return (style.overflowY === 'auto' || style.overflowY === 'scroll' || style.overflowY === 'overlay')
            && el.scrollHeight > el.clientHeight + 10;
    };

    // Find left-side conversation list container
    const sidebars = [];
    for (const el of document.querySelectorAll('div, ul, aside, section')) {
        const rect = el.getBoundingClientRect();
        if (rect.left < 280 && rect.width >= 180 && rect.width <= 460 && rect.height >= 260) {
            if (isScrollable(el) || el.querySelectorAll('[data-e2e="chat-list-item"], [class*="ItemWrapper" i], [class*="ChatItem" i]').length >= 2) {
                sidebars.push({ el, rect });
            }
        }
    }

    let items = Array.from(document.querySelectorAll('[data-e2e="chat-list-item"]'));
    if (!items.length && sidebars.length) {
        const sb = sidebars[0].el;
        // Fallback: clickable rows inside the left sidebar with an avatar img and height 48..110px
        const rows = [];
        for (const child of sb.querySelectorAll('div, li, a')) {
            const r = child.getBoundingClientRect();
            if (r.width >= 160 && r.width <= 440 && r.height >= 48 && r.height <= 115 && child.querySelector('img')) {
                if (!rows.some((existing) => existing.contains(child) || child.contains(existing))) {
                    rows.push(child);
                }
            }
        }
        items = rows;
    }

    if (index >= items.length) {
        return { clicked: false, total: items.length };
    }
    const target = items[index];
    target.scrollIntoView({ block: 'center' });
    target.click();
    const label = (target.innerText || '').split('\\n')[0].trim().slice(0, 32) || `Chat ${index + 1}`;
    return { clicked: true, total: items.length, label };
}
"""


class TikTokCollector:
    """Manages a visible Chromium Playwright session to capture TikTok stickers."""

    def __init__(
        self,
        profile_dir: Path,
        capture_dir: Path,
        on_sticker: Optional[OnStickerCallback] = None,
        on_scroll_progress: Optional[OnScrollProgressCallback] = None,
        on_status: Optional[OnBrowserStatusCallback] = None,
    ) -> None:
        self.profile_dir = profile_dir
        self.capture_dir = capture_dir
        self.on_sticker = on_sticker
        self.on_scroll_progress = on_scroll_progress
        self.on_status = on_status

        self._playwright = None
        self._context = None
        self._page = None
        self._running = False
        self._seen_ids: set[str] = set()
        self._seen_urls: set[str] = set()
        self._lock = asyncio.Lock()
        self._download_sem = asyncio.Semaphore(12)

        self._autoscroll_task: Optional[asyncio.Task] = None
        self._autoscroll_stop = asyncio.Event()
        self._autoscroll_mode: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self._running and self._context is not None

    @property
    def is_autoscrolling(self) -> bool:
        return self._autoscroll_task is not None and not self._autoscroll_task.done()

    @property
    def autoscroll_mode(self) -> Optional[str]:
        return self._autoscroll_mode if self.is_autoscrolling else None

    def seed_known_ids(self, ids: set[str]) -> None:
        """Seed deduplication set from persisted stickers so restarts never overwrite state."""
        self._seen_ids.update(ids)

    def reset_dedup(self) -> None:
        self._seen_ids.clear()
        self._seen_urls.clear()

    async def launch(self, url: str = TIKTOK_MESSAGES_URL) -> None:
        """Launch a visible persistent Chromium browser and begin intercepting stickers."""
        if self.is_running and self._page is not None:
            try:
                await self._page.bring_to_front()
                return
            except Exception:
                await self.close()

        from playwright.async_api import async_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.capture_dir.mkdir(parents=True, exist_ok=True)

        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=False,
            viewport={"width": 1280, "height": 860},
            args=["--disable-blink-features=AutomationControlled"],
        )
        self._running = True
        self._context.on("close", self._on_context_closed)

        for existing_page in self._context.pages:
            self._attach_page_listeners(existing_page)
        self._context.on("page", self._attach_page_listeners)

        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
        await self._page.goto(url, wait_until="domcontentloaded")

    def _on_context_closed(self, _ctx: Any = None) -> None:
        self._running = False
        self._autoscroll_stop.set()
        self._context = None
        self._page = None
        if self.on_status:
            asyncio.create_task(self.on_status(False))

    def _attach_page_listeners(self, page: Any) -> None:
        page.on("response", lambda resp: asyncio.create_task(self._handle_response(resp)))

    async def close(self) -> None:
        await self.stop_auto_scroll()
        self._running = False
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

    async def _save_media_bytes(
        self,
        raw_bytes: bytes,
        url: str,
        content_type: str,
        name_hint: str = "",
        source: str = "tiktok",
    ) -> Optional[dict[str, Any]]:
        if not raw_bytes or len(raw_bytes) < 512:
            return None

        digest = hashlib.sha256(raw_bytes).hexdigest()
        short_id = digest[:12]
        async with self._lock:
            if short_id in self._seen_ids:
                return None
            self._seen_ids.add(short_id)

        ext = _guess_extension(url, content_type)
        safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", name_hint).strip("_")
        stem = f"{safe_name}_{short_id}" if safe_name else f"tiktok_{short_id}"
        dest = self.capture_dir / f"{stem}{ext}"
        await asyncio.to_thread(dest.write_bytes, raw_bytes)

        try:
            info = await asyncio.to_thread(inspect_media, dest)
            if info.width < 64 and info.height < 64:
                dest.unlink(missing_ok=True)
                return None
        except Exception:
            dest.unlink(missing_ok=True)
            return None

        record = {
            "id": short_id,
            "name": safe_name or f"sticker_{short_id}",
            "source": source,
            "source_url": url,
            "raw_path": str(dest),
            "filename": dest.name,
            "is_animated": info.is_animated,
            "width": info.width,
            "height": info.height,
            "n_frames": info.n_frames,
            "raw_bytes": len(raw_bytes),
            "status": "captured",
        }
        if self.on_sticker:
            await self.on_sticker(record)
        return record

    async def _download_url_via_context(
        self, url: str, name_hint: str = "", source: str = "tiktok-api"
    ) -> Optional[dict[str, Any]]:
        if not self._context or url in self._seen_urls:
            return None
        lower_url = url.lower()
        if any(bad in lower_url for bad in EXCLUDE_URL_KEYWORDS):
            return None
        self._seen_urls.add(url)
        async with self._download_sem:
            if not self._context:
                return None
            try:
                resp = await self._context.request.get(url, timeout=12000)
                if resp.status != 200:
                    return None
                ct = resp.headers.get("content-type", "")
                if ct.split(";")[0].strip().lower() == "image/jpeg":
                    return None
                body = await resp.body()
                return await self._save_media_bytes(body, url, ct, name_hint=name_hint, source=source)
            except Exception:
                return None

    async def _handle_response(self, response: Any) -> None:
        if not self._running:
            return
        try:
            if response.status != 200:
                return
            url = response.url
            lower_url = url.lower()
            headers = response.headers
            ct = headers.get("content-type", "").lower()

            # 1. Intercept TikTok Sticker JSON API responses
            if "application/json" in ct or "text/json" in ct:
                if any(kw in lower_url for kw in STICKER_API_KEYWORDS):
                    try:
                        payload = await response.json()
                    except Exception:
                        return
                    candidates = extract_sticker_candidates_from_json(payload)
                    for cand in candidates:
                        asyncio.create_task(
                            self._download_url_via_context(cand["url"], name_hint=cand["name"])
                        )
                return

            # 2. Intercept direct sticker media CDN loads
            base_ct = ct.split(";")[0].strip()
            if base_ct not in ALLOWED_CONTENT_TYPES or base_ct == "image/jpeg":
                return
            if any(bad in lower_url for bad in EXCLUDE_URL_KEYWORDS):
                return
            if url in self._seen_urls:
                return

            is_likely_sticker = (
                base_ct in ("image/webp", "image/gif", "image/apng")
                or any(hint in lower_url for hint in STICKER_MEDIA_URL_HINTS)
            )
            if not is_likely_sticker:
                return

            content_len = headers.get("content-length")
            if content_len and content_len.isdigit() and int(content_len) > 8 * 1024 * 1024:
                return

            self._seen_urls.add(url)
            body = await response.body()
            if len(body) > 8 * 1024 * 1024:
                return

            await self._save_media_bytes(body, url, base_ct, source="tiktok-cdn")
        except Exception:
            return

    def _active_page(self) -> Any:
        if not self._context:
            return None
        pages = self._context.pages
        if not pages:
            return None
        return pages[-1]

    async def scan_visible_stickers(self) -> int:
        """Scan currently visible <img>/<video> elements in parallel for cached stickers."""
        page = self._active_page()
        if not self.is_running or page is None:
            return 0

        js = """
        () => {
            const urls = new Set();
            const els = document.querySelectorAll('img, video source, video');
            for (const el of els) {
                const src = el.currentSrc || el.src || el.getAttribute('src');
                if (!src || !src.startsWith('http')) continue;
                const rect = el.getBoundingClientRect();
                if (rect.width < 48 || rect.height < 48 || rect.width > 540) continue;
                const ratio = rect.width / Math.max(1, rect.height);
                if (ratio < 0.45 || ratio > 2.2) continue;
                urls.add(src);
            }
            return Array.from(urls);
        }
        """
        try:
            found_urls: list[str] = await page.evaluate(js)
        except Exception:
            return 0

        tasks = [
            self._download_url_via_context(u, source="tiktok-dom")
            for u in found_urls
            if u not in self._seen_urls
        ]
        if not tasks:
            return 0
        results = await asyncio.gather(*tasks, return_exceptions=True)
        return sum(1 for r in results if isinstance(r, dict))

    async def start_auto_scroll(self, mode: str = "chat") -> None:
        """Start fast automatic scrolling of the current chat ('chat') or all chats ('all_chats')."""
        if not self.is_running:
            raise RuntimeError("TikTok browser is not open.")
        if self.is_autoscrolling:
            await self.stop_auto_scroll()

        self._autoscroll_stop.clear()
        self._autoscroll_mode = mode
        if mode == "all_chats":
            self._autoscroll_task = asyncio.create_task(self._auto_scan_all_chats_loop())
        else:
            self._autoscroll_task = asyncio.create_task(self._auto_scroll_single_chat_loop())

    async def stop_auto_scroll(self) -> None:
        self._autoscroll_stop.set()
        if self._autoscroll_task and not self._autoscroll_task.done():
            try:
                await asyncio.wait_for(self._autoscroll_task, timeout=3.0)
            except Exception:
                self._autoscroll_task.cancel()
        self._autoscroll_task = None
        self._autoscroll_mode = None

    async def _emit_scroll(self, running: bool, mode: str, step: int, message: str) -> None:
        if self.on_scroll_progress:
            await self.on_scroll_progress(
                {"running": running, "mode": mode, "step": step, "message": message}
            )

    async def _scroll_current_chat(
        self,
        mode: str,
        bg_downloads: set[asyncio.Task],
        prefix: str = "",
    ) -> tuple[int, bool]:
        """Fast-scroll the active TikTok chat pane upward until the top of history.

        Returns (steps_taken, found_chat_pane).
        """
        step = 0
        stagnant_at_top = 0
        last_height = -1
        found_any = False

        while not self._autoscroll_stop.is_set() and self.is_running:
            page = self._active_page()
            if page is None:
                break

            try:
                res = await page.evaluate(_SCROLL_CHAT_STEP_JS)
            except Exception:
                break

            if not res or not res.get("found"):
                return step, found_any

            found_any = True
            step += 1

            for u in res.get("urls") or []:
                if u not in self._seen_urls:
                    t = asyncio.create_task(self._download_url_via_context(u, source="tiktok-autoscroll"))
                    bg_downloads.add(t)
                    t.add_done_callback(bg_downloads.discard)

            scroll_height = res.get("scrollHeight", 0)
            at_top = bool(res.get("atTop", False))

            if at_top:
                if scroll_height != last_height:
                    stagnant_at_top = 0
                    last_height = scroll_height
                else:
                    stagnant_at_top += 1

                await self._emit_scroll(
                    True,
                    mode,
                    step,
                    f"{prefix}Loading older messages ({stagnant_at_top}/5)...",
                )
                if stagnant_at_top >= 5:
                    break
                await asyncio.sleep(0.45)
            else:
                stagnant_at_top = 0
                last_height = scroll_height
                if step % 3 == 0 or step == 1:
                    await self._emit_scroll(
                        True,
                        mode,
                        step,
                        f"{prefix}Scrolling chat... (step {step})",
                    )
                await asyncio.sleep(0.10)

        return step, found_any

    async def _auto_scroll_single_chat_loop(self) -> None:
        bg_downloads: set[asyncio.Task] = set()
        await self._emit_scroll(True, "chat", 0, "Scrolling current chat...")
        try:
            steps, found = await self._scroll_current_chat("chat", bg_downloads)
            if bg_downloads:
                await self._emit_scroll(True, "chat", steps, f"Finishing {len(bg_downloads)} downloads...")
                await asyncio.wait(bg_downloads, timeout=8.0)

            if not found:
                done_msg = "Open a chat in TikTok Messages first, then try again."
            elif self._autoscroll_stop.is_set():
                done_msg = "Auto-scroll stopped."
            else:
                done_msg = f"Finished scrolling chat ({steps} steps)."
            await self._emit_scroll(False, "chat", steps, done_msg)
        finally:
            self._autoscroll_mode = None

    async def _auto_scan_all_chats_loop(self) -> None:
        bg_downloads: set[asyncio.Task] = set()
        chat_idx = 0
        total_steps = 0
        await self._emit_scroll(True, "all_chats", 0, "Scanning all chats in sidebar...")
        try:
            while not self._autoscroll_stop.is_set() and self.is_running:
                page = self._active_page()
                if page is None:
                    break
                try:
                    clicked = await page.evaluate(_CLICK_CONVERSATION_JS, chat_idx)
                except Exception:
                    break
                if not clicked or not clicked.get("clicked"):
                    break

                total_chats = clicked.get("total", chat_idx + 1)
                label = clicked.get("label", f"Chat {chat_idx + 1}")
                prefix = f"[{chat_idx + 1}/{total_chats} {label}] "
                await self._emit_scroll(True, "all_chats", total_steps, f"{prefix}Opening chat...")
                await asyncio.sleep(0.7)

                steps, _ = await self._scroll_current_chat("all_chats", bg_downloads, prefix=prefix)
                total_steps += steps
                chat_idx += 1

            if bg_downloads:
                await self._emit_scroll(True, "all_chats", total_steps, f"Finishing {len(bg_downloads)} downloads...")
                await asyncio.wait(bg_downloads, timeout=10.0)

            if chat_idx == 0:
                done_msg = "No chats found in sidebar. Make sure you are on TikTok Messages."
            elif self._autoscroll_stop.is_set():
                done_msg = "Scan stopped."
            else:
                done_msg = f"Finished scanning {chat_idx} chat(s)."
            await self._emit_scroll(False, "all_chats", total_steps, done_msg)
        finally:
            self._autoscroll_mode = None
