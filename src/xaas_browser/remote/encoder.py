"""A VP8 encoder tuned for a browser screen (text and flat areas), in place of aiortc's, which is tuned for a camera.

aiortc's VP8: 0.5 Mbps to start and 1.5 Mbps at most, quantizer up to 56, noise reduction on (it smears text), and a
new encoder (a full keyframe) each time the viewer's bandwidth estimate moves by 10%. A page of text came out blurred,
and sharp again only for a moment after each new keyframe. This one starts higher, may go much higher, keeps text
sharp, and is rebuilt for a bitrate change only when the change is large and not more often than every few seconds.
Private part of aiortc (its sender's `get_encoder`), pinned < 2.0.
"""

from __future__ import annotations

import multiprocessing
import time

import av
from aiortc import rtcrtpsender
from aiortc.codecs import get_encoder as aiortc_get_encoder
from aiortc.codecs.vpx import Vp8Encoder, number_of_threads
from aiortc.mediastreams import VIDEO_TIME_BASE, convert_timebase
from aiortc.rtcrtpparameters import RTCRtpCodecParameters
from av import VideoFrame
from av.frame import Frame

#: Bits per second: where it starts, and the range the viewer's bandwidth estimate may move it in.
START_BITRATE = 3_000_000
MIN_BITRATE = 800_000
MAX_BITRATE = 10_000_000
#: A new bitrate rebuilds the encoder (a keyframe) only when it moved this much, at most this often.
REBUILD_CHANGE = 0.3
REBUILD_EVERY_S = 4.0


class ScreenVp8Encoder(Vp8Encoder):
    def __init__(self) -> None:
        super().__init__()
        self._bitrate = START_BITRATE
        self._built_at = 0.0

    @property
    def target_bitrate(self) -> int:
        return self._bitrate

    @target_bitrate.setter
    def target_bitrate(self, bitrate: int) -> None:
        self._bitrate = max(MIN_BITRATE, min(int(bitrate), MAX_BITRATE))

    def _needs_rebuild(self, frame: VideoFrame) -> bool:
        if self.codec is None:
            return True
        if (frame.width, frame.height) != (self.codec.width, self.codec.height):
            return True
        change = abs(self._bitrate - self.codec.bit_rate) / self.codec.bit_rate
        return change > REBUILD_CHANGE and time.monotonic() - self._built_at >= REBUILD_EVERY_S

    def _build(self, frame: VideoFrame) -> None:
        codec = av.CodecContext.create("libvpx", "w")
        codec.width = frame.width
        codec.height = frame.height
        codec.bit_rate = self._bitrate
        codec.pix_fmt = "yuv420p"
        codec.gop_size = 3000  # keyframes only when the viewer asks (lost packets) or the encoder is rebuilt
        codec.qmin = 4
        codec.qmax = 40  # text stays readable; the bitrate may overshoot a little instead
        codec.options = {
            "bufsize": str(self._bitrate),
            "maxrate": str(self._bitrate),
            "cpu-used": "-6",
            "deadline": "realtime",
            "lag-in-frames": "0",
            "noise-sensitivity": "0",
            "static-thresh": "0",
            "overshoot-pct": "50",
            "undershoot-pct": "50",
            "partitions": "0",
            "screen-content-mode": "1",
        }
        codec.thread_count = number_of_threads(frame.width * frame.height, multiprocessing.cpu_count())
        self.codec = codec
        self._built_at = time.monotonic()

    def encode(self, frame: Frame, force_keyframe: bool = False) -> tuple[list[bytes], int]:
        assert isinstance(frame, VideoFrame)
        if frame.format.name != "yuv420p":
            frame = frame.reformat(format="yuv420p")
        if self._needs_rebuild(frame):
            self._build(frame)
        # Only when asked (the viewer lost packets): a frame marked as a keyframe by whoever made it is not one.
        frame.pict_type = av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
        assert self.codec is not None
        data = b"".join(bytes(packet) for packet in self.codec.encode(frame))
        payloads = self._packetize(data, self.picture_id)
        timestamp = convert_timebase(frame.pts, frame.time_base, VIDEO_TIME_BASE)
        self.picture_id = (self.picture_id + 1) % (1 << 15)
        return payloads, timestamp


def _get_encoder(codec: RTCRtpCodecParameters):  # type: ignore[no-untyped-def]
    if codec.mimeType.lower() == "video/vp8":
        return ScreenVp8Encoder()
    return aiortc_get_encoder(codec)


def use_screen_encoder() -> None:
    """Every VP8 video aiortc sends from now on uses `ScreenVp8Encoder`."""
    rtcrtpsender.get_encoder = _get_encoder  # type: ignore[assignment]
