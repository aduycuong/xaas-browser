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
        self.Runtime = SimpleNamespace(callFunctionOn=self.call, evaluate=self.evaluate)
        self.Page = SimpleNamespace(captureScreenshot=self.shot, getLayoutMetrics=self.metrics)

    async def resolve(self, params, session_id):
        assert params == {"backendNodeId": 42}
        return {"object": {"objectId": "obj-1"}}

    async def evaluate(self, params, session_id):
        expression = params["expression"]
        if "[[" in expression:
            return {"exceptionDetails": {"text": "SyntaxError"}}
        if 'querySelector("table.infobox")' in expression:
            return {"result": {"type": "object", "objectId": "obj-1"}}
        return {"result": {"type": "object", "subtype": "null"}}

    async def call(self, params, session_id):
        assert params["objectId"] == "obj-1" and params["returnByValue"] is True
        return {"result": {"value": self.box}}

    async def shot(self, params, session_id):
        self.shots.append(params)
        return {"data": self.data}

    async def metrics(self, session_id):
        return {"cssContentSize": {"width": 1200, "height": 30_000}, "cssVisualViewport": {"clientWidth": 1280, "clientHeight": 720}}


def fake_session(send, node_target="page-1"):
    page = SimpleNamespace(target_id="page-1", session_id="s-1", cdp_client=SimpleNamespace(send=send))

    async def get_element_by_index(index):
        return SimpleNamespace(target_id=node_target, backend_node_id=42) if index == 7 else None

    async def get_or_create_cdp_session():
        return page

    return SimpleNamespace(get_element_by_index=get_element_by_index, get_or_create_cdp_session=get_or_create_cdp_session)


def test_an_element_is_captured_in_page_coordinates_beyond_the_screen():
    send = FakeSend({"x": 10, "y": 2_000, "width": 600, "height": 3_000, "text": "Giá vàng hôm nay tăng"})
    shot = asyncio.run(element_shot(fake_session(send), 7))
    assert (shot.image, shot.text, shot.width, shot.height, shot.grown) == ("QUJD", "Giá vàng hôm nay tăng", 600, 3_000, "")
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
    shot = asyncio.run(page_shot(fake_session(send), True))
    assert send.shots[0]["clip"]["height"] == captures.MAX_HEIGHT and (shot.width, shot.height) == (1200, captures.MAX_HEIGHT)

    big = FakeSend(None, data="A" * (captures.MAX_BASE64 + 1))
    try:
        asyncio.run(page_shot(fake_session(big), False))
    except RuntimeError as error:
        assert "too large" in str(error)
    assert [shot["quality"] for shot in big.shots] == [captures.QUALITY, captures.FALLBACK_QUALITY]
    assert "clip" not in big.shots[0]


def test_the_agent_reads_the_size_text_and_what_grew_so_it_can_save_again():
    shot = captures.Shot("QUJD", 300, 640, "Guido van Rossum Born 31 January 1956", "table")
    assert shot.summary() == "300x640 px, the whole <table> around the element given, text: 'Guido van Rossum Born 31 January 1956'"
    assert captures.Shot("QUJD", 1280, 720).summary() == "1280x720 px"


def test_a_saved_element_tells_the_agent_what_was_kept():
    saved = []

    async def save(name, url, text, image):
        saved.append((name, text, image))
        return "shots/guido-infobox-run-1.jpg"

    tools = capture_tools(save)
    action = tools.registry.registry.actions["save_element_screenshot"]
    send = FakeSend({"x": 0, "y": 100, "width": 300, "height": 640, "text": "Guido van Rossum Born 1956", "grown": "table"})
    session = fake_session(send)

    async def url():
        return "https://en.wikipedia.org/wiki/Guido_van_Rossum"

    session.get_current_page_url = url
    result = asyncio.run(action.function(params=action.param_model(index=7, name="guido-infobox"), browser_session=session))
    assert saved == [("guido-infobox", "Guido van Rossum Born 1956", "QUJD")]
    assert "300x640 px, the whole <table>" in result.extracted_content and "save again with the name 'guido-infobox'" in result.extracted_content


def test_a_container_is_captured_by_css_selector_since_it_has_no_index():
    send = FakeSend({"x": 900, "y": 230, "width": 260, "height": 560, "text": "Guido van Rossum Born 31 January 1956"})
    shot = asyncio.run(element_shot(fake_session(send), selector="table.infobox"))
    assert (shot.width, shot.height, shot.text) == (260, 560, "Guido van Rossum Born 31 January 1956")
    assert send.shots[0]["clip"] == {"x": 900.0, "y": 230.0, "width": 260.0, "height": 560.0, "scale": 1}

    for selector, reason in [("article.post", "No element matches 'article.post'"), ("a[[b", "not a valid CSS selector")]:
        try:
            asyncio.run(element_shot(fake_session(FakeSend({"x": 0, "y": 0, "width": 10, "height": 10})), selector=selector))
        except RuntimeError as error:
            assert reason in str(error)
        else:
            raise AssertionError(reason)
    try:
        asyncio.run(element_shot(fake_session(FakeSend(None))))
    except RuntimeError as error:
        assert "Give the selector" in str(error)
