"""
The files Chrome downloads while a task runs (a Download button, a PDF opened in Chrome's viewer, a `blob:` link, a
file behind the person's sign-in): browser-use's downloads watchdog saves them in its downloads folder, whatever started
them, since Chrome itself downloads them. The task waits for the ones still downloading, then each new file is uploaded
to the DOWNLOADS folder of XAAS (straight to storage, on a URL XAAS signs) and removed from this computer.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import mimetypes
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: How long the end of a task waits for files still downloading.
DOWNLOAD_WAIT_S = 120.0
#: A download that starts just as the agent ends (its last click) gets this long to show up.
DOWNLOAD_GRACE_S = 2.0
#: The most files one task keeps (XAAS refuses more).
MAX_DOWNLOADS = 20

#: Uploads one file: `(path, name, mime_type)` → what XAAS kept, or raises with the reason.
UploadFile = Callable[[Path, str, str], Awaitable[dict[str, Any]]]


@dataclass
class DownloadWatch:
    """Watches one task's downloads on `browser` (browser-use's BrowserSession): started with the task."""

    browser: Any
    #: The files listed before the task, with their modification time then (None: not on disk any more). browser-use
    #: lists a path once per session: a file downloaded again under the same name overwrites it and is not listed
    #: again, so it is told apart by its time.
    _before: dict[str, int | None] = field(default_factory=dict)
    _running: set[str] = field(default_factory=set)
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _last_start: float = 0.0

    def __post_init__(self) -> None:
        self._before = {name: _mtime(Path(name)) for name in self._files()}
        watchdog = getattr(self.browser, "_downloads_watchdog", None)
        if watchdog is not None:
            watchdog.register_download_callbacks(on_start=self._on_start, on_progress=self._on_progress)

    def close(self) -> None:
        watchdog = getattr(self.browser, "_downloads_watchdog", None)
        if watchdog is not None:
            with contextlib.suppress(Exception):
                watchdog.unregister_download_callbacks(on_start=self._on_start, on_progress=self._on_progress)

    def _files(self) -> list[str]:
        with contextlib.suppress(Exception):
            return list(self.browser.downloaded_files)
        return []

    def _on_start(self, info: dict[str, Any]) -> None:
        self._running.add(str(info.get("guid") or ""))
        self._last_start = time.monotonic()
        self._changed.set()

    def _on_progress(self, info: dict[str, Any]) -> None:
        if info.get("state") in {"completed", "canceled"}:
            self._running.discard(str(info.get("guid") or ""))
            self._changed.set()

    @property
    def running(self) -> int:
        return len(self._running)

    async def settle(self, timeout: float = DOWNLOAD_WAIT_S, grace: float = DOWNLOAD_GRACE_S) -> None:
        """Waits until no file is downloading (and none started in the last `grace` seconds), `timeout` at most."""
        deadline = time.monotonic() + timeout
        await asyncio.sleep(min(grace, timeout))
        while time.monotonic() < deadline:
            if not self._running and time.monotonic() - self._last_start >= grace:
                break
            self._changed.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), min(1.0, max(0.0, deadline - time.monotonic())))
        if self._running:
            logger.info("%d download(s) still running after %.0f s: left out", len(self._running), timeout)
        # The watchdog records a finished file a moment after Chrome says it is done.
        await asyncio.sleep(0.5)

    def new_files(self) -> list[Path]:
        """Files downloaded since the task started that are on disk, in order."""
        seen: list[Path] = []
        for name in self._files():
            path = Path(name)
            mtime = _mtime(path)
            if mtime is None or path in seen:
                continue
            if name not in self._before or self._before[name] != mtime:
                seen.append(path)
        return seen

    def forget(self, path: Path) -> None:
        """`path` is gone from this computer: browser-use stops listing it, so the agent is not shown a file that is
        not there and a later download under the same name is listed again."""
        files = getattr(self.browser, "_downloaded_files", None)
        if isinstance(files, list):
            with contextlib.suppress(ValueError):
                files.remove(str(path))


async def ensure_download_listeners(browser: Any) -> None:
    """Makes Chrome save downloads where browser-use's watchdog lists them, on the current CDP connection.

    browser-use sets this up once per browser (`Browser.setDownloadBehavior` and the `downloadWillBegin` /
    `downloadProgress` handlers) and only sets it up again after a stop. After the CDP WebSocket drops and reconnects
    (the computer slept, say), Chrome forgets the download behaviour of the old connection and the new client has no
    handlers: files went to the person's Downloads folder and the task saw none. Set up again here, before each task,
    when the current client has no download handler. Private parts of browser-use, pinned < 1.0."""
    watchdog = getattr(browser, "_downloads_watchdog", None)
    client = getattr(browser, "_cdp_client_root", None)
    if watchdog is None or client is None:
        return
    handlers = getattr(getattr(client, "_event_registry", None), "_handlers", None)
    if not isinstance(handlers, dict) or "Browser.downloadWillBegin" in handlers:
        return
    target_id = getattr(browser, "agent_focus_target_id", None)
    if not target_id:
        return
    logger.info("Setting up downloads again on the reconnected Chrome")
    try:
        object.__setattr__(watchdog, "_download_cdp_session_setup", False)
        await watchdog.attach_to_target(target_id)
    except Exception:
        logger.warning("Downloads could not be set up again", exc_info=True)


def _mtime(path: Path) -> int | None:
    """When `path` was last written (ns), None when it is not a file on disk."""
    try:
        return path.stat().st_mtime_ns if path.is_file() else None
    except OSError:
        return None


def mime_type_of(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


async def keep_downloads(watch: DownloadWatch, upload: UploadFile | None) -> list[dict[str, Any]]:
    """Uploads the task's new files with `upload` (None: no DOWNLOADS folder, nothing kept) and removes them from this
    computer. A file XAAS refuses is skipped: the task's answer still goes through."""
    kept: list[dict[str, Any]] = []
    for path in watch.new_files():
        try:
            if upload is not None and len(kept) < MAX_DOWNLOADS:
                kept.append(await upload(path, path.name, mime_type_of(path)))
                logger.info("Kept download %s (%d bytes)", path.name, path.stat().st_size)
        except Exception as error:
            logger.warning("Download %s was not kept: %s", path.name, error)
        finally:
            with contextlib.suppress(OSError):
                path.unlink()
            watch.forget(path)
    return kept
