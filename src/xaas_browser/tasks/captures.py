"""Screenshots the task asks for: browser-use actions that capture one element or the page and keep it in XAAS.

Only what the agent saves with these actions goes to the workspace's Files (the node's SCREENSHOTS folder); the
screenshots browser-use takes to look at each step stay with the model. The agent gets the actions only when a folder
is chosen. browser-use's own `screenshot` (to a local file) and `save_as_pdf` are left out: their files would stay on
this computer.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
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
    "Screenshots: save one only when the task asks for it. For a part of the page (a post, an article, a table, an "
    "infobox), use save_element_screenshot with a CSS selector of the element that holds ALL of it (such as "
    "'article', 'table.infobox', 'main .post'): containers have no index, and an index is a link, a button or a field, "
    "not the whole part. Use save_page_screenshot only when the task wants the page or the screen. Give each a "
    "short name that says what it shows. The result tells the size and the start of the text captured: when it is not "
    "all of what the task wants, save again with the same name to replace it. Saved screenshots are kept for the user; "
    "the ones you see each step are not."
)

# Runs on the element: grows a piece to what holds it (a cell or the caption -> its table; a heading -> the article or
# figure around it), scrolls that into view (lazy images load), then its box in page coordinates, its text and what
# it grew to ("" when the element itself).
BOX_OF_ELEMENT = """function () {
  let el = this.nodeType === 1 ? this : this.parentElement;
  let grown = "";
  const table = el.closest("td, th, tr, thead, tbody, tfoot, caption") ? el.closest("table") : null;
  const heading = el.closest("h1, h2, h3, h4, h5, h6");
  const holder = table || (heading && heading.closest("article, [role=article], figure"));
  if (holder) { el = holder; grown = holder.tagName.toLowerCase(); }
  el.scrollIntoView({ block: "start" });
  const r = el.getBoundingClientRect();
  const text = (el.innerText || el.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 300);
  return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height, text, grown };
}"""


class SaveElementScreenshot(BaseModel):
    selector: str | None = Field(default=None, description="CSS selector of the element that holds all of what the task wants (the whole post, article or table), e.g. 'article' or 'table.infobox'. The first match is captured.")
    index: int | None = Field(default=None, description="Or the index of an element shown on the page (a cell or a heading grows to its table or article).")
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


@dataclass
class Shot:
    """A capture: JPEG base64, its size in CSS pixels, the start of its text, and what it shows when not just the
    element asked for ("table": the table around a cell)."""

    image: str
    width: int
    height: int
    text: str = ""
    grown: str = ""

    def summary(self) -> str:
        what = f", the whole <{self.grown}> around the element given" if self.grown else ""
        text = f", text: '{self.text[:150]}'" if self.text else ""
        return f"{self.width}x{self.height} px{what}{text}"


async def element_shot(browser_session: Any, index: int | None = None, selector: str | None = None) -> Shot:
    """The first element matching the CSS selector, or the element with this index (or the table, article or figure it
    is a piece of), on the current page."""
    page = await browser_session.get_or_create_cdp_session()
    send = page.cdp_client.send
    if selector:
        found = await send.Runtime.evaluate(params={"expression": f"document.querySelector({json.dumps(selector)})"}, session_id=page.session_id)
        if found.get("exceptionDetails"):
            raise RuntimeError(f"'{selector}' is not a valid CSS selector.")
        object_id = (found.get("result") or {}).get("objectId")
        if not object_id:
            raise RuntimeError(f"No element matches '{selector}' on the page now.")
        what = f"'{selector}'"
    elif index is not None:
        node = await browser_session.get_element_by_index(index)
        if node is None:
            raise RuntimeError(f"There is no element with index {index} on the page now.")
        if node.target_id != page.target_id:
            raise RuntimeError("That element is inside a frame of another site: use save_page_screenshot instead.")
        resolved = await send.DOM.resolveNode(params={"backendNodeId": node.backend_node_id}, session_id=page.session_id)
        object_id = resolved["object"]["objectId"]
        what = f"Element {index}"
    else:
        raise RuntimeError("Give the selector (or the index) of the element to capture.")
    called = await send.Runtime.callFunctionOn(params={"objectId": object_id, "functionDeclaration": BOX_OF_ELEMENT, "returnByValue": True}, session_id=page.session_id)
    box = (called.get("result") or {}).get("value") or {}
    if not box or box.get("width", 0) < 1 or box.get("height", 0) < 1:
        raise RuntimeError(f"{what} is not visible (it has no size).")
    clip = clip_of(box)
    image = await capture(page, clip)
    return Shot(image, round(clip["width"]), round(clip["height"]), str(box.get("text") or ""), str(box.get("grown") or ""))


async def page_shot(browser_session: Any, full_page: bool) -> Shot:
    page = await browser_session.get_or_create_cdp_session()
    metrics = await page.cdp_client.send.Page.getLayoutMetrics(session_id=page.session_id)
    if not full_page:
        view = metrics.get("cssVisualViewport") or metrics.get("visualViewport") or {}
        image = await capture(page, None)
        return Shot(image, round(view.get("clientWidth", 0)), round(view.get("clientHeight", 0)))
    size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
    clip = clip_of({"x": 0, "y": 0, "width": size.get("width", 0), "height": size.get("height", 0)})
    return Shot(await capture(page, clip), round(clip["width"]), round(clip["height"]))


def capture_tools(save_file: SaveFile | None) -> Any:
    """browser-use's tools without the local-file actions, plus the save actions when screenshots are kept (`save_file`)."""
    # Imported here: browser-use loads slowly, and only a task needs it. No `from __future__ import annotations` in this
    # module: browser-use reads the real type of `browser_session` to inject it.
    from browser_use import BrowserSession, Tools
    from browser_use.agent.views import ActionResult

    tools = Tools(exclude_actions=list(LOCAL_FILE_ACTIONS))
    if save_file is None:
        return tools

    async def keep(name: str, url: str, shot: Shot) -> Any:
        try:
            path = await save_file(name, url, shot.text, shot.image)
        except Exception as error:  # XAAS refused it (no folder, limit): the agent reads why.
            logger.info("Screenshot %r not kept: %s", name, error)
            return ActionResult(error=f"The screenshot was not saved: {error}")
        # The size and text let the agent see a capture that misses what the task wants, and save it again.
        message = f"Saved screenshot '{name}' as {path}: {shot.summary()}. If it is not all of what the task wants, save again with the name '{name}' to replace it."
        return ActionResult(extracted_content=message, long_term_memory=f"Saved screenshot '{name}' as {path}.")

    @tools.action("Save a screenshot of one element (a post, an article, a table) for the user, by CSS selector or index, even when it is longer than the screen.", param_model=SaveElementScreenshot)
    async def save_element_screenshot(params: SaveElementScreenshot, browser_session: BrowserSession) -> Any:
        try:
            shot = await element_shot(browser_session, params.index, params.selector)
        except Exception as error:
            return ActionResult(error=f"No screenshot: {error}")
        return await keep(params.name, await current_url(browser_session), shot)

    @tools.action("Save a screenshot of the page for the user: what is on screen, or the whole page.", param_model=SavePageScreenshot)
    async def save_page_screenshot(params: SavePageScreenshot, browser_session: BrowserSession) -> Any:
        try:
            shot = await page_shot(browser_session, params.full_page)
        except Exception as error:
            return ActionResult(error=f"No screenshot: {error}")
        return await keep(params.name, await current_url(browser_session), shot)

    return tools


async def current_url(browser_session: Any) -> str:
    try:
        return str(await browser_session.get_current_page_url())
    except Exception:
        return ""
