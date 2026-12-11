"""
Reads a Realtime Database path as it changes, over REST streaming (Server-Sent Events). No sign-in: the paths the
agent reads sit under keys only it knows (see XAAS `.ai/rtdb-rules.md`). The agent never writes to the database.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: The database sends a `keep-alive` about every 30 s. A stream silent this long is dead (a sleep or a network change
#: leaves the connection half-open, with no error): the read times out and the caller reconnects.
STREAM_READ_TIMEOUT_S = 75.0


@dataclass(frozen=True)
class RtdbEvent:
    #: `put` replaces the value at `path`, `patch` merges `data` into it (both relative to the watched path).
    kind: str
    path: str
    data: Any


class StreamClosed(Exception):
    """The database ended the stream (`cancel`: the rules refuse the path; `auth_revoked`)."""


def parse_sse(lines: list[str]) -> tuple[str, str] | None:
    """One SSE message (its lines, without the blank line) as `(event, data)`, or None when it has no event."""
    event = ""
    data: list[str] = []
    for line in lines:
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    return (event, "\n".join(data)) if event else None


def to_rtdb_event(event: str, data: str) -> RtdbEvent | None:
    """A `put` / `patch` message as an event; None for keep-alive. Raises StreamClosed for `cancel` / `auth_revoked`."""
    if event in {"put", "patch"}:
        payload = json.loads(data)
        return RtdbEvent(kind=event, path=payload.get("path", "/"), data=payload.get("data"))
    if event in {"cancel", "auth_revoked"}:
        raise StreamClosed(f"{event}: {data}")
    return None


async def stream_path(client: httpx.AsyncClient, database_url: str, path: str) -> AsyncIterator[RtdbEvent]:
    """Events of `path` until the connection drops or goes silent (the caller reconnects). The first event is the whole
    value."""
    url = f"{database_url.rstrip('/')}/{path.strip('/')}.json"
    async with client.stream("GET", url, headers={"Accept": "text/event-stream"}, timeout=httpx.Timeout(15.0, read=STREAM_READ_TIMEOUT_S)) as response:
        if response.status_code != 200:
            body = await response.aread()
            raise StreamClosed(f"HTTP {response.status_code}: {body[:200]!r}")
        lines: list[str] = []
        async for line in response.aiter_lines():
            if line:
                lines.append(line)
                continue
            message = parse_sse(lines)
            lines = []
            if message:
                parsed = to_rtdb_event(*message)
                if parsed:
                    yield parsed


class ChildTracker:
    """
    Keeps which direct children of a watched path exist, from its put / patch events, and tells which ones are new.
    Used for the command channel: each child is one command.
    """

    def __init__(self) -> None:
        self.children: dict[str, Any] = {}

    def apply(self, event: RtdbEvent) -> list[tuple[str, Any]]:
        """Applies the event; returns the children that appeared or changed, in key order (push ids sort by time)."""
        parts = [part for part in event.path.split("/") if part]
        changed: dict[str, Any] = {}
        if not parts:
            values = event.data if isinstance(event.data, dict) else {}
            if event.kind == "put":
                self.children = {}
            for key, value in values.items():
                if value is None:
                    self.children.pop(key, None)
                else:
                    self.children[key] = value
                    changed[key] = value
        else:
            key = parts[0]
            if len(parts) == 1 and event.kind == "put":
                value = event.data
            else:
                # A deeper write or a patch: rebuild the child from what is known.
                value = dict(self.children.get(key) or {})
                target = value
                for part in parts[1:-1] if len(parts) > 1 else []:
                    target = target.setdefault(part, {})
                if len(parts) == 1:
                    value.update(event.data or {})
                elif event.data is None:
                    target.pop(parts[-1], None)
                else:
                    target[parts[-1]] = event.data
            if value is None:
                self.children.pop(key, None)
            else:
                self.children[key] = value
                changed[key] = value
        return sorted(changed.items())
