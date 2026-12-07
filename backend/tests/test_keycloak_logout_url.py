from app.services import auth_service


def test_logout_url_with_hint_redirect_and_client():
    url = auth_service.build_keycloak_logout_url(
        id_token_hint="a.b.c",
        post_logout_redirect="https://x.example/",
        client_id="platform",
    )
    assert url.startswith(f"{auth_service.KEYCLOAK_ISSUER_URL}/protocol/openid-connect/logout?")
    assert "id_token_hint=a.b.c" in url
    assert "post_logout_redirect_uri=https%3A%2F%2Fx.example%2F" in url
    assert "client_id=platform" in url


def test_logout_url_without_args_is_bare():
    assert auth_service.build_keycloak_logout_url().endswith("/protocol/openid-connect/logout")
