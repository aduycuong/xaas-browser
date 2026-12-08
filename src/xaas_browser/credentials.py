"""The device token, kept by the OS (Windows Credential Manager, macOS Keychain, Secret Service)."""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "xaas-browser"
ACCOUNT = "device-token"


def load_token() -> str | None:
    try:
        return keyring.get_password(SERVICE, ACCOUNT)
    except KeyringError:
        return None


def save_token(token: str) -> None:
    keyring.set_password(SERVICE, ACCOUNT, token)


def clear_token() -> None:
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
    except (PasswordDeleteError, KeyringError):
        pass
