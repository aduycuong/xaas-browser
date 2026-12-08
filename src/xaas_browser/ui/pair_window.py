"""A small window to paste the pairing code. Runs its own Tk loop in the calling thread."""

from __future__ import annotations

import asyncio
import tkinter as tk
from collections.abc import Callable
from concurrent.futures import Future
from tkinter import ttk

from PIL import ImageTk

from xaas_browser.ui.logo import xaas_logo


def open_pair_window(submit: Callable[[str], Future[str]]) -> None:
    """`submit` starts pairing on the agent's loop and returns its future (the device name, or an error)."""
    root = tk.Tk()
    root.title("XAAS Browser – Pair")
    logo = ImageTk.PhotoImage(xaas_logo(32), master=root)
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
