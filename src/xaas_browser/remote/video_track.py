"""CDP screencast JPEG frames as an aiortc video track (ported from boxx-browser-use)."""

from __future__ import annotations

import asyncio
import fractions
import time

import av
from aiortc import VideoStreamTrack
from aiortc.mediastreams import VIDEO_CLOCK_RATE, VIDEO_TIME_BASE, MediaStreamError
from av import Packet, VideoFrame
from av.video.frame import PictureType

from xaas_browser.remote.cdp import fit_size

_MJPEG_DECODER = av.CodecContext.create("mjpeg", "r")


def jpeg_to_video_frame(jpeg_bytes: bytes) -> VideoFrame:
    for frame in _MJPEG_DECODER.decode(Packet(jpeg_bytes)):
        width, height = fit_size(frame.width, frame.height)
        if frame.format.name != "yuv420p" or (frame.width, frame.height) != (width, height):
            frame = frame.reformat(width=width, height=height, format="yuv420p")
        # A decoded JPEG is marked as a keyframe, and the video encoder obeys the mark: every frame was sent whole,
        # and the bandwidth (a full picture each time) blurred the picture. The encoder decides on keyframes.
        frame.pict_type = PictureType.NONE
        return frame
    raise RuntimeError("Failed to decode a screencast frame")


class CDPVideoStreamTrack(VideoStreamTrack):
    """Keeps only the newest frame: a slow network drops frames instead of falling behind."""

    kind = "video"

    def __init__(self) -> None:
        super().__init__()
        self._queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1)
        self._closed = False
        self._last_jpeg: bytes | None = None
        self._last_push_at: float | None = None

    @property
    def last_jpeg(self) -> bytes | None:
        return self._last_jpeg

    def push_frame(self, jpeg_bytes: bytes) -> None:
        if self._closed or not jpeg_bytes:
            return
        self._last_jpeg = jpeg_bytes
        self._last_push_at = time.monotonic()
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            self._queue.put_nowait(jpeg_bytes)
        except asyncio.QueueFull:
            pass

    def stale_for_ms(self, threshold_ms: int) -> bool:
        return self._last_push_at is not None and (time.monotonic() - self._last_push_at) * 1000 >= threshold_ms

    async def next_timestamp(self) -> tuple[int, fractions.Fraction]:
        if self.readyState != "live":
            raise MediaStreamError
        if not hasattr(self, "_timestamp"):
            self._start = time.time()
            self._timestamp = 0
        else:
            self._timestamp = int((time.time() - self._start) * VIDEO_CLOCK_RATE)
        return self._timestamp, VIDEO_TIME_BASE

    async def recv(self) -> VideoFrame:
        if self._closed:
            raise MediaStreamError
        jpeg_bytes = await self._queue.get()
        frame = jpeg_to_video_frame(jpeg_bytes)
        frame.pts, frame.time_base = await self.next_timestamp()
        return frame

    def stop(self) -> None:
        self._closed = True
        super().stop()
