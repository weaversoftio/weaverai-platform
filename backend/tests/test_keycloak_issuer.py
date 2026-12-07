import jwt
import pytest

from app.services import auth_service


def test_validate_keycloak_token_accepts_internal_issuer(monkeypatch):
    monkeypatch.setattr(auth_service, "KEYCLOAK_ISSUER_URL", "https://auth.example.com/realms/weaverai")
    monkeypatch.setattr(
        auth_service,
        "KEYCLOAK_INTERNAL_ISSUER_URL",
        "http://keycloak.platform.svc.cluster.local/realms/weaverai",
    )
    monkeypatch.setattr(auth_service, "KEYCLOAK_CLIENT_ID", "platform")

    class FakeKey:
        key = "secret"

    class FakeClient:
        def get_signing_key_from_jwt(self, _token):
            return FakeKey()

    monkeypatch.setattr(auth_service, "_get_jwks_client", lambda: FakeClient())

    def fake_decode(_token, _key, algorithms, options):
        assert options["verify_iss"] is False
        return {
            "iss": "http://keycloak.platform.svc.cluster.local/realms/weaverai",
            "azp": "platform",
        }

    monkeypatch.setattr(jwt, "decode", fake_decode)

    claims = auth_service.validate_keycloak_token("token")
    assert claims["azp"] == "platform"


def test_validate_keycloak_token_accepts_https_token_with_http_configured_issuer(monkeypatch):
    monkeypatch.setattr(auth_service, "KEYCLOAK_ISSUER_URL", "http://auth.example.com/realms/weaverai")
    monkeypatch.setattr(auth_service, "KEYCLOAK_INTERNAL_ISSUER_URL", "")
    monkeypatch.setattr(auth_service, "KEYCLOAK_CLIENT_ID", "platform")

    class FakeKey:
        key = "secret"

    class FakeClient:
        def get_signing_key_from_jwt(self, _token):
            return FakeKey()

    monkeypatch.setattr(auth_service, "_get_jwks_client", lambda: FakeClient())
    monkeypatch.setattr(
        jwt,
        "decode",
        lambda *_args, **_kwargs: {
            "iss": "https://auth.example.com/realms/weaverai",
            "azp": "platform",
        },
    )

    claims = auth_service.validate_keycloak_token("token")
    assert claims["iss"].startswith("https://")


def test_validate_keycloak_token_rejects_unknown_issuer(monkeypatch):
    monkeypatch.setattr(auth_service, "KEYCLOAK_ISSUER_URL", "https://auth.example.com/realms/weaverai")
    monkeypatch.setattr(
        auth_service,
        "KEYCLOAK_INTERNAL_ISSUER_URL",
        "http://keycloak.platform.svc.cluster.local/realms/weaverai",
    )
    monkeypatch.setattr(auth_service, "KEYCLOAK_CLIENT_ID", "platform")

    class FakeKey:
        key = "secret"

    class FakeClient:
        def get_signing_key_from_jwt(self, _token):
            return FakeKey()

    monkeypatch.setattr(auth_service, "_get_jwks_client", lambda: FakeClient())
    monkeypatch.setattr(
        jwt,
        "decode",
        lambda *_args, **_kwargs: {"iss": "https://evil.example.com/realms/weaverai", "azp": "platform"},
    )

    with pytest.raises(jwt.InvalidIssuerError):
        auth_service.validate_keycloak_token("token")
