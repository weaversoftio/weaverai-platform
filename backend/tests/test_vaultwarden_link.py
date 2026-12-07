import pytest

from app.services.vaultwarden_link import resolve_vaultwarden_url as r


def test_configured_value_wins_and_is_trimmed():
    assert r("https://vault.example.io/", "weaverai.platform.other.io") == "https://vault.example.io"


@pytest.mark.parametrize("off", ["off", "NONE", "false", "disabled", "0"])
def test_configured_off_hides_the_button(off):
    assert r(off, "weaverai.platform.example.com") == ""


def test_derived_from_host():
    assert r("", "weaverai.platform.example.com") == "https://vaultwarden.platform.example.com"
    assert r(None, "weaverai.platform.example.com:443") == "https://vaultwarden.platform.example.com"
    assert r("", "WeaverAI.Platform.example.com, proxy") == "https://vaultwarden.platform.example.com"


@pytest.mark.parametrize("host", [None, "", "localhost", "localhost:5173", "example.com", "192.0.2.12", "10.0.0.1:8080"])
def test_no_guess_for_bare_hosts_and_ips(host):
    assert r("", host) == ""
