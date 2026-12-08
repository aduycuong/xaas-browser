"""Where the app keeps its files, and the settings and pairing it remembers (the device token is in the keyring)."""

from __future__ import annotations

import json
import os
import platform
from dataclasses import asdict, dataclass, field
from pathlib import Path


def data_dir() -> Path:
    """`%LOCALAPPDATA%/XaasBrowser` on Windows, ~/.xaas-browser elsewhere. `XAAS_BROWSER_HOME` overrides it (tests, several agents)."""
    override = os.environ.get("XAAS_BROWSER_HOME")
    if override:
        root = Path(override)
    elif platform.system() == "Windows" and os.environ.get("LOCALAPPDATA"):
        root = Path(os.environ["LOCALAPPDATA"]) / "XaasBrowser"
    else:
        root = Path.home() / ".xaas-browser"
    root.mkdir(parents=True, exist_ok=True)
    return root


def profile_dir() -> Path:
    """The Chrome profile of the agent: its own, so the person's everyday Chrome is untouched (and CDP is allowed)."""
    path = data_dir() / "chrome-profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Settings:
    """What the person chooses in the tray."""

    headless: bool = False
    #: Chrome to launch; empty finds the installed Google Chrome.
    chrome_path: str = ""


@dataclass
class Pairing:
    """What pairing returned, besides the token: where XAAS and its Realtime Database are, and this device's channel."""

    base_url: str
    connection_id: str
    database_url: str
    channel_path: str
    heartbeat_seconds: int = 30
    device_name: str = field(default_factory=platform.node)


def _read(name: str) -> dict | None:
    path = data_dir() / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(name: str, value: dict) -> None:
    path = data_dir() / name
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, indent=2)
        handle.write("\n")
    tmp.replace(path)


def load_settings() -> Settings:
    raw = _read("settings.json") or {}
    return Settings(headless=bool(raw.get("headless", False)), chrome_path=str(raw.get("chrome_path", "")))


def save_settings(settings: Settings) -> None:
    _write("settings.json", asdict(settings))


def load_pairing() -> Pairing | None:
    raw = _read("pairing.json")
    if not raw:
        return None
    try:
        return Pairing(**raw)
    except TypeError:
        return None


def save_pairing(pairing: Pairing) -> None:
    _write("pairing.json", asdict(pairing))


def clear_pairing() -> None:
    (data_dir() / "pairing.json").unlink(missing_ok=True)
