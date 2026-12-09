"""The remote-control video: frames are not all keyframes, and stay sharp."""

from __future__ import annotations

import io
from fractions import Fraction

import av
from aiortc import rtcrtpsender
from aiortc.codecs.vpx import vp8_depayload
from aiortc.rtcrtpparameters import RTCRtpCodecParameters
from av.video.frame import PictureType

from xaas_browser.remote.cdp import fit_size
from xaas_browser.remote.encoder import ScreenVp8Encoder, use_screen_encoder
from xaas_browser.remote.video_track import jpeg_to_video_frame


def _jpeg(width: int = 640, height: int = 400) -> bytes:
    frame = av.VideoFrame(width, height, "yuv420p")
    for plane in frame.planes:
        plane.update(bytes(range(256)) * (plane.buffer_size // 256) + bytes(plane.buffer_size % 256))
    buffer = io.BytesIO()
    with av.open(buffer, "w", format="mjpeg") as container:
        stream = container.add_stream("mjpeg")
        stream.width, stream.height, stream.pix_fmt = width, height, "yuvj420p"
        for packet in stream.encode(frame.reformat(format="yuvj420p")):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return buffer.getvalue()


def test_a_decoded_jpeg_is_not_marked_as_a_keyframe() -> None:
    frame = jpeg_to_video_frame(_jpeg())
    assert frame.pict_type == PictureType.NONE
    assert frame.format.name == "yuv420p"


def test_frames_keep_one_size_within_the_box() -> None:
    assert fit_size(1920, 1080) == (1920, 1080)
    assert fit_size(3840, 2160) == (1920, 1080)
    assert fit_size(1281, 721) == (1280, 720)
    assert fit_size(1080, 1920) == (1080, 1920)  # a portrait page is not shrunk to a landscape box
    width, height = fit_size(2560, 2160)
    assert width * height <= 1920 * 1200 and abs(width / height - 2560 / 2160) < 0.01


def test_only_the_first_frame_is_a_keyframe() -> None:
    encoder = ScreenVp8Encoder()
    sizes = []
    for index in range(5):
        frame = jpeg_to_video_frame(_jpeg())
        frame.pts, frame.time_base = index * 3000, Fraction(1, 90000)
        payloads, _ = encoder.encode(frame)
        sizes.append(sum(len(payload) for payload in payloads))
    assert all(size * 10 < sizes[0] for size in sizes[1:])


def test_a_requested_keyframe_is_a_keyframe() -> None:
    encoder = ScreenVp8Encoder()
    decoder = av.CodecContext.create("libvpx", "r")
    for index, force in enumerate((False, False, True)):
        frame = jpeg_to_video_frame(_jpeg())
        frame.pts, frame.time_base = index * 3000, Fraction(1, 90000)
        payloads, _ = encoder.encode(frame, force_keyframe=force)
        data = b"".join(vp8_depayload(payload) for payload in payloads)
        decoder.decode(av.Packet(data))
        is_keyframe = data[0] & 1 == 0  # VP8 frame tag: bit 0 clear on a keyframe
        assert is_keyframe == (index == 0 or force)


def test_the_sender_uses_the_screen_encoder_for_vp8() -> None:
    use_screen_encoder()
    vp8 = RTCRtpCodecParameters(mimeType="video/VP8", clockRate=90000)
    assert isinstance(rtcrtpsender.get_encoder(vp8), ScreenVp8Encoder)
