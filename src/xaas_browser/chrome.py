"""The agent's Chrome: the real Google Chrome installed on this computer, with a profile of its own."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import platform
from collections.abc import Awaitable, Callable
from pathlib import Path

from browser_use import Browser
from browser_use.browser.profile import BrowserProfile

from xaas_browser.config import profile_dir

logger = logging.getLogger(__name__)


def _keep_profile_in_place() -> None:
    """browser-use copies a Chrome profile to a new temp folder each time it starts one (so that it never locks the
    person's everyday profile). The agent's profile is its own: copied, every sign-in made in Chrome went to the copy
    and was gone at the next start, and a copy was left in the temp folder each time. Chrome runs on the profile
    itself instead. Private part of browser-use, pinned < 1.0."""
    BrowserProfile._copy_profile = lambda self: None  # type: ignore[method-assign]


_keep_profile_in_place()

#: How long Chrome gets to close by itself (and write its profile) before it is killed.
GRACEFUL_CLOSE_S = 2.0
#: Room for Chrome's tab strip, address bar and borders around the page, in a shown window.
WINDOW_FRAME = (16, 88)


def window_args(window: tuple[int, int] | None, *, headless: bool) -> dict:
    """Browser arguments for a page of `window` CSS pixels at scale 1 (the same on a small or a large screen):
    Chrome draws the page at that size even when its window is smaller than the page, and the stream and the agent's
    screenshots show all of it. None: the page follows the window (and the window the screen)."""
    if window is None:
        return {}
    width, height = window
    args: dict = {"viewport": {"width": width, "height": height}, "device_scale_factor": 1.0}
    if not headless:
        args["window_size"] = {"width": width + WINDOW_FRAME[0], "height": height + WINDOW_FRAME[1]}
    return args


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


def _close_with_last_tab(browser: Browser, on_last_tab_closed: Callable[[], None]) -> None:
    """Let the person close Chrome. browser-use opens a new tab when the last one closes (to keep Chrome alive for its
    agent): its focus recovery and its about:blank watchdog. Then the window came back each time it was closed. Both
    are replaced on this browser so that no tab left means Chrome closed. Private parts of browser-use, pinned < 1.0."""

    async def no_tab_left() -> bool:
        with contextlib.suppress(Exception):
            return browser.is_cdp_connected and not await browser._cdp_get_all_pages()
        return False

    manager = browser.session_manager
    if manager is not None:
        recover = manager._recover_agent_focus

        async def recover_unless_closed(target_id: str) -> None:
            if await no_tab_left():
                on_last_tab_closed()
                return
            await recover(target_id)

        object.__setattr__(manager, "_recover_agent_focus", recover_unless_closed)

    watchdog = getattr(browser, "_aboutblank_watchdog", None)
    if watchdog is not None:

        async def report_instead_of_new_tab() -> None:
            if await no_tab_left():
                on_last_tab_closed()

        object.__setattr__(watchdog, "_check_and_ensure_about_blank_tab", report_instead_of_new_tab)


class ChromeController:
    """Starts, stops and restarts Chrome (shown or headless). Safe to call from several tasks: one lock.

    When the person closes Chrome (its last tab), it stays closed: it is stopped and `on_closed` runs. It starts again
    only when asked (Remote control, Restart Chrome)."""

    def __init__(self, *, chrome_path: str = "", window: tuple[int, int] | None = None) -> None:
        self._browser: Browser | None = None
        self._headless = True
        #: The page size Chrome starts with (None: the screen's). Changed by the agent, used at the next start.
        self.window = window
        self._started_window: tuple[int, int] | None = None
        self._chrome_path = chrome_path
        self._lock = asyncio.Lock()
        self._closing: asyncio.Task[None] | None = None
        #: Called after the person closed Chrome (and it was stopped).
        self.on_closed: list[Callable[[], Awaitable[None]]] = []

    @property
    def running(self) -> bool:
        return self._browser is not None and self._browser.is_cdp_connected

    @property
    def headless(self) -> bool:
        return self._headless

    @property
    def started_window(self) -> tuple[int, int] | None:
        """The page size of the running Chrome (None: the screen's)."""
        return self._started_window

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
                **window_args(self.window, headless=headless),
            )
            if Path(str(browser.browser_profile.user_data_dir)) != profile_dir():
                logger.warning("Chrome profile is %s, not %s: sign-ins will not be kept", browser.browser_profile.user_data_dir, profile_dir())
            logger.info("Starting Chrome (%s, headless=%s, page %s)", executable, headless, "x".join(map(str, self.window)) if self.window else "screen size")
            try:
                await browser.start()
            except Exception as error:
                raise ChromeError(f"Chrome could not start: {error}") from error
            self._browser = browser
            self._headless = headless
            self._started_window = self.window
            _close_with_last_tab(browser, lambda: self._closed_by_person(browser))
            return browser

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def restart(self, *, headless: bool) -> Browser:
        await self.stop()
        return await self.ensure_started(headless=headless)

    def _closed_by_person(self, browser: Browser) -> None:
        """Runs inside browser-use's event handling: the stop happens in a task of its own."""
        if self._browser is browser and (self._closing is None or self._closing.done()):
            self._closing = asyncio.get_running_loop().create_task(self._stop_closed(browser), name="chrome-closed")

    async def _stop_closed(self, browser: Browser) -> None:
        async with self._lock:
            if self._browser is not browser:
                return
            logger.info("Chrome was closed (no tab left)")
            await self._stop_locked()
        for callback in list(self.on_closed):
            try:
                await callback()
            except Exception:
                logger.exception("Handling the closed Chrome failed")

    async def _stop_locked(self) -> None:
        browser, self._browser = self._browser, None
        if browser is None:
            return
        # Closed through CDP first, Chrome writes its cookies and sessions to the profile; killed at once, the last
        # sign-in could be lost. kill() then cleans up browser-use's side.
        with contextlib.suppress(Exception):
            if browser.is_cdp_connected and browser.cdp_client is not None:
                await asyncio.wait_for(browser.cdp_client.send.Browser.close(), timeout=GRACEFUL_CLOSE_S)
                await asyncio.sleep(GRACEFUL_CLOSE_S)
        try:
            await browser.kill()
        except Exception:
            logger.debug("Chrome did not stop cleanly", exc_info=True)
