# GPU Operator (`Installation/apps/gpu-operator/`)

`apps/gpu-operator/` is a single standalone component, not a
`category.yaml`-based category: the directory holds only a packaged chart
and a `values.yaml`, no `pipeline.yaml` and no per-component subdirectory. It
is explicitly excluded from the generic category list
(`CATALOG_NON_CATEGORY_TOP_LEVEL` in
`backend/app/services/component_service.py` includes `"gpu-operator"`) and
is handled by its own dedicated backend router/service
(`app/api/gpu_operator.py`) instead of the generic pipeline-driven install
flow described in [overview.md](overview.md).

## Components

| Component | Purpose | Has UI | Notable vars | Docs |
|---|---|---|---|---|
| `gpu-operator` | NVIDIA GPU Operator — provisions GPU drivers, device plugin, and related components so cluster nodes can serve GPU-backed inference workloads. | no (operator, not an app) | see `values.yaml` (chart `gpu-operator-v25.10.1.tgz`) | [values.yaml](../../Installation/apps/gpu-operator/values.yaml) |

## Notes

- Because this component has no `pipeline.yaml`, its install/uninstall
  behavior is not the generic `install:`/`uninstall:` step list documented
  in [overview.md](overview.md) — it's driven by backend code specific to
  GPU operator setup (`GPUOperatorConfig` model, `app/api/gpu_operator.py`).
  Consult that code directly for exact behavior; this page only documents
  its place in the catalog directory layout.

## See also

- [overview.md](overview.md) — why `gpu-operator` is excluded from the generic category list.
