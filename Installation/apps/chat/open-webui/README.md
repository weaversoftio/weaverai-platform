# Open WebUI (catalog component)

| Item | Version |
|------|---------|
| App image | `ghcr.io/open-webui/open-webui:0.9.5` |
| Helm chart | `open-webui` **14.6.0** (`chart-14.6.0.tgz`) |

## Prepare chart (online)

```bash
cd Installation/apps/chat/open-webui
./fetch-charts.sh
```

## Bundled image

For registry-based installs (Zot or your own registry), `Installation/prepare-apps-images.sh` mirrors the image into `image.tar` with tag `weaverai-registry.local/open-webui/open-webui:0.9.5`; `create-apps-bundle.sh` and `create-zot-bundle.sh --with-apps` ship it.

## Install variables

| Variable | Required | Purpose |
|----------|----------|---------|
| `HTTPROUTE_HOSTNAME` | yes | Public host (often auto-generated from Gateway + domain suffix) |
| `GATEWAY_SCHEME` | yes | `https` or `http` — sets `WEBUI_URL` |
| `WEBUI_SECRET_KEY` | no | Random secret for sessions (`openssl rand -hex 32`) |
| `GATEWAY_LB_IP` | no | Gateway VIP for `hostAliases` when pods cannot resolve public DNS; auto-filled from cluster when empty |

**Default (no OIDC):** leave OIDC fields empty. Open WebUI starts with the built-in login form only (`ENABLE_LOGIN_FORM=true`, `ENABLE_SIGNUP=false`).

### Optional OIDC SSO (Keycloak)

Fill all three required fields in the install dialog to enable OIDC. Partial configuration is rejected.

| Variable | Default | Required for SSO |
|----------|---------|------------------|
| `KEYCLOAK_AUTH_HOSTNAME` | empty | yes |
| `KEYCLOAK_REALM` | `weaverai` | yes |
| `OAUTH_CLIENT_ID` | `open-webui` | no (must match Keycloak client) |
| `OAUTH_CLIENT_SECRET` | empty | yes |

Discovery URL and redirect URI are composed in `values.yaml` from hostname, realm, and `HTTPROUTE_HOSTNAME`.

**Keycloak client (manual):** create a confidential OIDC client separate from the WeaverAI `platform` client. Valid redirect URI:

`{GATEWAY_SCHEME}://{HTTPROUTE_HOSTNAME}/oauth/oidc/callback`

Add the Open WebUI origin to web origins. Copy the client secret into `OAUTH_CLIENT_SECRET`.

**Do not enable PKCE** on this client (Advanced settings → Proof Key for Code Exchange → leave empty). Open WebUI 0.9.5 does not send `code_challenge` / `code_challenge_method`; if PKCE is set to S256, Keycloak returns `Missing parameter: code_challenge_method` and login fails after redirect.

## WebSockets (socket.io)

The catalog disables the bundled Redis subchart (`websocket.enabled: false`). The UI still needs Socket.IO for streaming; set `ENABLE_WEBSOCKET_SUPPORT=true` in `extraEnvVars` (default in `values.yaml`). If the browser shows `XMLHttpRequest cannot load .../ws/socket.io/ ... access control checks`, confirm the pod has `ENABLE_WEBSOCKET_SUPPORT=True` and `CORS_ALLOW_ORIGIN` matches your public URL.

## First startup

The pod may take several minutes on first boot while embedding models download. Readiness probes allow extended startup.

## Storage

First install creates a PVC using the cluster **default StorageClass** (2Gi). No storage settings are required at install time.

On **upgrade** reinstall, the platform detects the existing bound PVC (named after `RELEASE_NAME`, e.g. `open-webui`) and reuses it automatically.

## Upgrade / reinstall

- Use **upgrade** reinstall so existing data is preserved.
- Chart version must match `pipeline.yaml` `version` (e.g. `chart-14.6.0.tgz`).
