import asyncio
from types import SimpleNamespace

from xaas_browser.api_client import ApiError
from xaas_browser.tasks import runner as runner_module
from xaas_browser.tasks.runner import TaskRunner, result_of

VIEW = {
    "taskKey": "k" * 24,
    "task": "Open example.com and return the heading",
    "startUrl": "https://example.com",
    "outputSchema": {"type": "object", "properties": {"heading": {"type": "string"}}, "required": ["heading"]},
    "maxSteps": 5,
    "llm": {"kind": "anthropic", "model": "claude-haiku-5-5", "baseUrl": "https://xaas.test/api/browser-agent/llm/k", "token": "xbt_x"},
}


class FakeApi:
    def __init__(self, view=VIEW, task_error=None):
        self.view = view
        self.task_error = task_error
        self.steps = []
        self.results = []

    async def get_task(self, task_key):
        if self.task_error:
            raise self.task_error
        return self.view

    async def task_step(self, task_key, *, n, goal, actions, url):
        self.steps.append((n, goal, actions, url))

    async def task_result(self, task_key, result):
        self.results.append(result)
        return {"ok": True, "ended": True}


class FakeBrowser:
    def __init__(self):
        self.visited = []

    async def navigate_to(self, url):
        self.visited.append(url)


class FakeHistory:
    def __init__(self, *, done=True, success=True, final='{"heading": "Example Domain"}', urls=("about:blank", "https://example.com/", "https://example.com/"), steps=2, errors=()):
        self._done, self._success, self._final, self._urls, self._steps, self._errors = done, success, final, list(urls), steps, list(errors)
        # As browser-use records it: the page it opened itself (no model output), then one item per model step.
        self.history = [SimpleNamespace(model_output=None)] + [SimpleNamespace(model_output=object()) for _ in range(steps)]

    def final_result(self):
        return self._final

    def is_done(self):
        return self._done

    def is_successful(self):
        return self._success if self._done else None

    def number_of_steps(self):
        return self._steps

    def urls(self):
        return self._urls

    def errors(self):
        return self._errors


def make_runner(api, agent):
    browser = FakeBrowser()

    async def get_browser():
        return browser

    return TaskRunner(api, browser=get_browser, run_agent=agent), browser


async def test_a_task_runs_reports_its_steps_and_its_answer():
    api = FakeApi()

    async def agent(*, view, browser, output, on_step, should_stop, save_file=None, **_):
        assert save_file is None
        await on_step(1, "Open the page", ["navigate url=https://example.com"], "https://example.com/")
        return FakeHistory()

    runner, browser = make_runner(api, agent)
    await runner.run_one(VIEW["taskKey"])
    assert browser.visited == ["https://example.com"]
    assert api.steps == [(1, "Open the page", ["navigate url=https://example.com"], "https://example.com/")]
    [result] = api.results
    assert result["success"] is True
    assert result["json"] == {"heading": "Example Domain"}
    assert result["urls"] == ["https://example.com/"]
    assert result["steps"] == 2
    assert "screenshot" not in result


async def test_a_task_not_done_says_why():
    result = result_of(FakeHistory(done=False, final=None, steps=5, errors=(None, "Element not found")), None)
    assert result["success"] is False
    assert "not done in 5 steps" in result["text"]
    assert "Element not found" in result["text"]
    assert "json" not in result


async def test_a_stopped_task_reports_nothing():
    api = FakeApi()
    runner, _ = make_runner(api, None)

    async def agent(*, view, browser, output, on_step, should_stop, save_file=None, **_):
        runner.stop(VIEW["taskKey"])
        assert should_stop() is True
        return FakeHistory(done=False)

    runner.run_agent = agent
    await runner.run_one(VIEW["taskKey"])
    assert api.results == []


async def test_an_agent_error_is_reported_as_the_task_error():
    api = FakeApi()

    async def agent(**_kwargs):
        raise RuntimeError("The model could not be reached.")

    runner, _ = make_runner(api, agent)
    await runner.run_one(VIEW["taskKey"])
    [result] = api.results
    assert result["error"] == {"code": "AGENT_ERROR", "message": "The model could not be reached."}
    assert result["success"] is False


async def test_a_schema_the_agent_cannot_follow_fails_before_running():
    api = FakeApi(view={**VIEW, "outputSchema": {"type": "object", "properties": {"a": {"anyOf": [{"type": "string"}]}}}})
    ran = []

    async def agent(**_kwargs):
        ran.append(True)

    runner, _ = make_runner(api, agent)
    await runner.run_one(VIEW["taskKey"])
    assert ran == []
    assert api.results[0]["error"]["code"] == "SCHEMA_UNSUPPORTED"


async def test_an_ended_task_is_not_run():
    api = FakeApi(task_error=ApiError(410, "This task ended."))
    ran = []

    async def agent(**_kwargs):
        ran.append(True)

    runner, _ = make_runner(api, agent)
    await runner.run_one(VIEW["taskKey"])
    assert ran == [] and api.results == []


async def test_tasks_run_one_at_a_time_and_a_queued_one_can_be_dropped():
    api = FakeApi()
    started = []
    release = asyncio.Event()

    async def agent(*, view, **_kwargs):
        started.append(view["taskKey"])
        await release.wait()
        return FakeHistory()

    runner, _ = make_runner(api, agent)
    worker = asyncio.create_task(runner.run())
    runner.submit("first")
    runner.submit("first")
    runner.submit("second")
    runner.submit("third")
    await asyncio.sleep(0.05)
    assert len(started) == 1 and runner.current is not None and runner.current.key == "first"
    runner.stop("second")
    release.set()
    await asyncio.sleep(0.05)
    assert len(started) == 2
    assert [result["success"] for result in api.results] == [True, True]
    worker.cancel()


def test_actions_are_described_short():
    from pydantic import BaseModel

    class Click(BaseModel):
        index: int

    class Action(BaseModel):
        click: Click | None = None

    assert runner_module.describe_action(Action(click=Click(index=12))) == "click index=12"


def test_claude_client_falls_back_to_auto_tool_choice(monkeypatch):
    # Sonnet 5.5 answers 400 to a forced tool_choice: the client asks again with `auto` and stays on it.
    from browser_use.llm import ChatAnthropic
    from browser_use.llm.exceptions import ModelProviderError

    calls = []

    async def fake_ainvoke(self, messages, output_format=None, **kwargs):
        calls.append(self._requires_auto_tool_choice())
        if not self._requires_auto_tool_choice():
            raise ModelProviderError(message="tool_choice: type \"tool\" and \"any\" are not supported for this model.", status_code=400)
        return "answer"

    monkeypatch.setattr(ChatAnthropic, "ainvoke", fake_ainvoke)
    llm = runner_module.make_llm({"kind": "anthropic", "model": "claude-sonnet-5-5", "token": "xbt_test", "baseUrl": "https://xaas.example/api/browser-agent/llm/key"})
    assert llm.base_url == "https://xaas.example/api/browser-agent/llm/key"
    assert asyncio.run(llm.ainvoke([], dict)) == "answer"
    assert asyncio.run(llm.ainvoke([], dict)) == "answer"
    assert calls == [False, True, True]


def test_claude_client_keeps_other_errors(monkeypatch):
    from browser_use.llm import ChatAnthropic
    from browser_use.llm.exceptions import ModelProviderError

    async def fake_ainvoke(self, messages, output_format=None, **kwargs):
        raise ModelProviderError(message="overloaded", status_code=529)

    monkeypatch.setattr(ChatAnthropic, "ainvoke", fake_ainvoke)
    llm = runner_module.make_llm({"kind": "anthropic", "model": "claude-haiku-5-5", "token": "t", "baseUrl": "https://x"})
    try:
        asyncio.run(llm.ainvoke([], dict))
    except ModelProviderError:
        pass
    else:
        raise AssertionError("expected the error")
    assert llm._requires_auto_tool_choice() is False


async def test_downloads_are_kept_before_the_result(tmp_path, monkeypatch):
    from xaas_browser.tasks import downloads as downloads_module

    api = FakeApi(view={**VIEW, "downloads": True})
    calls = []

    async def task_download(task_key, path, *, name, mime_type):
        calls.append(("download", name, mime_type, api.results[:]))
        return {"id": "f1", "name": name, "path": f"invoices/{name}", "mime_type": mime_type, "size": path.stat().st_size}

    api.task_download = task_download
    file = tmp_path / "invoice.pdf"

    async def agent(*, view, browser, output, on_step, should_stop, save_file=None, downloads=False):
        assert downloads is True
        file.write_bytes(b"%PDF")
        browser.downloaded_files.append(str(file))
        return FakeHistory()

    runner, browser = make_runner(api, agent)
    browser.downloaded_files = []
    monkeypatch.setattr(downloads_module, "DOWNLOAD_GRACE_S", 0.01)
    monkeypatch.setattr(downloads_module.DownloadWatch.settle, "__defaults__", (1.0, 0.01))
    await runner.run_one(VIEW["taskKey"])
    # Uploaded first (XAAS lists it in the output when the result ends the task), then the result.
    assert calls == [("download", "invoice.pdf", "application/pdf", [])]
    assert len(api.results) == 1
    assert not file.exists()
