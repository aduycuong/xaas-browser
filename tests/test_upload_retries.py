import httpx
import pytest

from xaas_browser import api_client
from xaas_browser.api_client import AgentApi, ApiError


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    async def sleep(_seconds):
        return None

    monkeypatch.setattr(api_client.asyncio, "sleep", sleep)


def agent_with(handler):
    """An AgentApi whose calls (to XAAS and to storage) all go to `handler`."""
    transport = httpx.MockTransport(handler)
    api = AgentApi("https://xaas.test", "token")
    api._client = httpx.AsyncClient(base_url="https://xaas.test", transport=transport)
    real = httpx.AsyncClient

    def storage_client(**kwargs):
        return real(transport=transport, **kwargs)

    return api, storage_client


GATEWAY_PAGE = '<!DOCTYPE HTML PUBLIC "-//IETF//DTD HTML 2.0//EN"><title>503 Service Unavailable</title>'


async def test_each_step_is_tried_again_after_a_gateway_error(tmp_path, monkeypatch):
    file = tmp_path / "invoice.pdf"
    file.write_bytes(b"%PDF-1.7 invoice")
    calls = {"start": 0, "put": 0, "complete": 0}
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/browser-agent/task-download":
            calls["start"] += 1
            if calls["start"] == 1:
                return httpx.Response(503, text=GATEWAY_PAGE)
            return httpx.Response(200, json={"uploadId": "u1", "uploadUrl": "https://storage.test/put", "headers": {"content-type": "application/pdf"}})
        if request.url.host == "storage.test":
            calls["put"] += 1
            bodies.append(request.read())
            if calls["put"] == 1:
                raise httpx.ConnectError("reset", request=request)
            return httpx.Response(200)
        if request.url.path == "/api/browser-agent/task-download/complete":
            calls["complete"] += 1
            if calls["complete"] < 3:
                return httpx.Response(502, text="Bad gateway")
            return httpx.Response(200, json={"id": "f1", "name": "invoice.pdf", "path": "out/invoice.pdf", "mime_type": "application/pdf", "size": 16})
        raise AssertionError(request.url)

    api, storage_client = agent_with(handler)
    monkeypatch.setattr(api_client.httpx, "AsyncClient", storage_client)
    kept = await api.task_download("key", file, name="invoice.pdf", mime_type="application/pdf")
    assert kept["path"] == "out/invoice.pdf"
    assert calls == {"start": 2, "put": 2, "complete": 3}
    assert bodies == [b"%PDF-1.7 invoice", b"%PDF-1.7 invoice"], "the file is sent whole each time"


async def test_a_refusal_is_not_tried_again(tmp_path):
    file = tmp_path / "invoice.pdf"
    file.write_bytes(b"%PDF")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(422, json={"message": "No folder is chosen for DOWNLOADS in this node, so downloads are not kept."})

    api, _ = agent_with(handler)
    with pytest.raises(ApiError) as raised:
        await api.task_download("key", file, name="invoice.pdf", mime_type="application/pdf")
    assert raised.value.status == 422
    assert calls == ["/api/browser-agent/task-download"]


async def test_gives_up_after_the_last_retry(tmp_path):
    file = tmp_path / "invoice.pdf"
    file.write_bytes(b"%PDF")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(503, text=GATEWAY_PAGE)

    api, _ = agent_with(handler)
    with pytest.raises(ApiError) as raised:
        await api.task_download("key", file, name="invoice.pdf", mime_type="application/pdf")
    assert raised.value.status == 503
    assert len(calls) == api_client.UPLOAD_RETRIES + 1
