"""Entry point: the agent runs on an asyncio loop in a thread, the tray (or the console) in the main thread."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import logging.handlers
import signal
import sys
import threading

from xaas_browser import __version__
from xaas_browser.config import logs_dir


def _setup_logging(console: bool) -> None:
    handlers: list[logging.Handler] = [logging.handlers.RotatingFileHandler(logs_dir() / "agent.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")]
    if console:
        # A Windows console (or a redirect) may be cp1252: browser-use logs emoji, which must not raise.
        with contextlib.suppress(AttributeError, ValueError):
            sys.stdout.reconfigure(errors="replace")
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    # browser-use and aiortc are chatty at INFO.
    for name in ("browser_use", "aioice", "aiortc", "httpx", "httpcore", "cdp_use"):
        logging.getLogger(name).setLevel(logging.WARNING)


def main() -> None:
    parser = argparse.ArgumentParser(prog="xaas-browser", description="Keeps a real Chrome on this computer for XAAS workflows.")
    parser.add_argument("--console", action="store_true", help="run without the tray icon, logging to the console")
    parser.add_argument("--pair", metavar="CODE", help="pair with a code from XAAS (CODE@host) before starting")
    parser.add_argument("--unpair", action="store_true", help="forget the pairing and exit")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    _setup_logging(args.console)
    logger = logging.getLogger("xaas_browser")
    logger.info("XAAS Browser %s starting", __version__)

    from xaas_browser.agent import AgentRuntime

    if args.unpair:
        from xaas_browser.config import clear_pairing
        from xaas_browser.credentials import clear_token

        clear_token()
        clear_pairing()
        print("Unpaired.")
        return

    loop = asyncio.new_event_loop()
    ready = threading.Event()
    holder: dict[str, AgentRuntime] = {}

    async def start() -> None:
        runtime = AgentRuntime()
        holder["runtime"] = runtime
        ready.set()
        if args.pair:
            try:
                name = await runtime.pair(args.pair)
                logger.info("Paired as %s", name)
            except Exception as error:
                logger.error("Pairing failed: %s", error)
        await runtime.run()

    def run_loop() -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(start())
        finally:
            loop.close()

    thread = threading.Thread(target=run_loop, name="agent", daemon=True)
    thread.start()
    ready.wait()
    runtime = holder["runtime"]

    def quit_agent() -> None:
        future = asyncio.run_coroutine_threadsafe(runtime.shutdown(), loop)
        try:
            future.result(timeout=15)
        except Exception:
            logger.warning("Shutdown did not finish cleanly", exc_info=True)

    if args.console:
        stop = threading.Event()
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        runtime.listeners.append(lambda status: print(f"[{status.state}] {status.detail}", flush=True))
        while not stop.wait(0.5) and thread.is_alive():
            pass
        quit_agent()
        return

    from xaas_browser.ui.tray import run_tray

    run_tray(runtime, loop, quit_agent)


if __name__ == "__main__":
    main()
