# Storage (app data volumes)

`helm uninstall` removes an app but keeps its data volumes (PersistentVolumeClaims, PVCs). These admin-only routes list them and delete one that nothing uses.

- Backend: `backend/app/api/storage.py`, `backend/app/services/storage_service.py`; schemas `VolumeInfo`, `AppVolumesResponse`, `UnusedVolumesResponse` in `backend/app/schemas.py`
- Frontend: Storage card on the v2 app page (`frontend/src/v2/AppStorage.tsx`, also shown for an app that is not installed any more), Management → Storage tab (`pages/Management/ManagementStorage.tsx`)
- Not exposed through MCP or the Platform Assistant (`/api/storage` is in `EXCLUDED_PATH_PREFIXES` of `mcp/scripts/sync_from_openapi.py`)

## Endpoints (admin only; viewers 403, anonymous 401)

| Route | Result |
|---|---|
| `GET /api/storage/apps/{name}` | `{app, release, namespace, volumes[]}`: PVCs labelled `app.kubernetes.io/instance=<release>` in the app's namespace. Release and namespace come from the install record, else the catalog `pipeline.yaml` defaults |
| `GET /api/storage/unused` | PVCs (any namespace) with an instance label whose Helm release is no longer installed and that no running pod mounts |
| `DELETE /api/storage/pvcs/{namespace}/{name}` | Deletes one PVC. 400 invalid name, 403 volume has no Helm instance label, 404 unknown, 409 a running pod still mounts it |

A volume is `{name, namespace, release, size, status, storage_class, created_at, in_use_by[]}`. Pods that have ended (Succeeded/Failed) do not count as users.

## Notes

- Deleting a PVC erases its data for good. Whether the underlying PersistentVolume disk is also removed depends on the storage class reclaim policy.
- Uses the connected cluster's credentials (a cluster-admin token on a standard install).
