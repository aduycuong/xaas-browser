"""The pairing code XAAS shows: `XXXX-XXXX@host`. It carries both the one-time code and where XAAS is."""

from __future__ import annotations

import re
from dataclasses import dataclass

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


class PairingCodeError(ValueError):
    pass


@dataclass(frozen=True)
class PairingCode:
    #: As typed, e.g. `K7P2-9QXM@xaas.example.com`; sent as is, XAAS reads the code part.
    raw: str
    code: str
    base_url: str


def normalize_code(value: str) -> str | None:
    """The 8 characters of a code, forgiving case, spaces, dashes and look-alikes (I/L → 1, O → 0)."""
    clean = re.sub(r"[\s-]", "", value.strip().upper()).replace("I", "1").replace("L", "1").replace("O", "0")
    return clean if len(clean) == 8 and all(char in _ALPHABET for char in clean) else None


def parse_pairing(value: str) -> PairingCode:
    """Splits `CODE@host[:port]`. https, except localhost and 127.0.0.1 (a developer's XAAS)."""
    text = value.strip()
    if "@" not in text:
        raise PairingCodeError("Paste the whole code from XAAS, with the part after @ (like K7P2-9QXM@xaas.example.com).")
    code_part, host = text.rsplit("@", 1)
    code = normalize_code(code_part)
    host = host.strip().strip("/")
    if not code:
        raise PairingCodeError("The code should be 8 letters and digits, like K7P2-9QXM.")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(:\d{1,5})?", host):
        raise PairingCodeError("The part after @ should be the address of XAAS.")
    local = host.split(":")[0] in {"localhost", "127.0.0.1"}
    return PairingCode(raw=f"{code[:4]}-{code[4:]}@{host}", code=code, base_url=f"{'http' if local else 'https'}://{host}")
