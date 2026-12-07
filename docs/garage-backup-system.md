# Backup storage (Garage)

The backup features — database dumps, config backups and Velero app backups
(all gated by `BACKUP_FLAG`, see [backend/routers/backups.md](backend/routers/backups.md)) —
store their files in S3. On a WeaverAI install that S3 store is
**[Garage](https://garagehq.deuxfleurs.fr/)**, installed from the catalog
(`Installation/apps/database/garage/`). Garage's install pipeline creates the
buckets and one access key and publishes them as a Kubernetes Secret that every
consumer reads, so no manual S3 configuration is needed.

## What the Garage install provisions

`Installation/apps/database/garage/pipeline.yaml` installs the Garage Helm
chart (release `garage`, plus the `garage-ui` release for the web UI) into the
`platform` namespace by default, then runs an idempotent post-install step:

1. Assigns and applies a single-node cluster layout (10G capacity by default) if
   the layout has not been initialized yet.
2. Creates three buckets (names are install variables):
   - `BACKUP_BUCKET` (default `weaverai-backups`) — database dumps and config backups
   - `DCS_BUCKET` (default `dcs-docs`) — document storage for the `dcs` component
   - `VELERO_BUCKET` (default `velero-backups`) — Velero cluster backups
3. Creates one access key (`GARAGE_KEY_NAME`, default `garage-credentials`) with
   read/write on all three buckets.
4. Publishes the Secret **`garage-credentials`** in the Garage namespace with
   keys `access_key`, `secret_key`, `endpoint`
   (`http://<release>.<namespace>.svc:3900`) and `region` (`garage`).

Re-running the pipeline is safe: existing buckets and keys are kept and the
Secret is re-applied.

> The region in the Secret must match the chart's `s3_region` (`garage`). A
> mismatch makes Garage reject signed requests with
> `AuthorizationHeaderMalformed` even though the credentials are correct.

Set `GARAGE_ADMIN_TOKEN` and `GARAGE_METRICS_TOKEN` to random values at
install time (`openssl rand -hex 32`) instead of the `CHANGE_ME_*` defaults.

## Consumers

- **Database dumps / config backups** — the default `BackupStorageTarget`
  reads its credentials from `garage-credentials` (`backup_service.read_garage_credentials`)
  and re-reads them at each S3 entry point (dump, restore, download, delete,
  import), so a target created before Garage was ready heals itself.
- **Velero** (`Installation/apps/database/velero/`) — uses the shared Secret and
  the `velero-backups` bucket.
- **DCS** — credentials are injected from the Secret after install.
- **Direct-to-S3 model uploads** (legacy upload page) reuse the same Garage
  credential helpers; they do not require `BACKUP_FLAG`.

Additional per-app buckets (for example for CoWorker) can be created with the
helper scripts in `Installation/apps/database/garage/garage-env/` — see its
[README](../Installation/apps/database/garage/garage-env/README.md). Those
write `<bucket>-bucket-secret` Secrets, which `/api/s3` lists
([backend/routers/registry-and-s3.md](backend/routers/registry-and-s3.md)).

## Bootstrap ordering

When the common-bs automatic bootstrap runs (`ENABLE_COMMON_BS_AUTO_INSTALL`, or
`POST /api/common-bs/components/auto-install-all`), Garage is started first and
the remaining components are queued only after the `garage-credentials` Secret
appears (polled for up to ~10 minutes on a background thread). Consumers that
race ahead still recover by re-reading the Secret.

## Verifying

1. The `garage` pod is Ready and `kubectl -n platform get secret garage-credentials` exists.
2. The three buckets exist (`kubectl -n platform exec <garage-pod> -- /garage bucket list`).
3. With `BACKUP_FLAG` on: Backups → Database Dumps → dump an app (e.g. n8n),
   download it and restore it; the object appears in `weaverai-backups`.
4. Velero: create a backup; the BackupStorageLocation is `Available` and objects
   appear in `velero-backups`.

## Notes

- Garage `layout apply` is one-shot per layout version; the init step only runs
  it when the layout is still uninitialized.
- The pipeline configures a single-node layout. Multi-node Garage needs a
  custom layout and is not automated by the catalog component.
