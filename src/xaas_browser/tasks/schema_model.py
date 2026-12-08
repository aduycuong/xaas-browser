"""The task's `output_schema` (JSON Schema, from the node) as the pydantic model browser-use asks the model to fill."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from browser_use.tools.extraction.schema_utils import schema_dict_to_pydantic_model
from pydantic import BaseModel

#: The field a schema that is not an object (a list, a string…) is wrapped in: browser-use wants an object.
WRAPPED = "result"


@dataclass(frozen=True)
class OutputModel:
    model: type[BaseModel]
    #: The answer as the node's schema has it (the wrapper taken off).
    unwrap: Callable[[dict[str, Any]], Any]


def output_model(schema: dict[str, Any] | None) -> OutputModel | None:
    """The model for `schema`, or None without one. Raises ValueError for a schema browser-use cannot follow
    ($ref, anyOf…)."""
    if not schema:
        return None
    if schema.get("type") == "object" and schema.get("properties"):
        return OutputModel(schema_dict_to_pydantic_model(schema), lambda answer: answer)
    wrapped = {"type": "object", "properties": {WRAPPED: schema}, "required": [WRAPPED]}
    return OutputModel(schema_dict_to_pydantic_model(wrapped), lambda answer: answer.get(WRAPPED))


def read_answer(output: OutputModel, final_result: str | None) -> Any:
    """The structured answer from the agent's last result (JSON text of the model), or None when it is not one."""
    if not final_result:
        return None
    try:
        parsed = output.model.model_validate_json(final_result)
    except ValueError:
        try:
            parsed = output.model.model_validate(json.loads(final_result))
        except (ValueError, TypeError):
            return None
    return output.unwrap(parsed.model_dump(mode="json"))
