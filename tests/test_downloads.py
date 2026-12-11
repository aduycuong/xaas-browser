import asyncio

from xaas_browser.tasks import downloads as downloads_module
from xaas_browser.tasks.downloads import DownloadWatch, keep_downloads, mime_type_of


class FakeWatchdog:
    def __init__(self):
        self.start, self.progress = [], []

    def register_download_callbacks(self, on_start=None, on_progress=None, on_complete=None):
        self.start.append(on_start)
        self.progress.append(on_progress)

    def unregister_download_callbacks(self, on_start=None, on_progress=None, on_complete=None):
        self.start.remove(on_start)
        self.progress.remove(on_progress)


class FakeSession:
    """browser-use's BrowserSession, as far as downloads go: the files downloaded so far, and its watchdog."""

    def __init__(self, files=()):
        self._files = list(files)
        self._downloads_watchdog = FakeWatchdog()

    @property
    def downloaded_files(self):
        return list(self._files)

    def download(self, path, guid="g1", *, finish_after=0.0):
        """Chrome starts a download (a click on Download, a blob: link, the PDF viewer) and finishes it later."""
        for callback in self._downloads_watchdog.start:
            callback({"guid": guid})

        async def finish():
            await asyncio.sleep(finish_after)
            path.write_bytes(b"%PDF-1.7 invoice")
            self._files.append(str(path))
            for callback in self._downloads_watchdog.progress:
                callback({"guid": guid, "state": "completed"})

        return asyncio.create_task(finish())


async def test_only_files_of_the_task_are_new(tmp_path):
    old = tmp_path / "old.pdf"
    old.write_bytes(b"old")
    session = FakeSession([str(old)])
    watch = DownloadWatch(session)
    await session.download(tmp_path / "invoice.pdf")
    assert watch.new_files() == [tmp_path / "invoice.pdf"]


async def test_the_end_of_a_task_waits_for_a_running_download(tmp_path):
    session = FakeSession()
    watch = DownloadWatch(session)
    session.download(tmp_path / "invoice.pdf", finish_after=0.3)
    assert watch.running == 1
    await watch.settle(timeout=5, grace=0.1)
    assert watch.running == 0
    assert watch.new_files() == [tmp_path / "invoice.pdf"]
    watch.close()
    assert session._downloads_watchdog.start == []


async def test_a_download_that_never_ends_is_left_out(tmp_path, monkeypatch):
    session = FakeSession()
    watch = DownloadWatch(session)
    task = session.download(tmp_path / "huge.zip", finish_after=10)
    await watch.settle(timeout=0.3, grace=0.05)
    assert watch.running == 1 and watch.new_files() == []
    task.cancel()


async def test_downloads_are_uploaded_then_removed(tmp_path):
    session = FakeSession()
    watch = DownloadWatch(session)
    await session.download(tmp_path / "invoice.pdf", "a")
    await session.download(tmp_path / "refused.pdf", "b")
    uploaded = []

    async def upload(path, name, mime_type):
        if name == "refused.pdf":
            raise RuntimeError("This task already kept 20 downloaded files")
        uploaded.append((path.read_bytes(), name, mime_type))
        return {"id": "f1", "name": name, "path": f"invoices/{name}", "mime_type": mime_type, "size": 16}

    kept = await keep_downloads(watch, upload)
    assert kept == [{"id": "f1", "name": "invoice.pdf", "path": "invoices/invoice.pdf", "mime_type": "application/pdf", "size": 16}]
    assert uploaded == [(b"%PDF-1.7 invoice", "invoice.pdf", "application/pdf")]
    # Nothing of the task's downloads stays on this computer, kept or not.
    assert list(tmp_path.iterdir()) == []


async def test_without_a_folder_downloads_are_only_removed(tmp_path):
    session = FakeSession()
    watch = DownloadWatch(session)
    await session.download(tmp_path / "invoice.pdf")
    assert await keep_downloads(watch, None) == []
    assert list(tmp_path.iterdir()) == []


def test_mime_type_from_the_name(tmp_path):
    assert mime_type_of(tmp_path / "a.pdf") == "application/pdf"
    assert mime_type_of(tmp_path / "noext") == "application/octet-stream"
    assert downloads_module.MAX_DOWNLOADS == 20
