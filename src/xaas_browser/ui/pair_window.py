"""A small window to paste the pairing code, in a process of its own.

Tk needs the main thread of its process, and on macOS so does every window: the tray holds the app's main thread, so
the window runs in a child process (`PairWindow`). The child sends each code on a pipe and the app answers with the
device name or the error.
"""

from __future__ import annotations

import asyncio
import logging
import multiprocessing
import threading
import tkinter as tk
from collections.abc import Callable
from concurrent.futures import Future
from multiprocessing.connection import Connection
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from xaas_browser.ui.logo import app_logo

logger = logging.getLogger(__name__)

#: How long the app waits for XAAS to answer a pairing code.
PAIR_TIMEOUT = 60


def open_pair_window(submit: Callable[[str], Future[str]]) -> None:
    """`submit` starts pairing on the agent's loop and returns its future (the device name, or an error)."""
    root = tk.Tk()
    root.title("XAAS Browser – Pair")
    logo = ImageTk.PhotoImage(app_logo(32), master=root)
    root.iconphoto(True, logo)
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frame = ttk.Frame(root, padding=16)
    frame.grid()
    ttk.Label(frame, text="In XAAS: Connections → New → Browser → Create pairing code.\nPaste the code here:").grid(row=0, column=0, columnspan=2, sticky="w")
    code = tk.StringVar()
    entry = ttk.Entry(frame, textvariable=code, width=44, font=("Consolas", 11))
    entry.grid(row=1, column=0, pady=(8, 0), sticky="we")
    message = tk.StringVar()
    label = ttk.Label(frame, textvariable=message, wraplength=380, foreground="#555")
    label.grid(row=2, column=0, columnspan=2, pady=(8, 0), sticky="w")
    button = ttk.Button(frame, text="Pair")
    button.grid(row=1, column=1, padx=(8, 0), pady=(8, 0))

    def poll(future: Future[str]) -> None:
        if not future.done():
            root.after(150, poll, future)
            return
        button.state(["!disabled"])
        error = future.exception()
        if error is not None:
            label.configure(foreground="#b3261e")
            message.set(str(error) or "Pairing failed.")
            return
        label.configure(foreground="#1e7f3b")
        message.set(f"Paired as {future.result()}. You can close this window.")
        root.after(1800, root.destroy)

    def on_submit(_event: object = None) -> None:
        text = code.get().strip()
        if not text:
            return
        button.state(["disabled"])
        label.configure(foreground="#555")
        message.set("Pairing…")
        poll(submit(text))

    button.configure(command=on_submit)
    entry.bind("<Return>", on_submit)
    entry.focus_set()
    root.mainloop()


def run_on_loop(loop: asyncio.AbstractEventLoop, coroutine_factory: Callable[[str], object]) -> Callable[[str], Future[str]]:
    return lambda text: asyncio.run_coroutine_threadsafe(coroutine_factory(text), loop)  # type: ignore[arg-type]


def submitter(conn: Connection) -> Callable[[str], Future[str]]:
    """In the child: sends a code to the app and gives the answer as a future (one code at a time: Pair is disabled
    while it waits)."""
    lock = threading.Lock()

    def submit(text: str) -> Future[str]:
        future: Future[str] = Future()

        def ask() -> None:
            try:
                with lock:
                    conn.send({"code": text})
                    answer = conn.recv()
                if answer.get("error"):
                    future.set_exception(RuntimeError(answer["error"]))
                else:
                    future.set_result(str(answer["name"]))
            except (EOFError, OSError):
                future.set_exception(RuntimeError("XAAS Browser stopped."))

        threading.Thread(target=ask, daemon=True).start()
        return future

    return submit


def child_main(conn: Connection) -> None:
    """The child process: the window on its main thread."""
    try:
        open_pair_window(submitter(conn))
    finally:
        conn.close()


def serve(conn: Connection, pair: Callable[[str], Future[str]]) -> None:
    """In the app: pairs each code the window sends and answers it, until the window closes."""
    while True:
        try:
            message: Any = conn.recv()
        except (EOFError, OSError):
            return
        try:
            answer = {"name": pair(str(message["code"])).result(timeout=PAIR_TIMEOUT)}
        except Exception as error:
            answer = {"error": str(error) or "Pairing failed."}
        try:
            conn.send(answer)
        except OSError:
            return


class PairWindow:
    """Opens the pair window in a child process, one at a time."""

    def __init__(self, pair: Callable[[str], Future[str]]) -> None:
        self._pair = pair
        self._lock = threading.Lock()
        self._process: Any = None

    def open(self) -> None:
        with self._lock:
            if self._process is not None and self._process.is_alive():
                return
            context = multiprocessing.get_context("spawn")
            conn, child_conn = context.Pipe()
            self._process = context.Process(target=child_main, args=(child_conn,), name="pair-window", daemon=True)
            self._process.start()
            child_conn.close()
        threading.Thread(target=serve, args=(conn, self._pair), name="pair-window", daemon=True).start()
