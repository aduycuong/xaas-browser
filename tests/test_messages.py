from xaas_browser.remote.cdp import windows_virtual_key_code
from xaas_browser.remote.messages import HistoryControlEvent, MouseControlEvent, NavigateControlEvent, parse_control_event


def test_parses_events_of_the_viewer():
    assert isinstance(parse_control_event('{"type":"mouse","event":"mousePressed","x":0.5,"y":0.2,"button":"left","clickCount":1}'), MouseControlEvent)
    assert isinstance(parse_control_event('{"type":"navigate","url":"https://example.com"}'), NavigateControlEvent)
    assert isinstance(parse_control_event('{"type":"history","action":"back"}'), HistoryControlEvent)


def test_rejects_what_is_not_an_event():
    assert parse_control_event("not json") is None
    assert parse_control_event('{"type":"mouse","event":"mouseMoved","x":2,"y":0}') is None
    assert parse_control_event('{"type":"navigate","url":"file:///etc/passwd"}') is None


def test_virtual_key_codes():
    assert windows_virtual_key_code("Enter", "Enter") == 13
    assert windows_virtual_key_code("KeyA", "a") == 65
    assert windows_virtual_key_code("Digit5", "%") == ord("%".upper())
