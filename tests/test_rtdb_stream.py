import pytest

from xaas_browser.rtdb_stream import ChildTracker, RtdbEvent, StreamClosed, parse_sse, to_rtdb_event


def test_parses_a_put_message():
    message = parse_sse(["event: put", 'data: {"path":"/","data":{"a":1}}'])
    assert message == ("put", '{"path":"/","data":{"a":1}}')
    assert to_rtdb_event(*message) == RtdbEvent("put", "/", {"a": 1})


def test_keep_alive_is_skipped_and_cancel_raises():
    assert to_rtdb_event("keep-alive", "null") is None
    with pytest.raises(StreamClosed):
        to_rtdb_event("cancel", "Permission denied")


def test_tracker_reports_new_commands_once_present():
    tracker = ChildTracker()
    assert tracker.apply(RtdbEvent("put", "/", None)) == []
    first = tracker.apply(RtdbEvent("put", "/", {"-b": {"command": 2}, "-a": {"command": 1}}))
    assert [key for key, _ in first] == ["-a", "-b"]
    added = tracker.apply(RtdbEvent("put", "/-c", {"command": 3}))
    assert added == [("-c", {"command": 3})]
    assert tracker.apply(RtdbEvent("put", "/-a", None)) == []
    assert set(tracker.children) == {"-b", "-c"}


def test_tracker_merges_patches_and_deep_puts():
    tracker = ChildTracker()
    tracker.apply(RtdbEvent("put", "/", {"-a": {"command": {"type": "x"}}}))
    tracker.apply(RtdbEvent("patch", "/-a", {"createdAt": 5}))
    assert tracker.children["-a"] == {"command": {"type": "x"}, "createdAt": 5}
    tracker.apply(RtdbEvent("put", "/-a/command/type", "y"))
    assert tracker.children["-a"]["command"]["type"] == "y"
    tracker.apply(RtdbEvent("patch", "/", {"-b": {"command": 1}, "-a": None}))
    assert set(tracker.children) == {"-b"}


async def test_stream_times_out_when_silent():
    # A half-open connection (after a sleep or a network change) sends nothing and raises nothing: only a read
    # timeout ends it, so the command channel reconnects instead of waiting forever.
    import httpx

    from xaas_browser.rtdb_stream import STREAM_READ_TIMEOUT_S, stream_path

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.extensions["timeout"])
        return httpx.Response(200, text="event: keep-alive\ndata: null\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert [event async for event in stream_path(client, "https://db.example", "a/b")] == []
    assert seen["read"] == STREAM_READ_TIMEOUT_S and STREAM_READ_TIMEOUT_S > 30
