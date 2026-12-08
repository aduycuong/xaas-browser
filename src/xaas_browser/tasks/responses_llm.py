"""browser-use's ChatOpenAI on OpenAI's Responses API: Browser Use's gateway (its `bu-*` models) serves only that.

browser-use 0.13 speaks Chat Completions; this client turns its messages into Responses input items (system as
developer, images as input images) and asks for the agent's output as strict JSON. Through the XAAS proxy, which adds
`store: false` and counts what the gateway charged.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from browser_use.llm.exceptions import ModelProviderError, ModelRateLimitError
from browser_use.llm.openai.chat import ChatOpenAI
from browser_use.llm.openai.serializer import OpenAIMessageSerializer
from browser_use.llm.schema import SchemaOptimizer
from browser_use.llm.views import ChatInvokeCompletion, ChatInvokeUsage


def to_responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Chat Completions messages -> Responses input items (text and images; assistant turns as output text)."""
    items: list[dict[str, Any]] = []
    for message in messages:
        role = message["role"]
        content = message.get("content")
        text_type = "output_text" if role == "assistant" else "input_text"
        parts: list[dict[str, Any]] = []
        if isinstance(content, str):
            parts.append({"type": text_type, "text": content})
        elif content:
            for part in content:
                if part.get("type") == "text":
                    parts.append({"type": text_type, "text": part["text"]})
                elif part.get("type") == "image_url":
                    parts.append({"type": "input_image", "image_url": part["image_url"]["url"], "detail": part["image_url"].get("detail") or "auto"})
        items.append({"role": "developer" if role == "system" else role, "content": parts})
    return items


@dataclass
class ResponsesChatOpenAI(ChatOpenAI):
    async def ainvoke(self, messages, output_format=None, **kwargs):  # type: ignore[override]
        params: dict[str, Any] = {"model": self.model, "input": to_responses_input(OpenAIMessageSerializer.serialize_messages(messages)), "store": False}
        if output_format is not None:
            schema = SchemaOptimizer.create_optimized_json_schema(output_format, remove_min_items=self.remove_min_items_from_schema, remove_defaults=self.remove_defaults_from_schema)
            params["text"] = {"format": {"type": "json_schema", "name": "agent_output", "schema": schema, "strict": True}}
        try:
            response = await self.get_client().responses.create(**params)
        except Exception as error:
            status = getattr(error, "status_code", None)
            if status == 429:
                raise ModelRateLimitError(message=str(error), model=self.name) from error
            raise ModelProviderError(message=str(error), status_code=status or 502, model=self.name) from error
        usage = None
        if response.usage is not None:
            cached = getattr(getattr(response.usage, "input_tokens_details", None), "cached_tokens", None)
            usage = ChatInvokeUsage(
                prompt_tokens=response.usage.input_tokens,
                prompt_cached_tokens=cached,
                prompt_cache_creation_tokens=None,
                prompt_image_tokens=None,
                completion_tokens=response.usage.output_tokens,
                total_tokens=response.usage.total_tokens,
            )
        text = response.output_text or ""
        if output_format is None:
            return ChatInvokeCompletion(completion=text, usage=usage)
        try:
            return ChatInvokeCompletion(completion=output_format.model_validate(json.loads(text)), usage=usage)
        except (ValueError, TypeError) as error:
            raise ModelProviderError(message=f"The model's answer is not the JSON asked for: {error}", status_code=502, model=self.name) from error
