"""The agent's Chrome: the real Google Chrome installed on this computer, with a profile of its own."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
from pathlib import Path

from browser_use import Browser

from xaas_browser.config import profile_dir

logger = logging.getLogger(__name__)


def find_chrome(configured: str = "") -> str | None:
    """The Chrome to launch: the configured path, else Google Chrome where installers put it."""
    if configured and Path(configured).is_file():
        return configured
    system = platform.system()
    candidates: list[Path] = []
    if system == "Windows":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            root = os.environ.get(env)
            if root:
                candidates.append(Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe")
    elif system == "Darwin":
        candidates.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    else:
        candidates += [Path("/usr/bin/google-chrome"), Path("/usr/bin/google-chrome-stable"), Path("/opt/google/chrome/chrome")]
    return next((str(path) for path in candidates if path.is_file()), None)


class ChromeError(RuntimeError):
    pass


class ChromeController:
    """Starts, stops and restarts Chrome (shown or headless). Safe to call from several tasks: one lock."""

    def __init__(self, *, chrome_path: str = "") -> None:
        self._browser: Browser | None = None
        self._headless = False
        self._chrome_path = chrome_path
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._browser is not None and self._browser.is_cdp_connected

    @property
    def headless(self) -> bool:
        return self._headless

    async def ensure_started(self, *, headless: bool) -> Browser:
        """The running Chrome, started first if needed (also after the person closed its window)."""
        async with self._lock:
            if self._browser is not None and self._browser.is_cdp_connected:
                return self._browser
            await self._stop_locked()
            executable = find_chrome(self._chrome_path)
            if executable is None:
                raise ChromeError("Google Chrome is not installed on this computer. Install it, or set its path in settings.json.")
            browser = Browser(
                headless=headless,
                user_data_dir=str(profile_dir()),
                executable_path=executable,
                keep_alive=True,
                # A real browser: none of browser-use's extensions or element highlights.
                enable_default_extensions=False,
                highlight_elements=False,
            )
            logger.info("Starting Chrome (%s, headless=%s)", executable, headless)
            try:
                await browser.start()
            except Exception as error:
                raise ChromeError(f"Chrome could not start: {error}") from error
            self._browser = browser
            self._headless = headless
            return browser

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def restart(self, *, headless: bool) -> Browser:
        await self.stop()
        return await self.ensure_started(headless=headless)

    async def _stop_locked(self) -> None:
        browser, self._browser = self._browser, None
        if browser is None:
            return
        try:
            await browser.kill()
        except Exception:
            logger.debug("Chrome did not stop cleanly", exc_info=True)
