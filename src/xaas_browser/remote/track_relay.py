"""Fans one screencast track out to several viewers (ported from boxx-browser-use)."""

from __future__ import annotations

import asyncio
import logging

from aiortc import VideoStreamTrack
from aiortc.mediastreams import MediaStreamError, MediaStreamTrack
from av import VideoFrame

from xaas_browser.remote.video_track import CDPVideoStreamTrack, jpeg_to_video_frame

logger = logging.getLogger(__name__)

_SUBSCRIBER_QUEUE_SIZE = 2


class _RelaySubscriberTrack(VideoStreamTrack):
    """One consumer of a shared CDP screencast feed."""

    kind = "video"

    def __init__(self, relay: StreamTrackRelay) -> None:
        super().__init__()
        self._relay = relay
        self._queue: asyncio.Queue[VideoFrame | None] = asyncio.Queue(
            maxsize=_SUBSCRIBER_QUEUE_SIZE
        )
        self._primed_jpeg: bytes | None = None

    def prime_with_jpeg(self, jpeg_bytes: bytes) -> None:
        self._primed_jpeg = jpeg_bytes

    async def recv(self) -> VideoFrame:
        if self.readyState != "live":
            raise MediaStreamError

        self._relay._register_subscriber(self)

        if self._primed_jpeg is not None:
            jpeg_bytes = self._primed_jpeg
            self._primed_jpeg = None
            frame = jpeg_to_video_frame(jpeg_bytes)
            pts, time_base = await self.next_timestamp()
            frame.pts = pts
            frame.time_base = time_base
            return frame

        frame = await self._queue.get()
        if frame is None:
            self.stop()
            raise MediaStreamError
        return frame

    def stop(self) -> None:
        super().stop()
        if self._relay is not None:
            self._relay._unregister_subscriber(self)
            self._relay = None  # type: ignore[assignment]


class StreamTrackRelay:
    """Fan one CDP screencast track out to multiple WebRTC peers."""

    def __init__(self) -> None:
        self._source: CDPVideoStreamTrack | None = None
        self._subscribers: set[_RelaySubscriberTrack] = set()
        self._reader_task: asyncio.Task[None] | None = None

    @property
    def source(self) -> CDPVideoStreamTrack | None:
        return self._source

    def attach_source(self, track: CDPVideoStreamTrack) -> None:
        if self._source is not None and self._source is not track:
            raise RuntimeError("StreamTrackRelay already has a source track attached")
        self._source = track

    def subscribe(self) -> MediaStreamTrack:
        if self._source is None:
            raise RuntimeError("No source track attached to StreamTrackRelay")

        track = _RelaySubscriberTrack(self)
        last_jpeg = self._source.last_jpeg
        if last_jpeg:
            track.prime_with_jpeg(last_jpeg)
        return track

    def _register_subscriber(self, track: _RelaySubscriberTrack) -> None:
        self._subscribers.add(track)
        if self._reader_task is None and self._source is not None:
            self._reader_task = asyncio.create_task(
                self._read_loop(),
                name="stream-track-relay",
            )

    def _unregister_subscriber(self, track: _RelaySubscriberTrack) -> None:
        self._subscribers.discard(track)
        if not self._subscribers and self._reader_task is not None:
            self._reader_task.cancel()
            self._reader_task = None

    async def _read_loop(self) -> None:
        source = self._source
        if source is None:
            return

        try:
            while self._subscribers:
                try:
                    frame = await source.recv()
                except Exception:
                    logger.debug("Source track ended for StreamTrackRelay", exc_info=True)
                    break

                for subscriber in list(self._subscribers):
                    self._enqueue_frame(subscriber, frame)
        finally:
            for subscriber in list(self._subscribers):
                self._enqueue_frame(subscriber, None)
            self._reader_task = None

    def _enqueue_frame(
        self,
        subscriber: _RelaySubscriberTrack,
        frame: VideoFrame | None,
    ) -> None:
        queue = subscriber._queue
        while queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            queue.put_nowait(frame)
        except asyncio.QueueFull:
            pass
