import os
import stat
import sys

import keyring
import pytest
from keyring.errors import NoKeyringError

from xaas_browser import credentials


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XAAS_BROWSER_HOME", str(tmp_path))
    return tmp_path


def test_without_a_keyring_the_token_is_kept_in_a_file_only_its_user_reads(home, monkeypatch):
    def none(*args):
        raise NoKeyringError("No recommended backend was available.")

    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(keyring, name, none)
    credentials.save_token("xb_secret")
    assert credentials.load_token() == "xb_secret"
    path = credentials.token_file()
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    credentials.clear_token()
    assert credentials.load_token() is None and not path.exists()


def test_with_a_keyring_no_file_is_left(home, monkeypatch):
    kept = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, account: kept.get((service, account)))
    monkeypatch.setattr(keyring, "set_password", lambda service, account, token: kept.__setitem__((service, account), token))
    monkeypatch.setattr(keyring, "delete_password", lambda service, account: kept.pop((service, account)))
    credentials.token_file().write_text("xb_old", encoding="utf-8")
    credentials.save_token("xb_new")
    assert credentials.load_token() == "xb_new" and not credentials.token_file().exists()
    credentials.clear_token()
    assert credentials.load_token() is None
