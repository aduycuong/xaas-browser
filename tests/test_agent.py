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
