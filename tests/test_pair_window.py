import multiprocessing
import threading
from concurrent.futures import Future

from xaas_browser.ui.pair_window import serve, submitter


def done(value=None, error=None):
    future = Future()
    if error is not None:
        future.set_exception(error)
    else:
        future.set_result(value)
    return future


def test_the_window_sends_each_code_and_reads_the_device_name_or_the_error():
    window, app = multiprocessing.Pipe()
    codes = []

    def pair(code):
        codes.append(code)
        return done("My laptop") if code == "K7P2-9QXM@xaas.im" else done(error=RuntimeError("This code expired."))

    threading.Thread(target=serve, args=(app, pair), daemon=True).start()
    submit = submitter(window)
    assert submit("K7P2-9QXM@xaas.im").result(timeout=5) == "My laptop"
    try:
        submit("OLD1-CODE@xaas.im").result(timeout=5)
    except RuntimeError as error:
        assert str(error) == "This code expired."
    else:
        raise AssertionError("expected the error")
    assert codes == ["K7P2-9QXM@xaas.im", "OLD1-CODE@xaas.im"]


def test_the_app_stops_serving_when_the_window_closes_and_the_window_hears_when_the_app_stops():
    window, app = multiprocessing.Pipe()
    server = threading.Thread(target=serve, args=(app, lambda code: done("x")), daemon=True)
    server.start()
    window.close()
    server.join(timeout=5)
    assert not server.is_alive()

    window, app = multiprocessing.Pipe()
    app.close()
    try:
        submitter(window)("K7P2-9QXM@xaas.im").result(timeout=5)
    except RuntimeError as error:
        assert "stopped" in str(error)
    else:
        raise AssertionError("expected the error")
