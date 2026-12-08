import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from xaas_browser.tasks import runner as runner_module
from xaas_browser.tasks.responses_llm import ResponsesChatOpenAI, to_responses_input


def test_messages_become_responses_input():
    items = to_responses_input([
        {"role": "system", "content": "rules"},
        {"role": "user", "content": [{"type": "text", "text": "page"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA", "detail": "high"}}]},
        {"role": "assistant", "content": "done"},
    ])
    assert items == [
        {"role": "developer", "content": [{"type": "input_text", "text": "rules"}]},
        {"role": "user", "content": [{"type": "input_text", "text": "page"}, {"type": "input_image", "image_url": "data:image/png;base64,AA", "detail": "high"}]},
        {"role": "assistant", "content": [{"type": "output_text", "text": "done"}]},
    ]


class Answer(BaseModel):
    heading: str


class FakeResponses:
    def __init__(self, text):
        self.text = text
        self.sent = None

    async def create(self, **params):
        self.sent = params
        usage = SimpleNamespace(input_tokens=100, output_tokens=5, total_tokens=105, input_tokens_details=SimpleNamespace(cached_tokens=40))
        return SimpleNamespace(output_text=self.text, usage=usage)


def make(monkeypatch, text):
    responses = FakeResponses(text)
    llm = runner_module.make_llm({"kind": "browser_use", "model": "bu-4.0-mini", "token": "xbt_t", "baseUrl": "https://xaas.example/api/browser-agent/llm/k/v1"})
    monkeypatch.setattr(ResponsesChatOpenAI, "get_client", lambda self: SimpleNamespace(responses=responses))
    return llm, responses


def test_browser_use_models_ask_strict_json_without_storing(monkeypatch):
    from browser_use.llm.messages import UserMessage

    llm, responses = make(monkeypatch, '{"heading": "Example Domain"}')
    assert isinstance(llm, ResponsesChatOpenAI) and str(llm.base_url) == "https://xaas.example/api/browser-agent/llm/k/v1"
    result = asyncio.run(llm.ainvoke([UserMessage(content="go")], Answer))
    assert result.completion == Answer(heading="Example Domain")
    assert result.usage.prompt_tokens == 100 and result.usage.prompt_cached_tokens == 40 and result.usage.completion_tokens == 5
    assert responses.sent["model"] == "bu-4.0-mini" and responses.sent["store"] is False
    assert responses.sent["text"]["format"]["type"] == "json_schema" and responses.sent["text"]["format"]["strict"] is True


def test_an_answer_that_is_not_the_json_is_a_provider_error(monkeypatch):
    from browser_use.llm.exceptions import ModelProviderError
    from browser_use.llm.messages import UserMessage

    llm, _ = make(monkeypatch, "not json")
    with pytest.raises(ModelProviderError):
        asyncio.run(llm.ainvoke([UserMessage(content="go")], Answer))
