"""
Remote-control sessions. XAAS sends `remote.start` with a session key; the hub starts Chrome if needed, offers a
WebRTC peer (video of the screencast + data channel `control`) through `/api/browser-agent/session`, then reads the
viewer's answer from `browserSessions/{sessionKey}`. All sessions share one screencast.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription

from xaas_browser.api_client import AgentApi
from xaas_browser.chrome import ChromeController
from xaas_browser.remote.cdp import apply_control_event, capture_frame, get_viewport_size, start_screencast, stop_screencast
from xaas_browser.remote.encoder import use_screen_encoder
from xaas_browser.remote.messages import MouseControlEvent, parse_control_event
from xaas_browser.remote.track_relay import StreamTrackRelay
from xaas_browser.remote.video_track import CDPVideoStreamTrack
from xaas_browser.rtdb_stream import StreamClosed, stream_path

if TYPE_CHECKING:
    from browser_use.browser.session import CDPSession

logger = logging.getLogger(__name__)

use_screen_encoder()

SESSIONS_PATH = "browserSessions"
#: The viewer has this long to answer the offer.
ANSWER_TIMEOUT_S = 60
#: Refresh a still page this often, so the viewer does not see a frozen picture.
STALE_POLL_MS = 400
VIEWPORT_TTL_S = 2.0


@dataclass
class _Session:
    key: str
    peer: RTCPeerConnection
    watcher: asyncio.Task[None] | None = None
    connected: bool = False
    closed: bool = False


@dataclass
class _Feed:
    cdp: Any
    source: CDPVideoStreamTrack = field(default_factory=CDPVideoStreamTrack)
    relay: StreamTrackRelay = field(default_factory=StreamTrackRelay)
    deactivate: Callable[[], None] | None = None
    poll_task: asyncio.Task[None] | None = None
    viewport: tuple[int, int] | None = None
    viewport_at: float = 0.0


def _ice_servers(raw: list[dict[str, Any]]) -> list[RTCIceServer]:
    servers = [RTCIceServer(urls=server["urls"], username=server.get("username"), credential=server.get("credential")) for server in raw if server.get("urls")]
    return servers or [RTCIceServer(urls=["stun:stun.l.google.com:19302"])]


def _route(peer: RTCPeerConnection) -> str:
    """How the video goes, for the log: direct (host), through NAT (srflx) or through the TURN relay (relay)."""
    with contextlib.suppress(Exception):
        connection = peer.getTransceivers()[0].sender.transport.transport._connection
        pair = next(iter(connection._nominated.values()))
        local, remote = pair.local_candidate, pair.remote_candidate
        return f" ({local.type} {local.host} -> {remote.type} {remote.host}:{remote.port}, {local.transport})"
    return ""


class RemoteHub:
    def __init__(self, chrome: ChromeController, *, headless: Callable[[], bool], database_url: str, api: AgentApi) -> None:
        self._chrome = chrome
        self._headless = headless
        self._database_url = database_url
        self._api = api
        self._sessions: dict[str, _Session] = {}
        self._feed: _Feed | None = None
        self._lock = asyncio.Lock()
        self._controls: asyncio.Queue[str | bytes] = asyncio.Queue(maxsize=500)
        self._control_task: asyncio.Task[None] | None = None
        self.on_change: Callable[[], None] = lambda: None

    @property
    def session_count(self) -> int:
        return sum(1 for session in self._sessions.values() if not session.closed)

    async def start(self, session_key: str, ice_servers: list[dict[str, Any]], url: str | None = None) -> None:
        if session_key in self._sessions:
            return
        try:
            browser = await self._chrome.ensure_started(headless=self._headless())
            if url:
                await browser.navigate_to(url)
            feed = await self._ensure_feed()
            peer = RTCPeerConnection(RTCConfiguration(iceServers=_ice_servers(ice_servers)))
            session = _Session(key=session_key, peer=peer)
            self._sessions[session_key] = session
            peer.addTrack(feed.relay.subscribe())
            channel = peer.createDataChannel("control")
            channel.on("message", self._enqueue_control)

            @peer.on("connectionstatechange")
            async def _on_state() -> None:
                state = peer.connectionState
                logger.info("Remote session %s... is %s%s", session_key[:6], state, _route(peer) if state == "connected" else "")
                if state == "connected" and not session.connected:
                    session.connected = True
                    await self._report(session_key, "connected")
                elif state in {"failed", "closed"}:
                    await self.stop(session_key, report="failed" if state == "failed" else "closed")

            # aiortc gathers every ICE candidate in setLocalDescription: the SDP is complete (no trickle).
            await peer.setLocalDescription(await peer.createOffer())
            await self._api.session_update(session_key, "offered", sdp=peer.localDescription.sdp)
            session.watcher = asyncio.create_task(self._watch(session), name=f"remote-{session_key[:6]}")
            self.on_change()
        except Exception as error:
            logger.exception("Remote session %s... could not start", session_key[:6])
            await self.stop(session_key, report="failed", error=str(error))

    async def stop(self, session_key: str, *, report: str | None = None, error: str | None = None) -> None:
        session = self._sessions.pop(session_key, None)
        if session is not None and not session.closed:
            session.closed = True
            if session.watcher is not None and session.watcher is not asyncio.current_task():
                session.watcher.cancel()
            with contextlib.suppress(Exception):
                await session.peer.close()
        if report:
            await self._report(session_key, report, error=error)
        if not self._sessions:
            await self._stop_feed()
        self.on_change()

    async def stop_all(self) -> None:
        for key in list(self._sessions):
            await self.stop(key, report="closed")
        if self._control_task is not None:
            self._control_task.cancel()
            self._control_task = None

    async def _report(self, session_key: str, status: str, *, error: str | None = None) -> None:
        try:
            await self._api.session_update(session_key, status, error=error)
        except Exception:
            # The session may be gone on XAAS already (the viewer left).
            logger.debug("Session update %s failed", status, exc_info=True)

    async def _watch(self, session: _Session) -> None:
        """Reads the session until it is closed on XAAS (or removed); applies the viewer's answer once it comes."""
        deadline = asyncio.create_task(self._answer_deadline(session))
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                while not session.closed:
                    try:
                        async for event in stream_path(client, self._database_url, f"{SESSIONS_PATH}/{session.key}"):
                            parts = [part for part in event.path.split("/") if part]
                            if not parts and event.data is None and event.kind == "put":
                                return await self.stop(session.key)
                            # put / patch at the root carry the fields; a deeper put carries one field.
                            value = event.data if not parts else {parts[0]: event.data}
                            if not isinstance(value, dict):
                                continue
                            answer = value.get("answer")
                            if session.peer.remoteDescription is None and isinstance(answer, dict) and answer.get("sdp"):
                                await session.peer.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type="answer"))
                            if value.get("status") == "closed":
                                return await self.stop(session.key)
                    except asyncio.CancelledError:
                        raise
                    except StreamClosed as error:
                        logger.warning("Session stream closed: %s", error)
                        return await self.stop(session.key, report="failed", error="The agent could not read the session.")
                    except Exception:
                        logger.debug("Session stream dropped, reconnecting", exc_info=True)
                    await asyncio.sleep(1)
        finally:
            deadline.cancel()

    async def _answer_deadline(self, session: _Session) -> None:
        await asyncio.sleep(ANSWER_TIMEOUT_S)
        if not session.closed and session.peer.remoteDescription is None:
            # Shielded: stopping cancels the watcher, whose cleanup cancels this task.
            await asyncio.shield(self.stop(session.key, report="failed", error="The viewer did not answer in time."))

    async def _ensure_feed(self) -> _Feed:
        async with self._lock:
            if self._feed is not None:
                return self._feed
            browser = await self._chrome.ensure_started(headless=self._headless())
            cdp: CDPSession = await browser.get_or_create_cdp_session()
            feed = _Feed(cdp=cdp)
            feed.relay.attach_source(feed.source)
            feed.deactivate = await start_screencast(cdp, feed.source.push_frame)
            with contextlib.suppress(Exception):
                feed.source.push_frame(await capture_frame(cdp))
            feed.poll_task = asyncio.create_task(self._poll_still(feed), name="screencast-poll")
            self._feed = feed
            if self._control_task is None:
                self._control_task = asyncio.create_task(self._run_controls(), name="remote-controls")
            return feed

    async def _stop_feed(self) -> None:
        async with self._lock:
            feed, self._feed = self._feed, None
            if feed is None:
                return
            if feed.poll_task is not None:
                feed.poll_task.cancel()
            if feed.deactivate is not None:
                feed.deactivate()
            await stop_screencast(feed.cdp)
            feed.source.stop()

    async def _poll_still(self, feed: _Feed) -> None:
        while True:
            await asyncio.sleep(STALE_POLL_MS / 1000)
            if not feed.source.stale_for_ms(STALE_POLL_MS):
                continue
            try:
                feed.source.push_frame(await capture_frame(feed.cdp))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Still-page capture failed", exc_info=True)

    def _enqueue_control(self, message: str | bytes) -> None:
        try:
            self._controls.put_nowait(message)
        except asyncio.QueueFull:
            logger.debug("Control queue full, dropping an event")

    async def _run_controls(self) -> None:
        """Applies control events in order, one at a time."""
        while True:
            message = await self._controls.get()
            event = parse_control_event(message)
            feed = self._feed
            if event is None or feed is None:
                continue
            try:
                viewport = await self._viewport(feed, refresh=isinstance(event, MouseControlEvent) and event.event == "mousePressed")
                await apply_control_event(feed.cdp, event, viewport)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Control event failed: %r", event, exc_info=True)

    async def _viewport(self, feed: _Feed, *, refresh: bool) -> tuple[int, int]:
        now = time.monotonic()
        if refresh or feed.viewport is None or now - feed.viewport_at > VIEWPORT_TTL_S:
            feed.viewport = await get_viewport_size(feed.cdp)
            feed.viewport_at = now
        return feed.viewport

