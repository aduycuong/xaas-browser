import asyncio
from types import SimpleNamespace

from xaas_browser.tasks import captures
from xaas_browser.tasks.captures import capture_tools, element_shot, page_shot


def action_names(tools):
    return set(tools.registry.registry.actions)


def test_save_actions_only_with_a_folder_and_never_the_local_file_ones():
    without = action_names(capture_tools(None))
    assert "save_element_screenshot" not in without and "screenshot" not in without and "save_as_pdf" not in without

    async def save(name, url, text, image):
        return "shots/x.jpg"

    with_folder = action_names(capture_tools(save))
    assert {"save_element_screenshot", "save_page_screenshot"} <= with_folder
    assert "screenshot" not in with_folder and "save_as_pdf" not in with_folder


class FakeSend:
    def __init__(self, box, data="QUJD"):
        self.box, self.data, self.shots = box, data, []
        self.DOM = SimpleNamespace(resolveNode=self.resolve)
        self.Runtime = SimpleNamespace(callFunctionOn=self.call)
        self.Page = SimpleNamespace(captureScreenshot=self.shot, getLayoutMetrics=self.metrics)

    async def resolve(self, params, session_id):
        assert params == {"backendNodeId": 42}
        return {"object": {"objectId": "obj-1"}}

    async def call(self, params, session_id):
        assert params["objectId"] == "obj-1" and params["returnByValue"] is True
        return {"result": {"value": self.box}}

    async def shot(self, params, session_id):
        self.shots.append(params)
        return {"data": self.data}

    async def metrics(self, session_id):
        return {"cssContentSize": {"width": 1200, "height": 30_000}}


def fake_session(send, node_target="page-1"):
    page = SimpleNamespace(target_id="page-1", session_id="s-1", cdp_client=SimpleNamespace(send=send))

    async def get_element_by_index(index):
        return SimpleNamespace(target_id=node_target, backend_node_id=42) if index == 7 else None

    async def get_or_create_cdp_session():
        return page

    return SimpleNamespace(get_element_by_index=get_element_by_index, get_or_create_cdp_session=get_or_create_cdp_session)


def test_an_element_is_captured_in_page_coordinates_beyond_the_screen():
    send = FakeSend({"x": 10, "y": 2_000, "width": 600, "height": 3_000, "text": "Giá vàng hôm nay tăng"})
    image, text = asyncio.run(element_shot(fake_session(send), 7))
    assert image == "QUJD" and text == "Giá vàng hôm nay tăng"
    [params] = send.shots
    assert params["captureBeyondViewport"] is True and params["format"] == "jpeg"
    assert params["clip"] == {"x": 10.0, "y": 2_000.0, "width": 600.0, "height": 3_000.0, "scale": 1}


def test_a_missing_hidden_or_framed_element_is_refused_with_a_reason():
    for session, index, reason in [
        (fake_session(FakeSend({"x": 0, "y": 0, "width": 10, "height": 10})), 3, "no element with index 3"),
        (fake_session(FakeSend({"x": 0, "y": 0, "width": 0, "height": 0})), 7, "not visible"),
        (fake_session(FakeSend({"x": 0, "y": 0, "width": 10, "height": 10}), node_target="frame-9"), 7, "frame"),
    ]:
        try:
            asyncio.run(element_shot(session, index))
        except RuntimeError as error:
            assert reason in str(error)
        else:
            raise AssertionError(reason)


def test_a_full_page_is_cut_at_the_tallest_capture_and_a_large_image_retried_lower():
    send = FakeSend(None)
    asyncio.run(page_shot(fake_session(send), True))
    assert send.shots[0]["clip"]["height"] == captures.MAX_HEIGHT

    big = FakeSend(None, data="A" * (captures.MAX_BASE64 + 1))
    try:
        asyncio.run(page_shot(fake_session(big), False))
    except RuntimeError as error:
        assert "too large" in str(error)
    assert [shot["quality"] for shot in big.shots] == [captures.QUALITY, captures.FALLBACK_QUALITY]
    assert "clip" not in big.shots[0]
