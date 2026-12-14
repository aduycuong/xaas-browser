"""
Runs browser tasks (command `browser.task`), one at a time, on the agent's Chrome. The model is called through XAAS
(the task's proxy URL and token): this app holds no API key. Each step is reported for the live view in Run detail;
`browser.task.stop` (Stop, expiry, spent budget) ends the task at the next step.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from xaas_browser.api_client import AgentApi, ApiError, Unpaired
from xaas_browser.tasks.captures import SYSTEM_NOTE, SaveFile, capture_tools
from xaas_browser.tasks.downloads import DownloadWatch, UploadFile, ensure_download_listeners, keep_downloads
from xaas_browser.tasks.schema_model import OutputModel, output_model, read_answer

logger = logging.getLogger(__name__)

#: How long a step report may take before it is dropped (the task does not wait on the live view).
STEP_REPORT_TIMEOUT = 5.0


@dataclass
class TaskState:
    key: str
    task: str = ""
    stop_requested: bool = False
    steps: int = 0


@dataclass
class TaskRunner:
    """The queue of tasks of one paired session. `run` works through it until cancelled."""

    api: AgentApi
    #: The Chrome to run on (started if needed): `ChromeController.ensure_started` with the agent's headless setting.
    browser: Callable[[], Awaitable[Any]]
    #: Called with the running task (or None) whenever it changes, for the tray.
    on_change: Callable[[TaskState | None], None] = lambda _state: None
    #: Builds and runs the browser-use agent; replaced in tests.
    run_agent: Callable[..., Awaitable[Any]] | None = None
    current: TaskState | None = None
    _queue: asyncio.Queue[str] = field(default_factory=asyncio.Queue)
    _known: set[str] = field(default_factory=set)
    _cancelled: set[str] = field(default_factory=set)

    def submit(self, task_key: str) -> None:
        """Queues a task; one already queued or running is not queued twice."""
        if task_key in self._known:
            return
        self._known.add(task_key)
        self._queue.put_nowait(task_key)

    def stop(self, task_key: str) -> None:
        """Ends the running task at its next step, or drops a queued one before it starts."""
        if self.current and self.current.key == task_key:
            self.current.stop_requested = True
        else:
            self._cancelled.add(task_key)

    async def run(self) -> None:
        while True:
            task_key = await self._queue.get()
            try:
                if task_key in self._cancelled:
                    continue
                await self.run_one(task_key)
            except Unpaired:
                raise
            except Exception:
                logger.exception("Task %s failed unexpectedly", task_key[:8])
            finally:
                self._cancelled.discard(task_key)
                self._set_current(None)

    def _set_current(self, state: TaskState | None) -> None:
        self.current = state
        with contextlib.suppress(Exception):
            self.on_change(state)

    async def run_one(self, task_key: str) -> None:
        try:
            view = await self.api.get_task(task_key)
        except ApiError as error:
            logger.info("Task %s is not to run (%s)", task_key[:8], error)
            return
        state = TaskState(key=task_key, task=view.get("task", ""))
        self._set_current(state)
        logger.info("Running task %s (%s, up to %s steps)", task_key[:8], view["llm"]["model"], view["maxSteps"])

        output: OutputModel | None = None
        try:
            output = output_model(view.get("outputSchema"))
        except ValueError as error:
            await self._report(task_key, {"success": False, "steps": 0, "error": {"code": "SCHEMA_UNSUPPORTED", "message": f"output_schema: {error}"}})
            return

        browser = None
        watch: DownloadWatch | None = None
        try:
            browser = await self.browser()
            await ensure_download_listeners(browser)
            # Files downloaded from here on are the task's (kept in DOWNLOADS, or removed from this computer).
            watch = DownloadWatch(browser)
            if view.get("startUrl"):
                await browser.navigate_to(view["startUrl"])
            history = await (self.run_agent or run_browser_use)(
                view=view,
                browser=browser,
                output=output,
                on_step=lambda n, goal, actions, url: self._step(state, n, goal, actions, url),
                should_stop=lambda: state.stop_requested,
                save_file=self._file_saver(task_key) if view.get("screenshots") else None,
                downloads=bool(view.get("downloads")),
            )
        except Unpaired:
            raise
        except Exception as error:
            if watch is not None:
                await self._end_downloads(task_key, watch, keep=False)
            if state.stop_requested:
                return
            logger.exception("Task %s failed", task_key[:8])
            await self._report(task_key, {"success": False, "steps": state.steps, "error": {"code": "AGENT_ERROR", "message": str(error)[:2000] or type(error).__name__}})
            return
        if state.stop_requested:
            # XAAS ended it (Stop, expiry, spent budget) and already told the workflow.
            await self._end_downloads(task_key, watch, keep=False)
            logger.info("Task %s stopped", task_key[:8])
            return
        # Kept before the result: XAAS lists them in the output's `downloads` when the task ends.
        await self._end_downloads(task_key, watch, keep=bool(view.get("downloads")))
        await self._report(task_key, result_of(history, output))

    async def _end_downloads(self, task_key: str, watch: DownloadWatch | None, *, keep: bool) -> None:
        """Waits for the files still downloading (when they are kept), uploads them to DOWNLOADS, and removes the task's
        downloads from this computer."""
        if watch is None:
            return
        try:
            if keep:
                await watch.settle()
            await keep_downloads(watch, self._download_uploader(task_key) if keep else None)
        except Exception:
            logger.exception("Downloads of task %s could not be kept", task_key[:8])
        finally:
            watch.close()

    def _download_uploader(self, task_key: str) -> UploadFile:
        async def upload(path: Any, name: str, mime_type: str) -> dict[str, Any]:
            return await self.api.task_download(task_key, path, name=name, mime_type=mime_type)

        return upload

    def _file_saver(self, task_key: str) -> SaveFile:
        """Keeps a screenshot the agent saved in XAAS; XAAS's refusal goes back to the agent as the reason."""

        async def save(name: str, url: str, text: str, image: str) -> str:
            try:
                return await self.api.task_file(task_key, name=name, url=url, text=text, image=image)
            except ApiError as error:
                raise RuntimeError(str(error)) from error

        return save

    async def _step(self, state: TaskState, n: int, goal: str, actions: list[str], url: str) -> None:
        state.steps = n
        logger.info("Task %s step %d: %s | %s", state.key, n, goal[:200], "; ".join(actions)[:500])
        with contextlib.suppress(httpx.HTTPError, ApiError, TimeoutError):
            await asyncio.wait_for(self.api.task_step(state.key, n=n, goal=goal, actions=actions, url=url), STEP_REPORT_TIMEOUT)

    async def _report(self, task_key: str, result: dict[str, Any]) -> None:
        body = {key: value for key, value in result.items() if value is not None}
        for attempt in range(3):
            try:
                answer = await self.api.task_result(task_key, body)
                logger.info("Task %s reported (%s)", task_key[:8], "ended" if answer.get("ended") else "already ended")
                return
            except ApiError as error:
                if error.status < 500:
                    logger.warning("XAAS refused the result of task %s: %s", task_key[:8], error)
                    return
            except httpx.HTTPError as error:
                logger.info("Reporting task %s failed (%s)", task_key[:8], error)
            await asyncio.sleep(2 * (attempt + 1))


def result_of(history: Any, output: OutputModel | None) -> dict[str, Any]:
    """What XAAS gets from the agent's history: done and successful, the answer, the pages, the steps."""
    final = history.final_result()
    success = bool(history.is_done()) and history.is_successful() is True
    # Steps the model took: browser-use also records the page it opens itself from the task (no model call).
    steps = sum(1 for item in getattr(history, "history", []) if getattr(item, "model_output", None) is not None)
    text = final or ""
    if not history.is_done():
        errors = [error for error in history.errors() if error]
        text = text or (f"The task was not done in {steps} steps." + (f" Last error: {errors[-1][:500]}" if errors else ""))
    urls: list[str] = []
    for url in history.urls():
        if url and url not in urls and url != "about:blank":
            urls.append(url)
    result: dict[str, Any] = {"success": success, "text": text[:100_000], "urls": urls[:200], "steps": steps}
    if output is not None:
        result["json"] = read_answer(output, final)
    return result


def claude_client() -> type:
    """browser-use's ChatAnthropic that falls back to `tool_choice: auto` for a model that refuses a forced tool.

    browser-use forces its answer tool (answers right the first time) unless it knows the model needs `auto`; Sonnet 5.5
    answers 400 to a forced tool and browser-use does not know it. The first such refusal switches this client to `auto`
    (browser-use then also reads an answer given as text) and asks again.
    """
    from browser_use.llm import ChatAnthropic
    from browser_use.llm.exceptions import ModelProviderError

    class FallbackChatAnthropic(ChatAnthropic):
        auto_tool_choice: bool = False

        def _requires_auto_tool_choice(self) -> bool:
            return self.auto_tool_choice or super()._requires_auto_tool_choice()

        async def ainvoke(self, messages: Any, output_format: Any = None, **kwargs: Any) -> Any:
            try:
                return await super().ainvoke(messages, output_format, **kwargs)
            except ModelProviderError as error:
                if output_format is None or self._requires_auto_tool_choice() or "tool_choice" not in str(error.message):
                    raise
                logger.info("%s refuses a forced tool: asking with tool_choice auto", self.model)
                self.auto_tool_choice = True
                return await super().ainvoke(messages, output_format, **kwargs)

    return FallbackChatAnthropic


#: Told to the agent when a DOWNLOADS folder is chosen: a downloaded file is kept for the user by itself.
DOWNLOADS_NOTE = (
    "Downloads: every file Chrome downloads during this task (a Download button or link, a PDF opened in the viewer) is "
    "kept for the user by itself, after the task ends. To get a file the task asks for, click what downloads it once and "
    "check the result says it downloaded; do not open, read or download it again. A PDF that opens in Chrome's viewer "
    "is downloaded already."
)


def make_llm(llm: dict[str, Any]) -> Any:
    """browser-use's client for the task's model, pointed at the XAAS proxy with the task's token as its key."""
    if llm["kind"] == "anthropic":
        return claude_client()(model=llm["model"], api_key=llm["token"], base_url=llm["baseUrl"], max_retries=2, timeout=180.0)
    if llm["kind"] == "browser_use":
        # Browser Use's own models (`bu-*`), on its gateway: OpenAI's Responses API only.
        from .responses_llm import ResponsesChatOpenAI

        return ResponsesChatOpenAI(model=llm["model"], api_key=llm["token"], base_url=llm["baseUrl"], max_retries=2, timeout=180.0, temperature=None, frequency_penalty=None)
    from browser_use.llm import ChatOpenAI

    # GPT-6 models take only their default temperature (400 to browser-use's 0.2) and no frequency_penalty.
    return ChatOpenAI(model=llm["model"], api_key=llm["token"], base_url=llm["baseUrl"], max_retries=2, timeout=180.0, temperature=None, frequency_penalty=None)


def describe_action(action: Any) -> str:
    """`click index=12`: the action's name and arguments, short."""
    with contextlib.suppress(Exception):
        dumped = action.model_dump(exclude_none=True, exclude_unset=True)
        for name, params in dumped.items():
            if isinstance(params, dict):
                args = " ".join(f"{key}={str(value)[:80]}" for key, value in params.items())
                return f"{name} {args}".strip()
            return name
    return type(action).__name__


async def run_browser_use(
    *,
    view: dict[str, Any],
    browser: Any,
    output: OutputModel | None,
    on_step: Callable[[int, str, list[str], str], Awaitable[None]],
    should_stop: Callable[[], bool],
    save_file: SaveFile | None = None,
    downloads: bool = False,
) -> Any:
    """Runs browser-use's agent on the running Chrome and returns its history."""
    from browser_use import Agent

    async def step_callback(state: Any, model_output: Any, n: int) -> None:
        goal = getattr(model_output, "next_goal", None) or ""
        actions = [describe_action(action) for action in (getattr(model_output, "action", None) or [])]
        await on_step(n, goal, actions, getattr(state, "url", "") or "")

    async def stop_callback() -> bool:
        return should_stop()

    agent = Agent(
        task=view["task"],
        llm=make_llm(view["llm"]),
        browser=browser,
        output_model_schema=output.model if output else None,
        register_new_step_callback=step_callback,
        register_should_stop_callback=stop_callback,
        # Screenshots are saved only with the save actions (when a SCREENSHOTS folder is chosen), never to this computer.
        tools=capture_tools(save_file),
        extend_system_message="\n\n".join(note for note in (SYSTEM_NOTE if save_file else "", DOWNLOADS_NOTE if downloads else "") if note) or None,
        # Each extra model call costs the workspace: no judge of the answer.
        use_judge=False,
        # No written-out reasoning in each answer: Claude 5.5 models refuse a request for it (reasoning_extraction),
        # and it costs output tokens. The step's goal still says what the agent is doing.
        use_thinking=False,
        # The app owns the process: Ctrl+C is not the agent's.
        enable_signal_handler=False,
        calculate_cost=False,
        # The start URL is already open; without one, browser-use opens a URL it finds in the task.
        directly_open_url=not view.get("startUrl"),
    )
    return await agent.run(max_steps=int(view["maxSteps"]))
