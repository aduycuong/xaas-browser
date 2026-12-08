import pytest

from xaas_browser.pairing import PairingCodeError, normalize_code, parse_pairing


def test_parses_code_and_host():
    code = parse_pairing("K7P2-9QXM@xaas.example.com")
    assert code.code == "K7P29QXM"
    assert code.base_url == "https://xaas.example.com"
    assert code.raw == "K7P2-9QXM@xaas.example.com"


def test_localhost_uses_http_and_keeps_port():
    assert parse_pairing(" k7p2 9qxm@localhost:3000 ").base_url == "http://localhost:3000"


def test_forgives_look_alikes():
    assert normalize_code("K7PO-9QXL") == "K7P09QX1"


@pytest.mark.parametrize("text", ["K7P2-9QXM", "K7P2-9QX@host", "K7P2-9QXM@", "K7P2-9QXM@bad host/x"])
def test_rejects_bad_codes(text):
    with pytest.raises(PairingCodeError):
        parse_pairing(text)
