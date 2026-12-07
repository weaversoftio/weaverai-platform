# Registry credentials & S3

Two small admin-facing routers grouped together because they're both
"credential discovery/management for infrastructure the platform doesn't own
directly": `registry_credentials.py` manages image-pull credentials synced
into cluster namespaces as Secrets, and `s3.py` discovers/reveals Garage
bucket credentials created by `createBucket.sh` for MCP/agent (and admin) S3
access.

**Mounted at:** `/api/registry-credentials`, `/api/s3`

## Code map

- Backend: `backend/app/api/registry_credentials.py`, `backend/app/api/s3.py`, `backend/app/services/registry_credentials_service.py`, `backend/app/services/httproute_service.py`
- Frontend: no dedicated page identified; likely surfaced from Management or cluster setup.
- MCP tool: `mcp/src/waip_mcp/tools/registry_creds.py`, `mcp/src/waip_mcp/tools/s3.py`

## Key endpoints — `/api/registry-credentials`

| Method & path | Purpose |
|---|---|
| `GET /api/registry-credentials` | List stored registry credentials |
| `POST /api/registry-credentials` | Create one (`name`, `registry_host`, `username`, `password`, `tls_verify`) |
| `DELETE /api/registry-credentials/{id}` | Delete |
| `POST /api/registry-credentials/{id}/sync` | Sync the credential into one or more cluster namespaces as an `imagePullSecret`-style Secret |

## Key endpoints — `/api/s3`

| Method & path | Purpose |
|---|---|
| `GET /api/s3/buckets` | List Garage `<bucket>-bucket-secret` Secrets across all namespaces (bucket/key names only, no secret values) |
| `GET /api/s3/buckets/{namespace}/{secret_name}/credentials` | Decode and return the full access-key-id/secret-key/endpoint for one bucket secret |

## Notes

- **Registry credentials are encrypted at rest**: `REGISTRY_CREDENTIALS_FERNET_KEY`
  (see `backend/README.md`'s env var table) is used by
  `registry_credentials_service.py` to encrypt stored passwords.
- **S3 credential discovery, not custody**: `s3.py`'s docstring is explicit —
  this router enumerates Kubernetes Secrets that Garage's `createBucket.sh`
  already created (pattern `<bucket>-bucket-secret`, keys
  `access-key-id`/`secret-key`/`key-name`/`bucket-name`); the backend never
  writes or generates S3 credentials itself. The list endpoint is safe for any
  authenticated caller (no secret values); the credentials endpoint is
  explicitly re-checked for `role == "admin"` inline (`_require_admin()`), not
  just via the route dependency style used elsewhere.
- **Endpoint resolution**: `_resolve_endpoint()` prefers a public
  `https://garage-api.<gateway-domain>` URL (derived from the installed
  Gateway's hostname pattern) and falls back to the in-cluster
  `garage.platform.svc.cluster.local:3900` address if no Gateway is found —
  relevant when handing these credentials to an external tool (e.g. an MCP
  agent) vs. an in-cluster workload.
- This is the credential-discovery layer feeding the backup system's S3
  target — see [backups.md](backups.md) and `docs/garage-backup-system.md`
  for how `BackupStorageTarget` rows consume Garage credentials.

## Services

- `registry_credentials_service.py` — CRUD + Fernet encryption + sync-to-namespace logic.
- `httproute_service.py` — `get_installed_gateway()`, reused here to build the public S3 endpoint URL.

## Auth / RBAC

Neither router declares per-route `require_viewer`/`require_admin`
dependencies (aside from `s3.py`'s inline admin check on the credentials
endpoint and its `get_current_user` dependency for authentication). Neither
`/api/registry-credentials` nor `/api/s3` is in the middleware's
`viewer_allowed_prefixes`, so both are effectively admin-only end to end —
a viewer is blocked at the middleware before reaching any route logic.
