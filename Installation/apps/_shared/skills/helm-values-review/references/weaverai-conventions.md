# WeaverAI catalog chart conventions

Catalog components live at
`Installation/apps/<category>/<component>/` and hold a `pipeline.yaml`, a
packaged `chart-X.Y.Z.tgz`, and a `values.yaml`.

## AUTO_REPLACE placeholders

Catalog `values.yaml` files use `AUTO_REPLACE_*` tokens that the pipeline
substitutes at install time with `sed`:

```yaml
hostname: AUTO_REPLACE_HTTPROUTE_HOSTNAME
namespace: AUTO_REPLACE_NAMESPACE
```

```yaml
- task: exec_command
  script: |
    sed -i "s/AUTO_REPLACE_NAMESPACE/$NAMESPACE/g" "$VALUES_FILE"
```

Every `AUTO_REPLACE_X` must have a matching `X` declared under `vars:`, or the
literal placeholder ships to the cluster. That is worth checking explicitly —
it fails at runtime, not at install time.

## Declaring variables

```yaml
vars:
  RELEASE_NAME:
    description: "Helm release name"
    default: "my-app"
    required: true
  ADMIN_PASSWORD:
    description: "Initial admin password"
    required: true
    sensitive: true      # masked in the UI, never logged
```

The UI renders a form from this block, so `description` is user-facing text.
Anything secret needs `sensitive: true`.

## Injected variables

Available to every pipeline step without being declared:

- `$CHART_PATH` — the packaged chart tarball
- `$VALUES_FILE` — a writable copy of `values.yaml` (this is what `sed` edits)
- `$BASE_DOMAIN` — the cluster's base domain

## Installs without internet egress

The platform is often installed from bundles onto clusters with no internet egress, so:

- Images must reference the in-cluster registry (`weaverai-registry.local/...`).
  The AppsBundle installer rewrites that host to the target registry.
- Charts are bundled as `.tgz`; no `helm repo add` at install time.
- Nothing may reach the public internet during install.

## Task vocabulary

`ensure_namespace`, `apply_chart`, `apply_yaml`, `rollout`, `exec_command`,
`delete_release`, `delete_secret`, `create_service_account`,
`create_cluster_role_binding`, `get_service_account_token`,
`create_kubeconfig_secret`, `keycloak_bootstrap`, `keycloak_register_client`.

Consumed by `backend/app/services/pipeline_parser.py` and `task_executor.py`.
