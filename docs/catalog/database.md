# Database (`Installation/apps/database/`)

Manage database and data platform components (`category.yaml`, order 6).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `garage` | Lightweight, distributed, S3-compatible object storage for self-hosting. | yes | `RELEASE_NAME` (default `garage-ui`), `RELEASE_NAME_BACKEND` (default `garage`), `NAMESPACE` (default `platform`), hostnames for UI + API, bucket names | [pipeline.yaml](../../Installation/apps/database/garage/pipeline.yaml), [garage-env README](../../Installation/apps/database/garage/garage-env/README.md) |
| `percona-operator` | Percona Distribution for PostgreSQL Operator — manages PostgreSQL clusters on Kubernetes. | — | `RELEASE_NAME` (default `percona-operator`), `NAMESPACE` | [pipeline.yaml](../../Installation/apps/database/percona-operator/pipeline.yaml) |
| `percona-postgres` | Percona Distribution for PostgreSQL — highly consistent, scalable, reliable database. | — | `RELEASE_NAME` (default `my-db`), `NAMESPACE` | [pipeline.yaml](../../Installation/apps/database/percona-postgres/pipeline.yaml) |
| `qdrant` | Vector similarity search engine / vector database with a production-ready API. | — | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/database/qdrant/pipeline.yaml) |
| `redis` | In-memory data structure store used as a database, cache, and message broker. | — | `OPERATOR_RELEASE_NAME` (default `redis-operator`), `NAMESPACE` | [pipeline.yaml](../../Installation/apps/database/redis/pipeline.yaml) |
| `velero` | Cluster backup & restore — backs up labeled stateful apps and their volumes to the in-cluster Garage S3 store (Kopia filesystem backup by default; CSI volume snapshots when available). | no | `NAMESPACE`, `BACKUP_BUCKET`, `GARAGE_NAMESPACE`, `GARAGE_S3_URL`, `GARAGE_REGION` | [pipeline.yaml](../../Installation/apps/database/velero/pipeline.yaml) |
| `wrenai` | GenBI platform — UI, AI service, query engine, and vector store components. | yes | `RELEASE_NAME`, `NAMESPACE` | [pipeline.yaml](../../Installation/apps/database/wrenai/pipeline.yaml) |

`has_ui` is not set (defaults false / not applicable) in the `percona-operator`,
`percona-postgres`, `qdrant`, and `redis` `pipeline.yaml` files.

## Notes

- **`velero` uses `garage` as its S3 backend.** Its `pipeline.yaml`
  description states it backs up to "the in-cluster Garage S3 store", and
  its vars (`GARAGE_NAMESPACE`, `GARAGE_S3_URL`, `GARAGE_REGION`,
  `BACKUP_BUCKET`) point at a Garage instance — install `garage` first. How Garage
  provisions buckets and credentials for backups is documented in
  [docs/garage-backup-system.md](../garage-backup-system.md); the backup UI/API is gated
  overall by the `BACKUP_FLAG` feature flag (see [feature-flags.md](../architecture/feature-flags.md)).
- `percona-operator` and `percona-postgres` both package the same underlying
  Percona PostgreSQL Operator Helm chart at version 2.7.0 (different `.tgz`
  contents/values, not identical files) with different values files:
  `percona-operator` applies `values-operator.yaml` (operator only);
  `percona-postgres` applies `values-db.yaml`, which additionally defines an
  `instances:` block (a database instance). Whether the two must be
  installed together or `percona-postgres` is self-sufficient is not spelled
  out in either `pipeline.yaml` — check `values-operator.yaml`/`values-db.yaml`
  before assuming an install order.
- `wrenai`'s `values.yaml` bundles its own `qdrant:` subchart section — this
  is a vector store packaged inside the WrenAI chart itself, separate from
  the standalone `qdrant` component in this same category. `wrenai`'s
  `values.yaml` also configures `litellm_llm`/`litellm_embedder` as its model
  and embedding providers, i.e. it is a verified consumer of the `litellm`
  gateway (see [gateway.md](gateway.md)).

## See also

- [docs/garage-backup-system.md](../garage-backup-system.md) — how Garage provides S3 storage for backups, dumps and Velero.
- [overview.md](overview.md) for the pipeline/category schema and install flow.
