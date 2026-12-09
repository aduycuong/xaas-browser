"""The tray icon: status, Pair, Headless, Restart Chrome, Open logs, Unpair, Quit."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from collections.abc import Callable

import pystray
from PIL import Image, ImageDraw

from xaas_browser import __version__
from xaas_browser.agent import AgentRuntime, AgentStatus
from xaas_browser.config import data_dir, logs_dir
from xaas_browser.ui.logo import app_logo
from xaas_browser.ui.pair_window import PairWindow, run_on_loop

logger = logging.getLogger(__name__)

_COLORS = {"online": "#1e8e3e", "connecting": "#f9ab00", "offline": "#9aa0a6", "unpaired": "#1a73e8", "error": "#d93025"}
_LABELS = {"online": "Online", "connecting": "Connecting…", "offline": "Offline – retrying", "unpaired": "Not paired", "error": "Error – restarting"}


def _icon_image(state: str) -> Image.Image:
    """The app logo with a dot for the status in the corner."""
    image = app_logo(64)
    ImageDraw.Draw(image).ellipse((42, 42, 63, 63), fill=_COLORS.get(state, "#9aa0a6"), outline="white", width=3)
    return image


def _open_path(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - opening our own folder
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])  # noqa: S603, S607
    else:
        subprocess.Popen(["xdg-open", path])  # noqa: S603, S607


def run_tray(runtime: AgentRuntime, loop: asyncio.AbstractEventLoop, on_quit: Callable[[], None]) -> None:
    def call(coroutine) -> None:  # type: ignore[no-untyped-def]
        asyncio.run_coroutine_threadsafe(coroutine, loop)

    pair_window = PairWindow(run_on_loop(loop, runtime.pair))

    def pair(_icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        pair_window.open()

    def status_text(_item: pystray.MenuItem) -> str:
        status = runtime.status
        sessions = runtime.remote_sessions
        chrome = "Chrome running" if runtime.chrome.running else "Chrome closed"
        extra = f" · {sessions} viewing" if sessions else ""
        return f"{_LABELS.get(status.state, status.state)} · {chrome}{extra}"

    def quit_app(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        icon.visible = False
        icon.stop()
        on_quit()

    menu = pystray.Menu(
        pystray.MenuItem(f"XAAS Browser {__version__}", None, enabled=False),
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.MenuItem(lambda _item: runtime.status.detail[:60] or " ", None, enabled=False),
        pystray.MenuItem(lambda _item: f"Running task: {task.task[:50]}" if (task := runtime.running_task) else "No task running", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Pair with XAAS…", pair, default=True),
        pystray.MenuItem("Headless (no window)", lambda: call(runtime.set_headless(not runtime.settings.headless)), checked=lambda _item: runtime.settings.headless),
        pystray.MenuItem("Restart Chrome", lambda: call(runtime.restart_chrome())),
        pystray.MenuItem("Open data folder", lambda: _open_path(str(data_dir()))),
        pystray.MenuItem("Open logs", lambda: _open_path(str(logs_dir()))),
        pystray.MenuItem("Unpair", lambda: call(runtime.unpair()), enabled=lambda _item: runtime.status.state != "unpaired"),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_app),
    )
    icon = pystray.Icon("xaas-browser", _icon_image(runtime.status.state), f"XAAS Browser {__version__}", menu)

    def on_status(status: AgentStatus) -> None:
        icon.icon = _icon_image(status.state)
        icon.title = f"XAAS Browser {__version__} – {_LABELS.get(status.state, status.state)}"
        icon.update_menu()
        if status.state == "unpaired" and icon.HAS_NOTIFICATION:
            try:
                icon.notify("Paste a pairing code from XAAS to connect this browser.", "XAAS Browser")
            except Exception:
                logger.debug("Notification failed", exc_info=True)

    runtime.listeners.append(on_status)
    icon.run()
