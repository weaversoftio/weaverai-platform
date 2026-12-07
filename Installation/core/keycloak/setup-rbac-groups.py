#!/usr/bin/env python3
"""Idempotent Keycloak RBAC for the WeaverAI weaverai realm.

Creates a simple group → role model so admins grant access by joining a user
to a group (no hand-assigning client roles).

Usage (from a host that can reach Keycloak Admin API):

  export KEYCLOAK_URL=http://keycloak.platform.svc.cluster.local
  export KEYCLOAK_ADMIN_USER=admin
  export KEYCLOAK_ADMIN_PASSWORD=...
  python3 setup-rbac-groups.py

Or with public URL:

  KEYCLOAK_URL=https://auth.platform.example.com ...

PLATFORM_DOMAIN (default platform.example.com) is the base domain used for the
redirect URIs of clients this script creates when they are missing.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

REALM = os.environ.get("KEYCLOAK_REALM", "weaverai")
KEYCLOAK_URL = os.environ.get("KEYCLOAK_URL", "http://keycloak.platform.svc.cluster.local").rstrip("/")
ADMIN_USER = os.environ.get("KEYCLOAK_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("KEYCLOAK_ADMIN_PASSWORD", "")
PLATFORM_DOMAIN = os.environ.get("PLATFORM_DOMAIN", "platform.example.com").strip(".")

# Apps that already (or soon) use OIDC against this realm.
# client_id=None means "group only" (no dedicated OIDC client yet).
APPS: list[dict[str, Any]] = [
    {
        "key": "platform",
        "client_id": "platform",
        "admin_group": "platform-admins",
        "viewer_group": "platform-viewers",
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["weaverai-admin"],
        "viewer_realm_roles": ["weaverai-viewer"],
        "notes": "WeaverAI Platform UI/API — enforced via resource_access.platform.roles",
    },
    {
        "key": "openwebui",
        # Live installs often register client id "open-webui"; newer pipelines use
        # "weaverai-open-webui". Prefer the one that exists.
        "client_id": "open-webui",
        "client_id_aliases": ["weaverai-open-webui"],
        "admin_group": "openwebui-admins",
        "viewer_group": "openwebui-users",  # keep existing ops name
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["weaverai-admin"],
        "viewer_realm_roles": ["weaverai-viewer"],
        "notes": "Open WebUI — OAUTH_ADMIN_ROLES / OAUTH_ALLOWED_ROLES read claim 'roles'",
    },
    {
        "key": "litellm",
        "client_id": "litellm",
        "admin_group": "litellm-admins",
        "viewer_group": "litellm-users",
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["litellm-admin"],
        "viewer_realm_roles": ["litellm-viewer"],
        "notes": "LiteLLM Admin UI SSO — login today; roles reserved for future gating",
    },
    {
        "key": "headlamp",
        "client_id": "headlamp",
        "client_id_aliases": ["weaverai-headlamp"],
        "admin_group": "headlamp-admins",
        "viewer_group": "headlamp-users",
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["headlamp-admin"],
        "viewer_realm_roles": ["headlamp-viewer"],
        "notes": "Headlamp OIDC login — cluster RBAC still via kube SA",
    },
    {
        "key": "coworker",
        "client_id": "coworker",
        "admin_group": "coworker-admins",
        "viewer_group": "coworker-users",
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["coworker-admin"],
        "viewer_realm_roles": ["coworker-viewer"],
        "create_client_if_missing": True,
        "redirect_uris": [
            f"https://coworker.{PLATFORM_DOMAIN}/*",
            f"http://coworker.{PLATFORM_DOMAIN}/*",
        ],
        "notes": "CoWorker — client + groups ready; enable app-side OIDC when available",
    },
    {
        "key": "vaultwarden",
        "client_id": "vaultwarden",
        "admin_group": "vaultwarden-admins",
        "viewer_group": "vaultwarden-users",
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["vaultwarden-admin"],
        "viewer_realm_roles": ["vaultwarden-viewer"],
        "create_client_if_missing": True,
        "redirect_uris": [
            f"https://vaultwarden.{PLATFORM_DOMAIN}/*",
            f"http://vaultwarden.{PLATFORM_DOMAIN}/*",
        ],
        "notes": "Vaultwarden OIDC — groups/roles ready for SSO",
    },
    {
        "key": "langfuse",
        "client_id": "langfuse",
        "admin_group": "langfuse-admins",
        "viewer_group": "langfuse-users",
        "admin_client_roles": ["admin"],
        "viewer_client_roles": ["viewer"],
        "admin_realm_roles": ["langfuse-admin"],
        "viewer_realm_roles": ["langfuse-viewer"],
        "create_client_if_missing": True,
        "redirect_uris": [
            f"https://langfuse.{PLATFORM_DOMAIN}/api/auth/callback/keycloak",
            f"http://langfuse.{PLATFORM_DOMAIN}/api/auth/callback/keycloak",
        ],
        "notes": "Langfuse — client ready for NextAuth Keycloak provider",
    },
]

# Convenience umbrella groups: one join grants every app's matching level.
UMBRELLA = {
    "weaverai-admins": "admin",
    "weaverai-viewers": "viewer",
}


class KeycloakAdmin:
    def __init__(self, base: str, user: str, password: str) -> None:
        self.base = base.rstrip("/")
        self.user = user
        self.password = password
        self.token = self._token()

    def _token(self) -> str:
        data = urllib.parse.urlencode(
            {
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": self.user,
                "password": self.password,
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.base}/realms/master/protocol/openid-connect/token",
            data=data,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)["access_token"]

    def _req(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        ok: tuple[int, ...] = (200, 201, 204),
    ) -> Any:
        data = None
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            f"{self.base}{path}", data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                if not raw:
                    return None
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code in ok:
                raw = exc.read()
                return json.loads(raw) if raw else None
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"{method} {path} -> {exc.code}: {detail}") from exc

    def ensure_realm_role(self, name: str, description: str = "") -> dict:
        roles = self._req("GET", f"/admin/realms/{REALM}/roles") or []
        for role in roles:
            if role["name"] == name:
                return role
        self._req(
            "POST",
            f"/admin/realms/{REALM}/roles",
            {"name": name, "description": description},
            ok=(201, 204, 409),
        )
        return self._req("GET", f"/admin/realms/{REALM}/roles/{urllib.parse.quote(name)}")

    def get_client(self, client_id: str) -> Optional[dict]:
        found = (
            self._req("GET", f"/admin/realms/{REALM}/clients?clientId={urllib.parse.quote(client_id)}")
            or []
        )
        return found[0] if found else None

    def resolve_client(self, primary: str, aliases: Optional[list[str]] = None) -> Optional[dict]:
        for client_id in [primary, *(aliases or [])]:
            found = self.get_client(client_id)
            if found:
                if client_id != primary:
                    print(f"  ~ using existing client id {client_id!r} (preferred {primary!r} missing)")
                return found
        return None

    def ensure_client(
        self,
        client_id: str,
        *,
        redirect_uris: Optional[list[str]] = None,
        create_if_missing: bool = False,
        aliases: Optional[list[str]] = None,
    ) -> Optional[dict]:
        existing = self.resolve_client(client_id, aliases)
        if existing:
            return existing
        if not create_if_missing:
            print(f"  ! client {client_id} missing — skip (not creating)")
            return None
        payload = {
            "clientId": client_id,
            "enabled": True,
            "protocol": "openid-connect",
            "publicClient": False,
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": False,
            "redirectUris": redirect_uris or ["*"],
            "webOrigins": ["*"],
            "attributes": {"pkce.code.challenge.method": "S256"},
        }
        self._req("POST", f"/admin/realms/{REALM}/clients", payload, ok=(201, 204, 409))
        client = self.get_client(client_id)
        print(f"  + created client {client_id}")
        return client

    def ensure_client_role(self, client_uuid: str, role_name: str) -> dict:
        try:
            return self._req(
                "GET",
                f"/admin/realms/{REALM}/clients/{client_uuid}/roles/{urllib.parse.quote(role_name)}",
            )
        except RuntimeError:
            self._req(
                "POST",
                f"/admin/realms/{REALM}/clients/{client_uuid}/roles",
                {"name": role_name},
                ok=(201, 204, 409),
            )
            return self._req(
                "GET",
                f"/admin/realms/{REALM}/clients/{client_uuid}/roles/{urllib.parse.quote(role_name)}",
            )

    def ensure_group(self, name: str) -> dict:
        groups = self._req("GET", f"/admin/realms/{REALM}/groups?search={urllib.parse.quote(name)}&exact=true") or []
        for group in groups:
            if group.get("name") == name:
                # search may return shallow; fetch full
                return self._req("GET", f"/admin/realms/{REALM}/groups/{group['id']}")
        self._req(
            "POST",
            f"/admin/realms/{REALM}/groups",
            {"name": name},
            ok=(201, 204, 409),
        )
        groups = self._req("GET", f"/admin/realms/{REALM}/groups?search={urllib.parse.quote(name)}&exact=true") or []
        for group in groups:
            if group.get("name") == name:
                return self._req("GET", f"/admin/realms/{REALM}/groups/{group['id']}")
        raise RuntimeError(f"failed to create group {name}")

    def map_realm_roles(self, group_id: str, roles: list[dict]) -> None:
        if not roles:
            return
        self._req(
            "POST",
            f"/admin/realms/{REALM}/groups/{group_id}/role-mappings/realm",
            [{"id": r["id"], "name": r["name"]} for r in roles],
            ok=(204, 200),
        )

    def map_client_roles(self, group_id: str, client_uuid: str, roles: list[dict]) -> None:
        if not roles:
            return
        self._req(
            "POST",
            f"/admin/realms/{REALM}/groups/{group_id}/role-mappings/clients/{client_uuid}",
            [{"id": r["id"], "name": r["name"]} for r in roles],
            ok=(204, 200),
        )

    def ensure_realm_roles_mapper(self, client_uuid: str, claim_name: str = "roles") -> None:
        """Put realm roles into access/id token under claim_name (Open WebUI needs this)."""
        mappers = (
            self._req(
                "GET",
                f"/admin/realms/{REALM}/clients/{client_uuid}/protocol-mappers/models",
            )
            or []
        )
        for mapper in mappers:
            if mapper.get("name") == "weaverai-realm-roles":
                return
        self._req(
            "POST",
            f"/admin/realms/{REALM}/clients/{client_uuid}/protocol-mappers/models",
            {
                "name": "weaverai-realm-roles",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-usermodel-realm-role-mapper",
                "consentRequired": False,
                "config": {
                    "claim.name": claim_name,
                    "jsonType.label": "String",
                    "multivalued": "true",
                    "id.token.claim": "true",
                    "access.token.claim": "true",
                    "userinfo.token.claim": "true",
                },
            },
            ok=(201, 204, 409),
        )
        print(f"  + protocol mapper weaverai-realm-roles on client {client_uuid[:8]}…")


def main() -> int:
    if not ADMIN_PASSWORD:
        print("KEYCLOAK_ADMIN_PASSWORD is required", file=sys.stderr)
        return 2

    print(f"Keycloak RBAC setup -> {KEYCLOAK_URL} realm={REALM}")
    kc = KeycloakAdmin(KEYCLOAK_URL, ADMIN_USER, ADMIN_PASSWORD)

    # Shared realm roles used by Open WebUI + platform SSO vocabulary.
    shared_realm = {
        "weaverai-admin": kc.ensure_realm_role(
            "weaverai-admin", "Full admin across WeaverAI SSO apps that honor this role"
        ),
        "weaverai-viewer": kc.ensure_realm_role(
            "weaverai-viewer", "Read/use access across WeaverAI SSO apps that honor this role"
        ),
    }
    print("+ realm roles: weaverai-admin, weaverai-viewer")

    group_ids: dict[str, str] = {}
    resolved_clients: dict[str, str] = {}  # app key -> actual clientId used

    for app in APPS:
        print(f"\n== {app['key']} ==")
        client = kc.ensure_client(
            app["client_id"],
            redirect_uris=app.get("redirect_uris"),
            create_if_missing=bool(app.get("create_client_if_missing")),
            aliases=app.get("client_id_aliases"),
        )

        client_uuid = client["id"] if client else None
        if client:
            resolved_clients[app["key"]] = client["clientId"]
        client_roles: dict[str, dict] = {}
        if client_uuid:
            for role_name in sorted(
                set(app.get("admin_client_roles", []) + app.get("viewer_client_roles", []))
            ):
                client_roles[role_name] = kc.ensure_client_role(client_uuid, role_name)
            if app["key"] == "openwebui":
                kc.ensure_realm_roles_mapper(client_uuid, "roles")

        realm_roles: dict[str, dict] = {}
        for role_name in sorted(
            set(app.get("admin_realm_roles", []) + app.get("viewer_realm_roles", []))
        ):
            if role_name in shared_realm:
                realm_roles[role_name] = shared_realm[role_name]
            else:
                realm_roles[role_name] = kc.ensure_realm_role(role_name)

        for level, gname, croles, rroles in (
            (
                "admin",
                app["admin_group"],
                app.get("admin_client_roles", []),
                app.get("admin_realm_roles", []),
            ),
            (
                "viewer",
                app["viewer_group"],
                app.get("viewer_client_roles", []),
                app.get("viewer_realm_roles", []),
            ),
        ):
            group = kc.ensure_group(gname)
            group_ids[gname] = group["id"]
            kc.map_realm_roles(group["id"], [realm_roles[r] for r in rroles if r in realm_roles])
            if client_uuid:
                kc.map_client_roles(
                    group["id"],
                    client_uuid,
                    [client_roles[r] for r in croles if r in client_roles],
                )
            print(f"  + group {gname} → client={croles} realm={rroles}")

    # Umbrella groups: map every app's roles for that level.
    print("\n== umbrella groups ==")
    for uname, level in UMBRELLA.items():
        group = kc.ensure_group(uname)
        group_ids[uname] = group["id"]
        realm_names: set[str] = set()
        client_maps: dict[str, set[str]] = {}  # resolved clientId -> roles
        for app in APPS:
            resolved = resolved_clients.get(app["key"])
            if level == "admin":
                realm_names.update(app.get("admin_realm_roles", []))
                if resolved:
                    for r in app.get("admin_client_roles", []):
                        client_maps.setdefault(resolved, set()).add(r)
            else:
                realm_names.update(app.get("viewer_realm_roles", []))
                if resolved:
                    for r in app.get("viewer_client_roles", []):
                        client_maps.setdefault(resolved, set()).add(r)

        realm_objs = []
        for name in sorted(realm_names):
            if name in shared_realm:
                realm_objs.append(shared_realm[name])
            else:
                realm_objs.append(kc.ensure_realm_role(name))
        kc.map_realm_roles(group["id"], realm_objs)

        for client_id, roles in client_maps.items():
            client = kc.get_client(client_id)
            if not client:
                continue
            role_objs = [kc.ensure_client_role(client["id"], r) for r in sorted(roles)]
            kc.map_client_roles(group["id"], client["id"], role_objs)
        print(f"  + group {uname} ({level}) covers {len(realm_names)} realm + {len(client_maps)} clients")

    print("\nDone. Groups:")
    for name in sorted(group_ids):
        print(f"  - {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
