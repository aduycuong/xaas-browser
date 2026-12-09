"""Screencast and input over CDP (ported from boxx-browser-use `cdp_stream.py`, plus navigate and history)."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from xaas_browser.remote.messages import (
    ControlEvent,
    HistoryControlEvent,
    KeyControlEvent,
    MouseControlEvent,
    NavigateControlEvent,
    TextControlEvent,
)

if TYPE_CHECKING:
    from browser_use.browser.session import CDPSession

logger = logging.getLogger(__name__)

ViewportSize = tuple[int, int]

#: Lower quality and size cut encode time and bandwidth (the biggest win for lag).
SCREENCAST_QUALITY = 70
#: Up to full HD either way (a landscape or a portrait page): a smaller video, scaled up again on the viewer's
#: screen, blurred the text. The area cap keeps a large page from costing more to encode than 1920 x 1200.
SCREENCAST_MAX_WIDTH = 1920
SCREENCAST_MAX_HEIGHT = 1920
SCREENCAST_MAX_PIXELS = 1920 * 1200


async def get_viewport_size(cdp_session: CDPSession) -> ViewportSize:
    metrics = await cdp_session.cdp_client.send.Page.getLayoutMetrics(session_id=cdp_session.session_id)
    viewport = metrics.get("cssVisualViewport") or metrics.get("visualViewport") or {}
    width, height = viewport.get("clientWidth"), viewport.get("clientHeight")
    if not width or not height:
        raise RuntimeError("Could not read the viewport size")
    return int(width), int(height)


async def start_screencast(cdp_session: CDPSession, on_frame: Callable[[bytes], None]) -> Callable[[], None]:
    """Starts pushing JPEG frames to `on_frame`; returns a function that makes the handler ignore later frames."""
    session_id = cdp_session.session_id
    active = True

    def on_screencast_frame(event: Any, event_session_id: str | None) -> None:
        if not active or event_session_id != session_id:
            return
        on_frame(base64.b64decode(event["data"]))
        asyncio.create_task(_ack(cdp_session, event["sessionId"]))

    cdp_session.cdp_client.register.Page.screencastFrame(on_screencast_frame)
    await cdp_session.cdp_client.send.Page.startScreencast(
        params={"format": "jpeg", "quality": SCREENCAST_QUALITY, "maxWidth": SCREENCAST_MAX_WIDTH, "maxHeight": SCREENCAST_MAX_HEIGHT, "everyNthFrame": 1},
        session_id=session_id,
    )

    def deactivate() -> None:
        nonlocal active
        active = False

    return deactivate


async def stop_screencast(cdp_session: CDPSession) -> None:
    try:
        await cdp_session.cdp_client.send.Page.stopScreencast(session_id=cdp_session.session_id)
    except Exception:
        logger.debug("stopScreencast failed", exc_info=True)


async def capture_frame(cdp_session: CDPSession) -> bytes:
    """
    A one-off frame: the screencast only sends frames when the page paints, so a still page would look frozen.
    The screen as it is, with no clip: a clip with a scale makes Chrome resize the page to draw it, and the page
    visibly jumped in Chrome itself at each of these frames. The video scales it like the screencast (`fit_frame`).
    """
    result = await cdp_session.cdp_client.send.Page.captureScreenshot(
        params={"format": "jpeg", "quality": SCREENCAST_QUALITY, "fromSurface": True},
        session_id=cdp_session.session_id,
    )
    return base64.b64decode(result["data"])


def fit_size(width: int, height: int) -> tuple[int, int]:
    """The size of a video frame: the image scaled to fit the screencast's box, in even pixels (what the encoder wants).
    Screencast frames and still frames then have one size, and the video does not switch sizes between them."""
    scale = min(1.0, SCREENCAST_MAX_WIDTH / width, SCREENCAST_MAX_HEIGHT / height, (SCREENCAST_MAX_PIXELS / (width * height)) ** 0.5)
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


async def _ack(cdp_session: CDPSession, frame_session_id: int) -> None:
    try:
        await cdp_session.cdp_client.send.Page.screencastFrameAck(params={"sessionId": frame_session_id}, session_id=cdp_session.session_id)
    except Exception:
        logger.debug("screencastFrameAck failed", exc_info=True)


async def apply_control_event(cdp_session: CDPSession, event: ControlEvent, viewport: ViewportSize) -> None:
    send = cdp_session.cdp_client.send
    sid = cdp_session.session_id
    if isinstance(event, MouseControlEvent):
        width, height = viewport
        params: dict[str, Any] = {"type": event.event, "x": max(0.0, min(width, event.x * width)), "y": max(0.0, min(height, event.y * height))}
        if event.button is not None:
            params["button"] = event.button
        if event.clickCount is not None:
            params["clickCount"] = event.clickCount
        if event.event == "mouseWheel":
            params["deltaX"], params["deltaY"] = event.deltaX, event.deltaY
        await send.Input.dispatchMouseEvent(params=params, session_id=sid)
    elif isinstance(event, TextControlEvent):
        await send.Input.insertText(params={"text": event.text}, session_id=sid)
    elif isinstance(event, KeyControlEvent):
        await _apply_key_event(cdp_session, event)
    elif isinstance(event, NavigateControlEvent):
        await send.Page.navigate(params={"url": event.url}, session_id=sid)
    elif isinstance(event, HistoryControlEvent):
        if event.action == "reload":
            await send.Page.reload(params={}, session_id=sid)
        else:
            history = await send.Page.getNavigationHistory(session_id=sid)
            index = history["currentIndex"] + (-1 if event.action == "back" else 1)
            entries = history["entries"]
            if 0 <= index < len(entries):
                await send.Page.navigateToHistoryEntry(params={"entryId": entries[index]["id"]}, session_id=sid)


_SPECIAL_TEXT = {"Enter": "\r", "Tab": "\t"}
_NAMED_KEYS = {
    "Enter": 13, "Escape": 27, "Backspace": 8, "Tab": 9, "Space": 32, "ArrowUp": 38, "ArrowDown": 40, "ArrowLeft": 37,
    "ArrowRight": 39, "Delete": 46, "Home": 36, "End": 35, "PageUp": 33, "PageDown": 34,
}


def windows_virtual_key_code(code: str, key: str) -> int | None:
    if code in _NAMED_KEYS:
        return _NAMED_KEYS[code]
    if len(key) == 1:
        return ord(key.upper())
    if match := re.fullmatch(r"Key([A-Z])", code):
        return ord(match.group(1))
    if match := re.fullmatch(r"Digit(\d)", code):
        return ord(match.group(1))
    return None


async def _apply_key_event(cdp_session: CDPSession, event: KeyControlEvent) -> None:
    code = event.code or ("Unidentified" if len(event.key) == 1 else event.key)
    params: dict[str, Any] = {"type": event.event, "key": event.key, "code": code}
    virtual = windows_virtual_key_code(code, event.key)
    if virtual is not None:
        params["windowsVirtualKeyCode"] = params["nativeVirtualKeyCode"] = virtual
    if event.event == "keyDown" and event.key in _SPECIAL_TEXT:
        params["text"] = params["unmodifiedText"] = _SPECIAL_TEXT[event.key]
    await cdp_session.cdp_client.send.Input.dispatchKeyEvent(params=params, session_id=cdp_session.session_id)
    printable = event.key if event.event == "keyDown" and len(event.key) == 1 and ord(event.key) >= 32 else None
    if printable is not None:
        await cdp_session.cdp_client.send.Input.dispatchKeyEvent(
            params={"type": "char", "key": event.key, "code": code, "text": printable, "unmodifiedText": printable, "windowsVirtualKeyCode": ord(printable), "nativeVirtualKeyCode": ord(printable)},
            session_id=cdp_session.session_id,
        )
