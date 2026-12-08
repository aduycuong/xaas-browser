"""Screenshots the task asks for: browser-use actions that capture one element or the page and keep it in XAAS.

Only what the agent saves with these actions goes to the workspace's Files (the node's SCREENSHOTS folder); the
screenshots browser-use takes to look at each step stay with the model. The agent gets the actions only when a folder
is chosen. browser-use's own `screenshot` (to a local file) and `save_as_pdf` are left out: their files would stay on
this computer.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

#: JPEG quality of a saved screenshot, and the lower one tried when it is too large for XAAS (4 MB of base64).
QUALITY = 85
FALLBACK_QUALITY = 60
MAX_BASE64 = 4 * 1024 * 1024
#: The tallest capture, in CSS pixels (Chrome's limit is 16 384); a longer element or page is cut there.
MAX_HEIGHT = 12_000
#: browser-use's actions that write files on this computer instead.
LOCAL_FILE_ACTIONS = ["screenshot", "save_as_pdf"]

#: Saves one screenshot in XAAS: `(name, url, text, jpeg base64)` -> its path in Files. Raises with a reason to tell the agent.
SaveFile = Callable[[str, str, str, str], Awaitable[str]]

SYSTEM_NOTE = (
    "Screenshots: save one only when the task asks for it, with save_element_screenshot (one element, such as a post "
    "or an article: give the index of the element that holds all of it) or save_page_screenshot. Give each a short "
    "name that says what it shows. Saved screenshots are kept for the user; the ones you see each step are not."
)

# Runs on the element: scrolls it into view (lazy images load), then its box in page coordinates and its text.
BOX_OF_ELEMENT = """function () {
  this.scrollIntoView({ block: "start" });
  const r = this.getBoundingClientRect();
  const text = (this.innerText || this.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 300);
  return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height, text };
}"""


class SaveElementScreenshot(BaseModel):
    index: int = Field(description="Index of the element to capture: the one that holds all of what the task wants (the whole post or article).")
    name: str = Field(description="Short file name saying what it shows, e.g. 'post-price-update'.")


class SavePageScreenshot(BaseModel):
    name: str = Field(description="Short file name saying what it shows.")
    full_page: bool = Field(default=False, description="True: the whole page, below the fold too. False: what is on screen.")


async def capture(cdp: Any, clip: dict[str, float] | None) -> str:
    """JPEG of the page (`clip`: a region in page coordinates, beyond the viewport too), as base64 under MAX_BASE64."""
    for quality in (QUALITY, FALLBACK_QUALITY):
        params: dict[str, Any] = {"format": "jpeg", "quality": quality, "captureBeyondViewport": clip is not None}
        if clip is not None:
            params["clip"] = {**clip, "scale": 1}
        result = await cdp.cdp_client.send.Page.captureScreenshot(params=params, session_id=cdp.session_id)
        data = result.get("data") if result else None
        if not data:
            raise RuntimeError("The browser returned no image.")
        if len(data) <= MAX_BASE64:
            return data
    raise RuntimeError("The screenshot is too large to keep: capture a smaller element.")


def clip_of(box: dict[str, float]) -> dict[str, float]:
    return {"x": max(0.0, float(box["x"])), "y": max(0.0, float(box["y"])), "width": float(box["width"]), "height": min(float(box["height"]), MAX_HEIGHT)}


async def element_shot(browser_session: Any, index: int) -> tuple[str, str]:
    """(JPEG base64, start of the element's text) of the element with this index on the current page."""
    node = await browser_session.get_element_by_index(index)
    if node is None:
        raise RuntimeError(f"There is no element with index {index} on the page now.")
    page = await browser_session.get_or_create_cdp_session()
    if node.target_id != page.target_id:
        raise RuntimeError("That element is inside a frame of another site: use save_page_screenshot instead.")
    resolved = await page.cdp_client.send.DOM.resolveNode(params={"backendNodeId": node.backend_node_id}, session_id=page.session_id)
    called = await page.cdp_client.send.Runtime.callFunctionOn(
        params={"objectId": resolved["object"]["objectId"], "functionDeclaration": BOX_OF_ELEMENT, "returnByValue": True},
        session_id=page.session_id,
    )
    box = (called.get("result") or {}).get("value") or {}
    if not box or box.get("width", 0) < 1 or box.get("height", 0) < 1:
        raise RuntimeError(f"Element {index} is not visible (it has no size).")
    return await capture(page, clip_of(box)), str(box.get("text") or "")


async def page_shot(browser_session: Any, full_page: bool) -> str:
    page = await browser_session.get_or_create_cdp_session()
    if not full_page:
        return await capture(page, None)
    metrics = await page.cdp_client.send.Page.getLayoutMetrics(session_id=page.session_id)
    size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
    return await capture(page, clip_of({"x": 0, "y": 0, "width": size.get("width", 0), "height": size.get("height", 0)}))


def capture_tools(save_file: SaveFile | None) -> Any:
    """browser-use's tools without the local-file actions, plus the save actions when screenshots are kept (`save_file`)."""
    # Imported here: browser-use loads slowly, and only a task needs it. No `from __future__ import annotations` in this
    # module: browser-use reads the real type of `browser_session` to inject it.
    from browser_use import BrowserSession, Tools
    from browser_use.agent.views import ActionResult

    tools = Tools(exclude_actions=list(LOCAL_FILE_ACTIONS))
    if save_file is None:
        return tools

    async def keep(name: str, url: str, text: str, image: str) -> Any:
        try:
            path = await save_file(name, url, text, image)
        except Exception as error:  # XAAS refused it (no folder, limit): the agent reads why.
            logger.info("Screenshot %r not kept: %s", name, error)
            return ActionResult(error=f"The screenshot was not saved: {error}")
        message = f"Saved screenshot '{name}' as {path}."
        return ActionResult(extracted_content=message, long_term_memory=message)

    @tools.action("Save a screenshot of one element (a post, an article, a table) for the user, even when it is longer than the screen.", param_model=SaveElementScreenshot)
    async def save_element_screenshot(params: SaveElementScreenshot, browser_session: BrowserSession) -> Any:
        try:
            image, text = await element_shot(browser_session, params.index)
        except Exception as error:
            return ActionResult(error=f"No screenshot: {error}")
        return await keep(params.name, await current_url(browser_session), text, image)

    @tools.action("Save a screenshot of the page for the user: what is on screen, or the whole page.", param_model=SavePageScreenshot)
    async def save_page_screenshot(params: SavePageScreenshot, browser_session: BrowserSession) -> Any:
        try:
            image = await page_shot(browser_session, params.full_page)
        except Exception as error:
            return ActionResult(error=f"No screenshot: {error}")
        return await keep(params.name, await current_url(browser_session), "", image)

    return tools


async def current_url(browser_session: Any) -> str:
    try:
        return str(await browser_session.get_current_page_url())
    except Exception:
        return ""
