"""
The agent's life: wait to be paired, then send heartbeats and run commands until unpaired. It always connects out
(no port is opened) and reconnects by itself after a network drop, a sleep or a restart of XAAS.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from xaas_browser import api_client
from xaas_browser.api_client import AgentApi, ApiError, Unpaired
from xaas_browser.backoff import retry_delay
from xaas_browser.chrome import ChromeController
from xaas_browser.config import Pairing, clamp_window, clear_pairing, load_pairing, load_settings, save_pairing, save_settings
from xaas_browser.credentials import clear_token, load_token, save_token
from xaas_browser.pairing import parse_pairing
from xaas_browser.remote.hub import RemoteHub
from xaas_browser.rtdb_stream import ChildTracker, StreamClosed, stream_path
from xaas_browser.tasks.runner import TaskRunner, TaskState

logger = logging.getLogger(__name__)

#: Commands older than this when they arrive (the agent was off) are acked without running.
COMMAND_MAX_AGE_MS = 5 * 60 * 1000


@dataclass(frozen=True)
class AgentStatus:
    #: `unpaired`, `connecting`, `online`, `offline` (XAAS unreachable, retrying) or `error`.
    state: str
    detail: str = ""


class AgentRuntime:
    def __init__(self) -> None:
        self.settings = load_settings()
        self.chrome = ChromeController(chrome_path=self.settings.chrome_path, window=self.settings.window)
        self.status = AgentStatus("connecting")
        self.listeners: list[Callable[[AgentStatus], None]] = []
        self._paired = asyncio.Event()
        self._stopping = asyncio.Event()
        self._session_task: asyncio.Task[None] | None = None
        self._hub: RemoteHub | None = None
        self._tasks: TaskRunner | None = None
        #: Set to send the next heartbeat now (Chrome closed or restarted), not at the end of the interval.
        self._heartbeat_now = asyncio.Event()
        self.chrome.on_closed.append(self._chrome_closed)

    # -- state shown in the tray ---------------------------------------------------------------------------------

    def _set_status(self, state: str, detail: str = "") -> None:
        status = AgentStatus(state, detail)
        if status == self.status:
            return
        self.status = status
        logger.info("Status: %s %s", state, detail)
        for listener in list(self.listeners):
            with contextlib.suppress(Exception):
                listener(status)

    @property
    def running_task(self) -> TaskState | None:
        """The browser task running now, if any (the tray shows it)."""
        return self._tasks.current if self._tasks else None

    def _task_changed(self, _state: TaskState | None) -> None:
        for listener in list(self.listeners):
            with contextlib.suppress(Exception):
                listener(self.status)

    @property
    def remote_sessions(self) -> int:
        return self._hub.session_count if self._hub else 0

    # -- main loop -------------------------------------------------------------------------------------------------

    async def run(self) -> None:
        failures = 0
        while not self._stopping.is_set():
            pairing, token = load_pairing(), load_token()
            if not pairing or not token:
                self._set_status("unpaired", "Paste a pairing code from XAAS")
                self._paired.clear()
                waiter = asyncio.create_task(self._paired.wait())
                stopper = asyncio.create_task(self._stopping.wait())
                await asyncio.wait({waiter, stopper}, return_when=asyncio.FIRST_COMPLETED)
                waiter.cancel()
                stopper.cancel()
                continue
            self._session_task = asyncio.create_task(self._run_paired(pairing, token))
            try:
                await self._session_task
                failures = 0
            except asyncio.CancelledError:
                # Pairing again or unpairing restarts the session; shutting down ends the loop.
                if self._stopping.is_set():
                    break
            except Unpaired:
                if load_token() == token:
                    logger.warning("XAAS no longer knows this device: back to pairing")
                    await self._forget()
                else:
                    # Paired again meanwhile: the refused token was the old one, and the new pairing stays.
                    logger.info("The previous pairing was refused; the new one is used")
            except Exception as error:  # One broken part must not kill the agent (ExceptionGroup is an Exception).
                failures += 1
                logger.exception("The agent stopped unexpectedly; restarting")
                self._set_status("error", str(error)[:200])
                await asyncio.sleep(retry_delay(failures, cap=60))
            finally:
                self._session_task = None

    async def _run_paired(self, pairing: Pairing, token: str) -> None:
        self._set_status("connecting", pairing.base_url)
        api = AgentApi(pairing.base_url, token)
        self._hub = RemoteHub(self.chrome, headless=lambda: self.settings.headless, database_url=pairing.database_url, api=api)
        self._tasks = TaskRunner(api, browser=lambda: self.chrome.ensure_started(headless=self.settings.headless), on_change=self._task_changed)
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(self._heartbeats(api, pairing))
                group.create_task(self._commands(api, pairing))
                group.create_task(self._tasks.run())
        except* Unpaired as errors:
            raise Unpaired() from errors.exceptions[0]
        finally:
            self._tasks = None
            hub, self._hub = self._hub, None
            if hub is not None:
                await hub.stop_all()
            await api.close()

    async def _heartbeats(self, api: AgentApi, pairing: Pairing) -> None:
        interval = max(10, pairing.heartbeat_seconds)
        attempt = 0
        while True:
            try:
                window = self.chrome.started_window if self.chrome.running else self.settings.window
                await api.heartbeat(
                    chrome_running=self.chrome.running,
                    headless=self.chrome.headless if self.chrome.running else self.settings.headless,
                    remote_sessions=self.remote_sessions,
                    window=window,
                )
                attempt = 0
                self._set_status("online", pairing.base_url)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._heartbeat_now.wait(), interval)
                self._heartbeat_now.clear()
            except Unpaired:
                raise
            except (httpx.HTTPError, ApiError) as error:
                self._set_status("offline", f"XAAS unreachable: {error}")
                await asyncio.sleep(min(interval, retry_delay(attempt, cap=interval)))
                attempt += 1

    async def _commands(self, api: AgentApi, pairing: Pairing) -> None:
        tracker = ChildTracker()
        handled: set[str] = set()
        attempt = 0
        async with httpx.AsyncClient(follow_redirects=True) as client:
            while True:
                try:
                    async for event in stream_path(client, pairing.database_url, f"{pairing.channel_path}/commands"):
                        attempt = 0
                        for command_id, record in tracker.apply(event):
                            if command_id in handled:
                                continue
                            handled.add(command_id)
                            asyncio.create_task(self._run_command(api, command_id, record))
                except (httpx.HTTPError, StreamClosed) as error:
                    logger.info("Command stream dropped (%s), reconnecting", error)
                await asyncio.sleep(retry_delay(attempt, cap=30))
                attempt += 1

    async def _run_command(self, api: AgentApi, command_id: str, record: Any) -> None:
        command = record.get("command") if isinstance(record, dict) else None
        created_at = record.get("createdAt", 0) if isinstance(record, dict) else 0
        kind = command.get("type") if isinstance(command, dict) else None
        try:
            if not kind:
                logger.warning("Ignoring a malformed command %s", command_id)
            # An old task command still goes through: XAAS says (410) whether the task is still to run.
            elif time.time() * 1000 - created_at > COMMAND_MAX_AGE_MS and not kind.startswith("browser.task"):
                logger.info("Skipping %s: it waited too long", kind)
            elif kind == "remote.start" and self._hub:
                await self._hub.start(command["sessionKey"], command.get("iceServers") or [], command.get("url"))
            elif kind == "remote.stop" and self._hub:
                await self._hub.stop(command["sessionKey"])
            elif kind == "browser.task" and self._tasks:
                self._tasks.submit(str(command["taskKey"]))
            elif kind == "browser.task.stop" and self._tasks:
                self._tasks.stop(str(command["taskKey"]))
            elif kind == "browser.restart":
                await self.set_headless(bool(command.get("headless")), restart=True)
            elif kind == "browser.window":
                window = command.get("window") if isinstance(command.get("window"), dict) else {}
                await self.set_window(int(window.get("width") or 0), int(window.get("height") or 0))
            else:
                logger.info("Ignoring a command this version does not know: %s", kind)
        except Exception:
            logger.exception("Command %s failed", kind)
        finally:
            with contextlib.suppress(Exception):
                await api.ack(command_id)

    # -- actions from the tray (run on the agent's loop) ---------------------------------------------------------

    async def pair(self, text: str) -> str:
        """Pairs with a code from XAAS; returns the device name it was paired as. Raises with a message for the person."""
        code = parse_pairing(text)
        try:
            result = await api_client.pair(code.base_url, code.raw)
        except ApiError as error:
            raise RuntimeError(error.args[0] if error.status < 500 else f"XAAS answered {error.status}. Try again.") from error
        except httpx.HTTPError as error:
            raise RuntimeError(f"XAAS could not be reached at {code.base_url}.") from error
        # Saved before the running session stops: the loop then starts again on the new token, never on the old one
        # (which XAAS now refuses, and whose refusal used to forget the pairing just made).
        save_token(result["token"])
        save_pairing(Pairing(base_url=code.base_url, connection_id=result["connectionId"], database_url=result["databaseUrl"], channel_path=result["channelPath"], heartbeat_seconds=int(result.get("heartbeatSeconds", 30)), device_name=api_client.device_name()))
        await self._stop_session()
        self._paired.set()
        return api_client.device_name()

    async def unpair(self) -> None:
        await self._stop_session()
        await self._forget()
        self._paired.clear()

    async def set_headless(self, headless: bool, *, restart: bool = False) -> None:
        self.settings.headless = headless
        save_settings(self.settings)
        if restart or self.chrome.running:
            if self._hub:
                await self._hub.stop_all()
            await self.chrome.restart(headless=headless)
            self._heartbeat_now.set()

    async def set_window(self, width: int, height: int) -> None:
        """The page size (0: the screen's). A running Chrome restarts with it now, unless a task runs on it: then it
        applies at Chrome's next start."""
        window = clamp_window(width, height)
        self.settings.window_width, self.settings.window_height = window or (0, 0)
        save_settings(self.settings)
        self.chrome.window = window
        if self.chrome.running and self.chrome.started_window != window:
            if self._tasks and self._tasks.current:
                logger.info("Page size %s applies when the task ends and Chrome next starts", window)
            else:
                if self._hub:
                    await self._hub.stop_all()
                await self.chrome.restart(headless=self.chrome.headless)
        self._heartbeat_now.set()

    async def _chrome_closed(self) -> None:
        """The person closed Chrome: end the remote sessions (their picture is gone) and tell XAAS now."""
        if self._hub:
            await self._hub.stop_all()
        self._heartbeat_now.set()
        for listener in list(self.listeners):
            with contextlib.suppress(Exception):
                listener(self.status)

    async def restart_chrome(self) -> None:
        await self.set_headless(self.settings.headless, restart=True)

    async def shutdown(self) -> None:
        self._stopping.set()
        await self._stop_session()
        await self.chrome.stop()

    async def _stop_session(self) -> None:
        task = self._session_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _forget(self) -> None:
        clear_token()
        clear_pairing()
        self._set_status("unpaired", "Paste a pairing code from XAAS")
