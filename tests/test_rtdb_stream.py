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
