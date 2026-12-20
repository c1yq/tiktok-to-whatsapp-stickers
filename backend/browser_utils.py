"""Shared Playwright browser launcher with automatic system Chrome/Edge fallback."""
from __future__ import annotations

from pathlib import Path
from typing import Any


async def launch_persistent_browser(
    playwright: Any,
    profile_dir: Path,
    viewport: dict[str, int],
    bypass_csp: bool = False,
) -> Any:
    """Launch a visible Chromium persistent context.

    Tries Playwright's bundled Chromium first, then falls back to system
    Google Chrome or Microsoft Edge so a standalone .exe works on any PC
    without needing `playwright install chromium`.
    """
    profile_dir.mkdir(parents=True, exist_ok=True)
    common: dict[str, Any] = {
        "user_data_dir": str(profile_dir),
        "headless": False,
        "viewport": viewport,
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if bypass_csp:
        common["bypass_csp"] = True

    last_err: Exception | None = None
    for channel in (None, "chrome", "msedge"):
        kwargs = dict(common)
        if channel is not None:
            kwargs["channel"] = channel
        try:
            return await playwright.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(
        f"Could not launch Chromium, Chrome, or Edge ({last_err}). "
        "Please install Google Chrome or Microsoft Edge."
    )
