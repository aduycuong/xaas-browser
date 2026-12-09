"""The device token, kept by the OS (Windows Credential Manager, macOS Keychain, Secret Service on Linux).

A Linux computer without a keyring service (a server, a desktop without GNOME Keyring or KWallet) keeps it instead in
a file only its user can read: `<data dir>/device-token` (mode 600).
"""

from __future__ import annotations

import contextlib
import logging
import os
from pathlib import Path

import keyring

from xaas_browser.config import data_dir

logger = logging.getLogger(__name__)

SERVICE = "xaas-browser"
ACCOUNT = "device-token"


def token_file() -> Path:
    return data_dir() / "device-token"


def load_token() -> str | None:
    try:
        token = keyring.get_password(SERVICE, ACCOUNT)
    except Exception:  # no keyring service, or it refused
        token = None
    if token:
        return token
    with contextlib.suppress(OSError):
        return token_file().read_text(encoding="utf-8").strip() or None
    return None


def save_token(token: str) -> None:
    try:
        keyring.set_password(SERVICE, ACCOUNT, token)
    except Exception as error:
        logger.warning("No keyring to keep the device token (%s): keeping it in %s", error, token_file())
        _write_private(token_file(), token)
        return
    # The keyring has it now: an older file copy goes.
    with contextlib.suppress(OSError):
        token_file().unlink()


def clear_token() -> None:
    with contextlib.suppress(Exception):  # nothing kept there, or no keyring service
        keyring.delete_password(SERVICE, ACCOUNT)
    with contextlib.suppress(OSError):
        token_file().unlink()


def _write_private(path: Path, text: str) -> None:
    """Writes the file readable and writable by its owner only (0600), from its creation."""
    with contextlib.suppress(OSError):
        path.unlink()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)
