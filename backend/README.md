# WeaverAI Platform — Backend

FastAPI + SQLAlchemy (SQLite) service that drives the platform: cluster
connection, component install pipelines, inference deployments, backups, and
auth. This document is the developer guide; `docs/README.md` maps the
higher-level architecture docs.

## Quick start

```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --host 0.0.0.0 --port 9000 --reload
```

## The guardrail: type-check + tests

Two commands gate every change. Run both before committing; an agent that
breaks a contract sees it here instead of at runtime.

```bash
mypy app        # static type check — config in pyproject.toml
pytest          # test suite in tests/
```

- **mypy** is tuned to PASS on the current tree (see `pyproject.toml`). It is
  intentionally lenient (`ignore_missing_imports`, no `disallow_untyped_defs`
  yet) so it stays green and useful; tighten per-module as code gets typed.
  There is no mypy plugin — ORM typing comes from the models themselves (below).
- **pytest**: ~135 tests. A handful depend on a populated catalog / live
  cluster and fail in a bare checkout; run `pytest -q` and compare against the
  known-failing set rather than expecting zero failures.

## Layout

| Path | Responsibility |
|------|----------------|
| `app/main.py` | App entry, CORS, RBAC middleware, router registration, startup hooks |
| `app/config.py` | `Settings` — the one typed source of truth for env vars |
| `app/database.py` | Engine, session, `Base`, `init_db()` (create_all + ad-hoc migrations) |
| `app/models.py` | SQLAlchemy 2.0 typed ORM models |
| `app/schemas.py` | Pydantic request/response models |
| `app/auth.py` | JWT/OIDC verification, `get_auth_config` |
| `app/api/*.py` | Routers, one module per domain |
| `app/services/*.py` | Business logic; Helm/kubectl/skopeo shell-outs |
| `tests/` | pytest suite (`conftest.py` sets an isolated temp SQLite DB) |

## Models (`app/models.py`)

Models use SQLAlchemy 2.0 **typed** declarative mapping. The annotation drives
both Python typing and column nullability:

```python
class Cluster(Base):
    __tablename__ = "clusters"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)      # NOT NULL
    api_url: Mapped[str] = mapped_column(String, nullable=False)
    apps_bundle_version: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # NULL
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

Rule of thumb: `Mapped[X]` → NOT NULL (primary keys, `nullable=False`, or
columns with a `default`/`server_default`); `Mapped[Optional[X]]` → NULL.
Getting this right is what lets mypy catch a nullable column handed to a
non-optional response field. `Base` is a `DeclarativeBase` subclass — required
for the typed attributes to work without a plugin.

There is no migration framework: `init_db()` runs `create_all` plus a few
hand-rolled `ALTER TABLE`s for older DBs. When you add a column that an existing
deployment won't have, add the matching `ALTER TABLE ... ADD COLUMN` guard in
`database.py`.

## Schemas (`app/schemas.py`)

Plain Pydantic v2 `BaseModel`s. Conventions:

- `XCreate` / `XRequest` — request bodies; `XResponse` — response bodies.
- Response models that read from ORM objects set `class Config: from_attributes = True`.
- Prefer non-optional fields with sane defaults over `Optional` when the value
  is effectively always present — it keeps call sites clean and type-checkable.

## Adding an endpoint safely

1. Define/reuse a Pydantic schema for the request body and (where the response
   is JSON) the response.
2. Set `response_model=` on the route so FastAPI validates and documents output.
   Skip `response_model` only for non-JSON responses — SSE streams, plaintext
   log endpoints, file/stream downloads, redirects.
3. Keep business logic in `app/services/`; routers stay thin.
4. Run `mypy app` and `pytest`. Both must be green (test failures only in the
   known catalog/cluster-dependent set).

## Configuration (`app/config.py`)

All process env vars are declared on `Settings` (pydantic-settings). Import the
singleton: `from app.config import settings`. Invalid config fails at startup.

`main.py`, `database.py`, and `auth.py` read from `settings`; other service
modules still read `os.getenv` directly and are migrated incrementally.

| Env var | Type | Default | Purpose |
|---------|------|---------|---------|
| `DATABASE_URL` | str | `sqlite:///./weaverai.db` | SQLAlchemy URL |
| `VAULTWARDEN_URL` | str | _(empty)_ | Vaultwarden base URL for the app pages' Credentials button; empty derives `https://vaultwarden.<platform domain>` from the request host, `off` hides it |
| `DB_POOL_SIZE` | int | `20` | Persistent DB connections in the pool |
| `DB_MAX_OVERFLOW` | int | `20` | Extra connections allowed under load |
| `DB_POOL_TIMEOUT` | int | `10` | Seconds to wait for a free connection before failing |
| `CORS_ORIGINS` | csv | `localhost:3000,5173,5174` | Allowed CORS origins |
| `BACKUP_FLAG` | bool | `false` | Gate the backup system (Velero + DB dumps) |
| `WEAVERAI_DISABLE_AUTHZ` | `=="1"` | off | Bypass RBAC middleware (dev/test; read live) |
| `ENABLE_COMMON_BS_AUTO_INSTALL` | bool | `false` | Run common-bs bootstrap once at startup |
| `WEAVERAI_LOCAL_LOGIN_ENABLED` | bool | `true` | Allow local admin/password login |
| `WEAVERAI_AUTO_REGISTER_CLUSTER` | bool | `false` | Auto-register in-cluster cluster at startup |
| `K8S_VERIFY_SSL` | bool | `false` | Verify TLS on Kubernetes API calls |
| `CLUSTER_NAME` / `CLUSTER_API_URL` / `CLUSTER_TOKEN` | str | — | Explicit cluster for auto-registration |
| `KUBERNETES_SERVICE_HOST` | str | — | Set by k8s in-cluster (presence check) |
| `KEYCLOAK_REALM` / `KEYCLOAK_CLIENT_ID` / `KEYCLOAK_CLIENT_SECRET` | str | see config | OIDC client |
| `KEYCLOAK_SCHEME` / `KEYCLOAK_PUBLIC_URL` / `KEYCLOAK_ISSUER_URL` / `KEYCLOAK_INTERNAL_ISSUER_URL` | str | see config | OIDC issuer/URLs |
| `KEYCLOAK_ADMIN_SVC_SECRET` / `OIDC_REDIRECT_URI` | str | `""` | Keycloak admin API / OIDC redirect |
| `KEYCLOAK_PASSWORD_LOGIN_ENABLED` | bool | `false` | Enable `POST /api/auth/password-login` (Keycloak ROPC) |
| `SESSION_SECRET_KEY` / `SESSION_TTL_SECONDS` | str/int | random / 28800 | OIDC session cookie signing / TTL |
| `WEAVERAI_ACCESS_TTL_SECONDS` / `WEAVERAI_REFRESH_TTL_SECONDS` | int | 900 / 86400 | Token TTLs |
| `WEAVERAI_PASSWORD_PBKDF2_ITERATIONS` | int | 390000 | Local password hashing rounds |
| `WEAVERAI_ADMIN_USERNAME` / `WEAVERAI_ADMIN_PASSWORD` | str | `admin` / `admin` | Local admin bootstrap |
| `WEAVERAI_CATALOG_ROOT` | str | `""` | Catalog root override |
| `WEAVERAI_RELEASE_NOTES_PATH` | str | `""` | Release-notes file override |
| `WEAVERAI_SHARED_MODELS_STORAGE_CLASS` | str | `""` | StorageClass for shared HF models |
| `WEAVERAI_CLUSTER_OVERVIEW_K8S_TIMEOUT_SECONDS` | int | 1 | Cluster-overview k8s call timeout |
| `WEAVERAI_HF_INDEX_MAX_SECONDS` | float | 90 | HF index job budget |
| `WEAVERAI_REGISTRY_HOST` | str | `weaverai-registry.local` | In-cluster OCI registry host (catalog image refs, image push, SBOM fallback, MCP hostAlias, default helper images) |
| `FEEDBACK_NOTIFY_TO` | csv | `""` | Feedback notification recipients (admin-saved list via `PUT /api/feedback/settings` wins); needs `SMTP_*` |
| `REGISTRY_CREDENTIALS_FERNET_KEY` | str | `""` | Fernet key for registry-credential encryption |

`HF_REPO`, `HF_REVISION`, `HF_LOCAL_DIR`, `HF_SLUG`, `HF_REPO_ID`, `HF_PVC_NAME`
are **not** process config — they are injected into generated Kubernetes job
scripts and consumed inside those pods.

