---
name: keycloak-user-permissions
description: >-
  Grant or revoke WeaverAI SSO app access by adding/removing Keycloak weaverai-realm
  group membership. Use when asked to give a user platform/Open WebUI/LiteLLM/Headlamp/
  CoWorker/Vaultwarden/Langfuse admin or viewer access, or to explain how Keycloak
  groups map to permissions.
license: Apache-2.0
metadata:
  version: 0.1.0
---

# Keycloak user permissions (weaverai realm)

Access is **group membership only**. Do not hand-assign client roles for routine grants.

Groups and role mappings are created by `Installation/core/keycloak/setup-rbac-groups.py`.

## Console

- URL: `https://auth.platform.example.com` (or `https://auth.<domain>`)
- Sign in as Keycloak **admin** (master realm), then switch to realm **`weaverai`**.

## Groups cheat-sheet

| Goal | Group |
|------|-------|
| Admin everything SSO-aware | `weaverai-admins` |
| Viewer everything SSO-aware | `weaverai-viewers` |
| Platform admin | `platform-admins` |
| Platform viewer | `platform-viewers` |
| Open WebUI admin | `openwebui-admins` |
| Open WebUI user | `openwebui-users` |
| LiteLLM admin / user | `litellm-admins` / `litellm-users` |
| Headlamp admin / user | `headlamp-admins` / `headlamp-users` |
| CoWorker admin / user | `coworker-admins` / `coworker-users` |
| Vaultwarden admin / user | `vaultwarden-admins` / `vaultwarden-users` |
| Langfuse admin / user | `langfuse-admins` / `langfuse-users` |

## Procedure (always)

1. Realm dropdown → **`weaverai`** (never create end users in `master`).
2. **Users** → find by username/email (or have them attempt SSO once so federation imports them).
3. **Groups** → **Join group** → pick from the table → **Join**.
4. Tell them the app URL; they use **Sign in with SSO**.

To revoke: leave the group(s).

## What the platform enforces

- WeaverAI Platform reads **`resource_access.platform.roles`**: `admin` or `viewer`.
- Open WebUI reads claim **`roles`**: `weaverai-admin` / `weaverai-viewer`.
- Groups above already map to those roles (re-apply with `Installation/core/keycloak/setup-rbac-groups.py` if missing).

## Agent / MCP notes

- Prefer documenting the group join for a human admin, or driving Keycloak Admin API with the master admin password from Secret `platform/keycloak` (`admin-password`) — **not** the `platform-admin-svc` client unless it has realm-management roles.
- Do not create local Keycloak passwords for federated users.
- Do not put humans on client `platform-admin-svc`.
- Re-run setup script is idempotent and safe.

## Re-apply RBAC model

```bash
export KEYCLOAK_URL=http://keycloak.platform.svc.cluster.local
export KEYCLOAK_ADMIN_USER=admin
export KEYCLOAK_ADMIN_PASSWORD='…'
export KEYCLOAK_REALM=weaverai
python3 Installation/core/keycloak/setup-rbac-groups.py
```
