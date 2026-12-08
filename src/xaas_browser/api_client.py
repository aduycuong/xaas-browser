"""Calls to XAAS (`/api/browser-agent/*`). Everything the agent writes goes through here, with its device token."""

from __future__ import annotations

import logging
import platform
from typing import Any

import httpx

from xaas_browser import __version__

logger = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0, connect=10.0)


class Unpaired(Exception):
    """XAAS no longer knows this device's token (the connection was removed or paired again)."""


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _error(response: httpx.Response) -> ApiError:
    try:
        body = response.json()
        message = body.get("message") or body.get("error") or response.text
    except ValueError:
        message = response.text
    return ApiError(response.status_code, str(message)[:300])


def device_name() -> str:
    return platform.node() or "This computer"


def os_name() -> str:
    return f"{platform.system()} {platform.release()}".strip()


async def pair(base_url: str, pairing: str) -> dict[str, Any]:
    """Takes the code; returns `{connectionId, token, databaseUrl, channelPath, heartbeatSeconds}`."""
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
        response = await client.post(
            f"{base_url}/api/browser-agent/pair",
            json={"pairing": pairing, "deviceName": device_name(), "os": os_name(), "appVersion": __version__},
        )
    if response.status_code != 200:
        raise _error(response)
    return response.json()


class AgentApi:
    def __init__(self, base_url: str, token: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=TIMEOUT,
            follow_redirects=True,
            headers={"Authorization": f"Bearer {token}", "User-Agent": f"xaas-browser/{__version__}"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.post(path, json=body)
        if response.status_code == 401:
            raise Unpaired()
        if response.status_code != 200:
            raise _error(response)
        return response.json()

    async def heartbeat(self, *, chrome_running: bool, headless: bool, remote_sessions: int) -> dict[str, Any]:
        return await self._post(
            "/api/browser-agent/heartbeat",
            {"chromeRunning": chrome_running, "headless": headless, "appVersion": __version__, "remoteSessions": remote_sessions},
        )

    async def ack(self, command_id: str) -> None:
        await self._post("/api/browser-agent/ack", {"commandId": command_id})

    async def session_update(self, session_key: str, status: str, *, sdp: str | None = None, error: str | None = None) -> None:
        body: dict[str, Any] = {"sessionKey": session_key, "status": status}
        if sdp is not None:
            body["sdp"] = sdp
        if error is not None:
            body["error"] = error[:2000]
        await self._post("/api/browser-agent/session", body)
