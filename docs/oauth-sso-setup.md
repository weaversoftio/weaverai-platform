# WeaverAI Platform – OAuth / SSO Setup for catalog apps

How catalog applications (Open WebUI, LiteLLM, Langfuse, Gitea, ...) authenticate against the platform's Keycloak. For the platform's own login see [architecture/auth-and-rbac.md](architecture/auth-and-rbac.md). Hostnames below use `platform.example.com` as a placeholder — substitute your own domain.

> **Granting users access:** join them to a Keycloak **`weaverai`** group — see the bundled [`keycloak-user-permissions` skill](../Installation/apps/_shared/skills/keycloak-user-permissions/SKILL.md) (groups are created by `Installation/core/keycloak/setup-rbac-groups.py`). Do not hand-assign client roles for routine access.

---

## Keycloak Realm

All OIDC clients live in the **`weaverai`** realm, e.g. at `https://auth.platform.example.com`.

Discovery endpoint:
```
https://auth.platform.example.com/realms/weaverai/.well-known/openid-configuration
```

---

## Clients

| Client | Redirect URI |
|--------|-------------|
| `open-webui` | `https://openwebui.platform.example.com/oauth/oidc/callback` |
| `litellm` | `https://litellm.platform.example.com/sso/callback` |
| `langfuse` | `https://langfuse.platform.example.com/api/auth/callback/keycloak` |
| `gitea` | `https://gitea.platform.example.com/user/oauth2/keycloak/callback` |

---

## Gitea

The `gitea` catalog install registers a Keycloak client automatically (`keycloak_register_client` in `Installation/apps/code/gitea/pipeline.yaml`), disables local self-registration, and enables OAuth2 auto-registration on first SSO login.

**Helm / app.ini (via chart values):**

- `gitea.config.service.DISABLE_REGISTRATION=true`
- `gitea.config.oauth2_client.ENABLE_AUTO_REGISTRATION=true`
- OAuth source name **`keycloak`** → callback path `/user/oauth2/keycloak/callback`

**Install variables (when Keycloak is enabled on the cluster):**

- `KEYCLOAK_AUTH_HOSTNAME` — e.g. `auth.platform.example.com`
- `KEYCLOAK_REALM` — default `weaverai`
- `GATEWAY_LB_IP` — Gateway VIP for `global.hostAliases` (auto-detected from the cluster Gateway when empty)

**CI / dev-mcp:** Gitea Actions and `dev-mcp` still use **Gitea admin API tokens** and repo secrets (`WAIP_TOKEN`, `REGISTRY_*`) minted at `project_create` time — not the user’s Keycloak password. After SSO login, users create a **Gitea personal access token** for git HTTPS; CI continues to use the repo secrets dev-mcp provisioned.

---

## OpenWebUI

Uses an `open-webui` Keycloak client. The catalog install wires these variables when the OIDC install fields are filled in — see [`Installation/apps/chat/open-webui/README.md`](../Installation/apps/chat/open-webui/README.md).

**Env vars (StatefulSet):**
```
OAUTH_CLIENT_ID=open-webui
OAUTH_CLIENT_SECRET=<secret>
OPENID_PROVIDER_URL=https://auth.platform.example.com/realms/weaverai/.well-known/openid-configuration
OAUTH_SCOPES=openid email profile
ENABLE_OAUTH_SIGNUP=true
```

**hostAliases** – required so the pod can resolve the external Keycloak hostname:
```yaml
hostAliases:
  - ip: "<keycloak-cluster-ip>"
    hostnames:
      - auth.platform.example.com
```

**Known gotchas:**
- `OPENID_PROVIDER_URL` must point to the full `/.well-known/openid-configuration` path (authlib requirement); pointing to the issuer root causes discovery failure.
- `ENABLE_OAUTH_SIGNUP=true` must be set or SSO-created accounts are rejected.
- After first SSO login, manually promote the account to admin in the OpenWebUI DB or admin UI.

---

## LiteLLM

`litellm` client in the `weaverai` realm. The `Installation/apps/gateway/litellm` pipeline registers it automatically with the `keycloak_register_client` install step and applies the env vars below in the `exec_command` step right after — no manual client creation or `kubectl set env` is needed. Set `KEYCLOAK_AUTH_HOSTNAME` empty at install time to skip SSO and keep master-key-only login.

**Env vars (Deployment):**
```
GENERIC_CLIENT_ID=litellm
GENERIC_CLIENT_SECRET=<secret>
GENERIC_AUTHORIZATION_ENDPOINT=https://auth.platform.example.com/realms/weaverai/protocol/openid-connect/auth
GENERIC_TOKEN_ENDPOINT=https://auth.platform.example.com/realms/weaverai/protocol/openid-connect/token
GENERIC_USERINFO_ENDPOINT=https://auth.platform.example.com/realms/weaverai/protocol/openid-connect/userinfo
```

**ConfigMap (`config.yaml`) – required:**
```yaml
general_settings:
  control_plane_url: https://litellm.platform.example.com
```

**Known gotchas:**
- Without `control_plane_url` in `general_settings`, LiteLLM rejects the SSO `return_to` parameter validation and login fails.

---

## Langfuse

A `langfuse` client in the `weaverai` realm, using Langfuse's native NextAuth.js Keycloak provider.

**Env vars (Deployment):**
```
AUTH_KEYCLOAK_CLIENT_ID=langfuse
AUTH_KEYCLOAK_CLIENT_SECRET=<secret>
AUTH_KEYCLOAK_ISSUER=https://auth.platform.example.com/realms/weaverai
NEXTAUTH_URL=https://langfuse.platform.example.com
```

Enable account linking:
```
AUTH_KEYCLOAK_ALLOW_DANGEROUS_EMAIL_ACCOUNT_LINKING=true
```

---

## n8n & Flowise – not wired (oauth2-proxy option)

The catalog does not configure SSO for these two apps. Both gate SSO behind enterprise licenses:
- n8n (v2.4.4): SAML only, under `sso.ee`
- Flowise (v3.0.3): passport-based providers under `enterprise/sso`

**Option:** deploy `oauth2-proxy` as a reverse proxy in front of each service.

| Service | Upstream URL | oauth2-proxy callback |
|---------|-------------|----------------------|
| n8n | `http://n8n:5678` | `https://n8n.platform.example.com/oauth2/callback` |
| Flowise | `http://flowise:3000` | `https://flowise.platform.example.com/oauth2/callback` |

oauth2-proxy config (per service):
```
--provider=oidc
--oidc-issuer-url=https://auth.platform.example.com/realms/weaverai
--client-id=<service>-proxy
--client-secret=<secret>
--cookie-secret=<32-byte-random>
--email-domain=example.com
--upstream=http://<service>:<port>
```

This is not part of the catalog; deploy and maintain `oauth2-proxy` yourself if you need it.

---

## Admin Password Reset (OpenWebUI)

If the admin password is lost, reset it directly in the SQLite DB inside the running pod:

```bash
kubectl exec -it <openwebui-pod> -- /bin/sh
# find the DB
find / -name "webui.db" 2>/dev/null
# generate a bcrypt hash for the new password
python3 -c "import bcrypt; print(bcrypt.hashpw(b'newpassword', bcrypt.gensalt()).decode())"
# update the DB
sqlite3 /app/backend/data/webui.db \
  "UPDATE user SET password='<hash>' WHERE email='admin@example.com';"
```
