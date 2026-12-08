"""Control events from the viewer (XAAS `ControlEvent`, sent on the data channel `control`)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter


class MouseControlEvent(BaseModel):
    type: Literal["mouse"]
    event: Literal["mouseMoved", "mousePressed", "mouseReleased", "mouseWheel"]
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    button: Literal["left", "right", "middle"] | None = None
    clickCount: int | None = Field(default=None, ge=1, le=3)
    deltaX: float = 0.0
    deltaY: float = 0.0


class KeyControlEvent(BaseModel):
    type: Literal["key"]
    event: Literal["keyDown", "keyUp"]
    key: str = Field(min_length=1, max_length=40)
    code: str = ""


class TextControlEvent(BaseModel):
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=10_000)


class NavigateControlEvent(BaseModel):
    type: Literal["navigate"]
    url: str = Field(pattern=r"^https?://", max_length=4_000)


class HistoryControlEvent(BaseModel):
    type: Literal["history"]
    action: Literal["back", "forward", "reload"]


ControlEvent = Annotated[
    MouseControlEvent | KeyControlEvent | TextControlEvent | NavigateControlEvent | HistoryControlEvent,
    Field(discriminator="type"),
]

control_event_adapter: TypeAdapter[ControlEvent] = TypeAdapter(ControlEvent)


def parse_control_event(raw: str | bytes) -> ControlEvent | None:
    """A data channel message as an event; None when it is not one (logged by the caller)."""
    try:
        return control_event_adapter.validate_json(raw)
    except ValueError:
        return None
