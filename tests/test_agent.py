import asyncio

import pytest

from xaas_browser import agent as agent_module
from xaas_browser.api_client import Unpaired
from xaas_browser.config import Pairing, load_pairing, save_pairing


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XAAS_BROWSER_HOME", str(tmp_path))
    store: dict[str, str] = {}
    monkeypatch.setattr(agent_module, "load_token", lambda: store.get("token"))
    monkeypatch.setattr(agent_module, "save_token", lambda token: store.__setitem__("token", token))
    monkeypatch.setattr(agent_module, "clear_token", lambda: store.pop("token", None))
    return store


async def test_unpaired_agent_waits_for_a_code():
    runtime = agent_module.AgentRuntime()
    task = asyncio.create_task(runtime.run())
    await asyncio.sleep(0.05)
    assert runtime.status.state == "unpaired"
    await runtime.shutdown()
    await asyncio.wait_for(task, 2)


async def test_a_401_forgets_the_pairing(isolated_home, monkeypatch):
    isolated_home["token"] = "xb_x.y"
    save_pairing(Pairing(base_url="http://localhost:3000", connection_id="c", database_url="https://db", channel_path="browserChannels/k"))

    async def refused(self, pairing, token):
        raise Unpaired()

    monkeypatch.setattr(agent_module.AgentRuntime, "_run_paired", refused)
    runtime = agent_module.AgentRuntime()
    task = asyncio.create_task(runtime.run())
    await asyncio.sleep(0.05)
    assert runtime.status.state == "unpaired"
    assert load_pairing() is None and "token" not in isolated_home
    await runtime.shutdown()
    await asyncio.wait_for(task, 2)


async def test_an_unexpected_error_restarts_instead_of_dying(isolated_home, monkeypatch):
    isolated_home["token"] = "xb_x.y"
    save_pairing(Pairing(base_url="http://localhost:3000", connection_id="c", database_url="https://db", channel_path="browserChannels/k"))
    calls = 0

    async def broken(self, pairing, token):
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    monkeypatch.setattr(agent_module.AgentRuntime, "_run_paired", broken)
    monkeypatch.setattr(agent_module, "retry_delay", lambda attempt, cap=60: 0.01)
    runtime = agent_module.AgentRuntime()
    task = asyncio.create_task(runtime.run())
    await asyncio.sleep(0.2)
    assert calls >= 2
    await runtime.shutdown()
    await asyncio.wait_for(task, 2)


async def test_old_commands_are_acked_without_running(monkeypatch):
    runtime = agent_module.AgentRuntime()
    acked = []

    class Api:
        async def ack(self, command_id):
            acked.append(command_id)

    restarted = []

    async def fake_set_headless(headless, restart=False):
        restarted.append(headless)

    monkeypatch.setattr(runtime, "set_headless", fake_set_headless)
    await runtime._run_command(Api(), "-old", {"command": {"type": "browser.restart", "headless": True}, "createdAt": 0})
    assert acked == ["-old"] and restarted == []
    import time

    await runtime._run_command(Api(), "-new", {"command": {"type": "browser.restart", "headless": True}, "createdAt": time.time() * 1000})
    assert acked == ["-old", "-new"] and restarted == [True]


def test_settings_default_to_a_fixed_page_size():
    from xaas_browser.config import load_settings

    assert load_settings().window == (1440, 900)


def test_window_sizes_are_kept_in_range():
    from xaas_browser.config import clamp_window

    assert clamp_window(0, 0) is None
    assert clamp_window(1280, 800) == (1280, 800)
    assert clamp_window(100, 99999) == (800, 2160)
    assert clamp_window(1080, 1920) == (1080, 1920)


def test_window_args_fix_the_page_at_scale_1():
    from xaas_browser.chrome import window_args

    assert window_args(None, headless=False) == {}
    assert window_args((1440, 900), headless=True) == {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 1.0}
    shown = window_args((1440, 900), headless=False)
    assert shown["viewport"] == {"width": 1440, "height": 900} and shown["window_size"]["width"] > 1440


async def test_set_window_saves_and_waits_for_a_running_task(monkeypatch):
    from xaas_browser.config import load_settings

    runtime = agent_module.AgentRuntime()
    restarts = []

    async def restart(*, headless):
        restarts.append(runtime.chrome.window)

    monkeypatch.setattr(runtime.chrome, "restart", restart)
    monkeypatch.setattr(type(runtime.chrome), "running", property(lambda self: True))
    runtime.chrome._started_window = (1440, 900)

    class Busy:
        current = object()

    runtime._tasks = Busy()
    await runtime.set_window(1280, 800)
    assert load_settings().window == (1280, 800) and runtime.chrome.window == (1280, 800) and restarts == []

    runtime._tasks = None
    await runtime.set_window(0, 0)
    assert load_settings().window is None and restarts == [None]


async def test_pairing_again_keeps_the_new_pairing(isolated_home, monkeypatch):
    """The old session's token is refused once XAAS pairs again: that refusal must not forget the new pairing."""
    isolated_home["token"] = "xb_old.y"
    save_pairing(Pairing(base_url="http://localhost:3000", connection_id="old", database_url="https://db", channel_path="browserChannels/old"))
    sessions: list[str] = []

    async def session(self, pairing, token):
        sessions.append(token)
        if token == "xb_old.y":
            # The old session is still running when the new token is saved, then XAAS refuses it.
            await asyncio.sleep(0.05)
            raise Unpaired()
        await asyncio.sleep(10)

    async def pair(base_url, raw):
        return {"token": "xb_new.y", "connectionId": "new", "databaseUrl": "https://db", "channelPath": "browserChannels/new"}

    monkeypatch.setattr(agent_module.AgentRuntime, "_run_paired", session)
    monkeypatch.setattr(agent_module.api_client, "pair", pair)
    runtime = agent_module.AgentRuntime()
    task = asyncio.create_task(runtime.run())
    await asyncio.sleep(0.01)
    await runtime.pair("ABCD-EFGH@localhost:3000")
    await asyncio.sleep(0.2)
    assert isolated_home["token"] == "xb_new.y"
    assert load_pairing().connection_id == "new"
    assert sessions[-1] == "xb_new.y"
    await runtime.shutdown()
    await asyncio.wait_for(task, 2)
