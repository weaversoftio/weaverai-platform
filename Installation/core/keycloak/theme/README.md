# `weaversoft` Keycloak login theme

Dark, enterprise-style login for the `weaverai` realm (login, password, Google SSO button,
OTP, reset password, error, required-action pages). Design tokens mirror
`frontend/src/styles/tokens.css`; the logo is the existing `frontend/src/assets/logo-white.png`
(WAIP / WeaverAI Platform) with a "by Weaversoft" text line — the repo has no separate
Weaversoft corporate logo.

**Implementation:** pure CSS on top of `keycloak.v2` (PatternFly 5). No FreeMarker overrides,
so the stock templates, password-visibility toggle, validation messages and IdP buttons keep
working and follow Keycloak upgrades. Verified on Keycloak 26.3.3 (the version this repo pins,
`bitnamilegacy/keycloak:26.3.3-debian-12-r0`).

```
theme/
  weaversoft/login/theme.properties            parent=keycloak.v2, always-dark
  weaversoft/login/resources/css/weaversoft.css
  weaversoft/login/resources/img/logo-white.png
  values-theme.yaml                             Helm overlay (volume + mount)
  install-theme.sh                              render | apply | rollback
```

## Deploy (Kubernetes)

The theme is shipped as a ConfigMap (`keycloak-theme-weaversoft`) mounted at
`/opt/bitnami/keycloak/themes/weaversoft`. Nothing is pulled from the network and no image
needs building; `create-keycloak-bundle.sh` already copies this folder into the Keycloak bundle.

```bash
cd Installation/core/keycloak/theme
./install-theme.sh render                 # inspect the ConfigMap, no cluster access
./install-theme.sh apply                  # dry-run: prints the commands
CONFIRM=yes ./install-theme.sh apply      # ConfigMap + helm upgrade --reuse-values (rolls the Keycloak pod)
```

Mounting the theme changes nothing for users: the realm keeps its current login theme.

### Activate (explicit, separate step)

Admin console → realm `weaverai` → **Realm settings → Themes → Login theme → `weaversoft`** → Save.
Takes effect immediately, no restart. Verify at
`https://<auth-host>/realms/weaverai/account` in a private window before telling users.
(Other realm clients such as Open WebUI, LiteLLM, Gitea share this realm and pick it up too.)

### Update the theme later

Edit the files, re-run `CONFIRM=yes ./install-theme.sh apply`. The content checksum is stamped
on the pod, so Keycloak restarts and drops its theme cache.

## Rollback

1. Realm settings → Themes → Login theme → back to `keycloak.v2` (previous value; instant).
2. Optional cleanup: `CONFIRM=yes ./install-theme.sh rollback` removes the mount and ConfigMap.

If the mount disappears while the realm still points at `weaversoft`, Keycloak falls back to the
default theme (logged warning) — login keeps working.

## Local test

```bash
docker run -d --name kc-theme-test -p 18081:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=local-only \
  -v "$PWD/weaversoft":/opt/keycloak/themes/weaversoft:ro \
  quay.io/keycloak/keycloak:26.3.3 start-dev \
  --spi-theme--static-max-age=-1 --spi-theme--cache-themes=false --spi-theme--cache-templates=false
```

Open http://localhost:18081/admin, set the `master` realm's login theme to `weaversoft`, then sign out to see it.

## Known limitations

- Google button is the stock Keycloak IdP button, restyled; it only appears when an IdP with
  alias `google` (or any IdP) exists in the realm.
- Language: English strings only (stock Keycloak messages); the platform's Hebrew/RTL is not
  themed here. Keycloak's own RTL support still applies if the realm enables Hebrew.
- Pages for flows not exercised in testing (WebAuthn/passkeys, terms, account linking) inherit
  the styling through shared PatternFly classes but were not screenshot-reviewed.
- Inter is used if installed locally, else the system UI font (no web-font fetch, so nothing is loaded from the internet).
- Tested in Chromium only; no Firefox/Safari run yet.
