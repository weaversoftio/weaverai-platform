# Model Gallery → Upload → Models → Deploy

Technical reference for Serving: staging weights on GPU nodes, upload/import Jobs, verification, profiles, and deploy. Prefer gallery upload over the legacy `/inference/upload-model` page.

**User how-to (simple):** [Using the Model Gallery](../../guides/using-model-gallery.md) — upload, choose a profile, deploy, with the flow diagram.

Ephemeral bucket credentials live in **Management → Platform** (API database), not env vars.

## The flow (picture)

Left → right: one-time setup, upload + import Job, gallery browse, deploy, then serve on Models / Monitoring / logs.

![Model Gallery flow: Setup → Upload → Gallery → Deploy → Serve](../../guides/assets/model-gallery-flow.png)

```mermaid
flowchart LR
  Setup["1. Setup<br/>S3 + /srv/weaver/models + images"] --> Upload["2. Upload<br/>Browser → ephemeral S3"]
  Upload --> Import["3. Import Job<br/>Extract → Verify → Finalize"]
  Import --> Gallery["4. Model Gallery<br/>scan + VRAM fit"]
  Gallery --> Deploy["5. Deploy<br/>profile + GPU → vLLM"]
  Deploy --> Serve["6. Serve<br/>Models · Logs · Monitoring"]
```

## Three Serving surfaces (and one legacy upload)

| Surface | URL | What it owns |
|---|---|---|
| **Model Gallery** | `/inference/model-gallery` | Staged **files on disk** (`/srv/weaver/models/<name>/`). Upload, verify badges, Remove, start Deploy. |
| **Upload model** (gallery) | `/inference/model-gallery/upload` | Browser PUT of `.tar.gz` / `.tar` / `.zip` into the **ephemeral** bucket, then the import Job. |
| **Models** | `/inference/models` | Running **InferenceDeployment**s (pods/Services). **Gallery imports** progress at `#gallery-imports`. |
| **Monitoring** | `/inference/monitoring` | Live TPS / VRAM / latency for labeled inference Deployments. |
| **Upload model** (legacy) | `/inference/upload-model` | Older Garage/`weaverai-backups` → PVC/hostPath path. **Hidden from the sidebar**; use Gallery instead. |

Weights stay on disk when you delete a serving deployment. Deleting a gallery row removes **files only** (blocked while a deployment still references that folder).

### Gallery upload vs legacy `/upload-model`

| | **Model Gallery upload** (preferred) | **Legacy Upload Model** |
|---|---|---|
| UI | Serving → Model Gallery → **Upload model** | Direct URL `/inference/upload-model` only |
| Storage | Ephemeral S3 from Management → Platform | Garage / `weaverai-backups` |
| Destination | Node hostPath `/srv/weaver/models/<name>/` | PVC or hostPath (non-gallery) |
| After upload | Appears in **Model Gallery** → Deploy from there | Separate import Jobs; not the gallery table |
| Progress | Upload page phases + Models → **Gallery imports** | Job list on the legacy page |

## Where to find it in the UI

| What | Sidebar / URL |
|---|---|
| **Browse staged models** | Serving → **Model Gallery** — `/inference/model-gallery` |
| **Gallery imports** (progress / failures) | Serving → **Models** — `/inference/models#gallery-imports` |
| **Upload an archive** | Model Gallery → **Upload model** — `/inference/model-gallery/upload` |
| **Ephemeral S3 + import Job settings** | Management → **Platform** — `/management?tab=platform` |
| **Deploy a staged model** | Model Gallery → **Deploy** on a row, or `/inference/model-gallery/deploy` |
| **Running inference pods** | Serving → **Models** — `/inference/models` |
| **Deployment logs** | Models → **View Logs** — `/inference/models/:name/logs` |
| **Live metrics** | Serving → **Monitoring** — `/inference/monitoring` |
| **LiteLLM gateway UI** (if installed) | Serving → **LiteLLM** — `/inference/litellm` |
| **Legacy S3 → PVC upload** | `/inference/upload-model` (not in sidebar) |

Cross-links: Gallery ↔ Models; upload page → `#gallery-imports` while the Job runs, and → Platform when ephemeral S3 is missing; legacy upload page points users at Model Gallery.

## End-to-end workflow (step by step)

1. **Setup (once)** — Management → Platform → **Model Gallery ephemeral storage**: bucket, in-cluster endpoint (Jobs/API), optional public endpoint (browser), region, access key, secret (write-only). **Test connection**. Prefer a 7-day lifecycle expire on the bucket. Same page: tune **Gallery import Job** (image, pull policy — `Never` for images preloaded on the node — CPU/memory, TTL, Advanced YAML). On each GPU node: `mkdir -p /srv/weaver/models` and preload import + vLLM images.
2. **Pick a node** — GPU nodes when the operator is healthy; otherwise all nodes. Loading / empty (**No GPU nodes found**) / error (**Couldn't load GPU nodes** + Retry) are distinct — a fetch failure is never shown as an empty node list. Disk meter shows used / free / total under `/srv/weaver/models`.
3. **Upload** — `/inference/model-gallery/upload`. Name is a Kubernetes-safe slug (client hint + backend `validate_gallery_model_name`). Browser gets a presigned URL (`destination=gallery`), PUTs the archive (multipart above 5 GiB), then `POST /import` starts Job `model-import-*`. Blocked if ephemeral S3 is incomplete or free disk is under ~2× archive size.
4. **Extract → verify → finalize** — Job pulls into `.imports/{uuid}`, verifies, moves to `/srv/weaver/models/<name>/`. Phases: `WEAVERAI_PHASE=extracting|verifying|finalizing` and `WEAVERAI_PROGRESS=0..100` (download ≈0–45%, unpack ≈45–80%, verify ≈85–92%, finalize ≈95–100%). Rejected archives never become gallery rows. Job keeps the S3 object (`DELETE_SOURCE=0`); the **API** deletes it after success. Watch progress on the upload page or **Models → Gallery imports**.
5. **Browse Gallery** — Verification badge, metadata, **VRAM fit** (`fits` / `tight` / `no_fit`), **Serving as …** links (scroll + highlight that row on Models). **Remove** stays disabled while deployments reference the folder, with visible “In use by … · Remove the running deployment first” and **Open Models**.
6. **Deploy** — Profile cards + physical GPU picker; Advanced for raw resources / CDI. See **Deploy from gallery**.
7. **Serve** — Row on **Models**; logs at `/inference/models/:name/logs`. Optional Monitoring card when the Deployment has the inference label + Service.

## What appears where (UI checklist)

| Stage | You see |
|---|---|
| Ephemeral S3 missing | Upload CTA points to Management → Platform; `capabilities.ephemeral_s3_configured=false` |
| Uploading in browser | Upload page phases: **Uploading** (bytes/%) → then Job phases; Operations strip + Models → Gallery imports show `N% uploaded · M% left` |
| Import Job running | Models → Gallery imports: extracting / verifying / finalizing; `kubectl` Job `model-import-<slug>-<ts>` in `inference` |
| Verify failed | Import operation **failed**; archive discarded; no gallery row (or badge **Rejected** / **Invalid** if partial) |
| Verify passed | New row on Model Gallery with badge **Verified** (or **Verified with warnings**) |
| Deploy form | Profile cards (recommended + disabled with reason), GPU cards, optional HTTPRoute / LiteLLM, Advanced |
| Deploy blocked | Missing vLLM image on node, profile util > 0.90, not enough free VRAM, context tier too large for model window |
| Deploy succeeded | Row on **Models**; optional LiteLLM registration; optional HTTPRoute; gallery row shows **Serving as …** |
| Monitoring | Card only if Deployment has inference label + matching Service — see [monitoring.md](monitoring.md) |

## Jobs catalog (Kubernetes)

All gallery helper Jobs run in namespace **`inference`** (unless overridden), pinned with `nodeName` to the chosen node. Short-lived scan/check Jobs use label `weaverai.io/gallery-job=<kind>` and TTL **300s** after finish. The archive import Job is longer-lived (default TTL **86400s** / 24h, overridable in Platform settings).

| When | Job name pattern | Label | Image (default) | Pull policy | What it does |
|---|---|---|---|---|---|
| Open / refresh Model Gallery | `gallery-scan-<rand>` | `weaverai.io/gallery-job=gallery-scan` | `MODEL_IMPORT_IMAGE` → `python:3.11-slim` | default / IfNotPresent | Mounts `/srv/weaver/models` read-only; prints JSON list of directories + disk stats |
| Gallery list with GPU fit (`include_gpu=true`) | `gallery-gpu-<rand>` | `…=gallery-gpu-inventory` | same `python:3.11-slim` | — | Privileged + `runtimeClassName: nvidia`; runs `nvidia-smi` inventory for VRAM fit / deploy picker |
| Deploy page: “is vLLM present?” | `gallery-vllm-<rand>` | `…=gallery-vllm-check` | Platform **Gallery vLLM / ctr Jobs** image, else `GALLERY_CTR_IMAGE` → rancher/k3s | Platform setting (**`Never`** for preloaded images) | Mounts containerd socket; `ctr` checks whether the expected vLLM image exists on the node |
| Deploy with compat tags enabled | `gallery-ctr-<rand>` | `…=gallery-ctr-tag` | same ctr helper image | same pull policy | Tags configured vLLM source → `{prefix}:{model}` via `ctr` (`GALLERY_USE_COMPAT_IMAGE_TAGS`) |
| Remove gallery model | `gallery-del-<rand>` | `…=gallery-delete` | `python:3.11-slim` | — | Deletes `/srv/weaver/models/<name>/` on the node |
| After browser upload finishes | `model-import-<slug>-<ts>` | `weaverai.io/component=model-upload-import` (+ `destination-kind=gallery`, `model-name=…`) | Platform **Gallery import Job** image, else `MODEL_IMPORT_IMAGE` | Platform setting (**`Never`** for preloaded images) | Pull object from ephemeral S3 → extract → verify → move to final dir; phases via `WEAVERAI_PHASE` / `WEAVERAI_PROGRESS` |

**Serving workload (not a Job):** after Deploy, a **Deployment** + **Service** (and optional HTTPRoute) run the vLLM container with `imagePullPolicy: Never`, hostPath mount of the gallery directory, and optional GPU pinning (see [gpu-pinning.md](../../architecture/gpu-pinning.md) §3.1).

Useful kubectl:

```bash
kubectl get jobs,pods -n inference -l weaverai.io/gallery-job
kubectl get jobs,pods -n inference -l weaverai.io/component=model-upload-import
kubectl logs -n inference job/<name>
```

## Images catalog

| Role | Default / recommended | Env / setting | Notes |
|---|---|---|---|
| Gallery **scan** + **GPU inventory** + **delete** Jobs | `python:3.11-slim` | `MODEL_IMPORT_IMAGE` | Must exist on the node or be pullable; otherwise preload / mirror it |
| Gallery **import** Job (S3 → disk) | A custom image with `boto3` preinstalled (e.g. `FROM python:3.11-slim` + `pip install boto3` at build time) | `MODEL_IMPORT_IMAGE` + Management → Platform → **Gallery import Job → Image** | Built-in script **never** `pip install`s, so the image must already contain `boto3`. Push it to your registry (e.g. `weaverai-registry.local/library/python-boto3:3.11-slim`) or preload it with pull policy **`Never`** |
| vLLM **GPU** serving | `docker.io/vllm/vllm-openai:latest` | `GALLERY_VLLM_SOURCE_IMAGE` + Management → Platform → **Gallery vLLM / ctr Jobs** | **Must** already be on the node — deploy uses `imagePullPolicy: Never` |
| vLLM **CPU** serving | ECR cpu release default | `GALLERY_VLLM_CPU_SOURCE_IMAGE` + same Platform section | Used when `gpu_count=0` |
| ctr / image presence Jobs | `docker.io/rancher/k3s:v1.31.5-k3s1` or any image that ships `ctr` | `GALLERY_CTR_IMAGE` + Platform **Ctr helper image** / pull policy | Needs containerd socket; preload it with pull policy **`Never`** if nodes cannot pull |

## On-disk layout

Default base path (configurable): **`/srv/weaver/models`** (`GALLERY_MODELS_BASE_PATH`)

```
/srv/weaver/models/
  bert-micro/          ← one model per directory (Kubernetes-safe slug)
    config.json
    model.safetensors
    tokenizer.json
    .weaverai-gallery.json   ← verification report + metadata
    ...
  bge-m3/
    ...
  .imports/            ← temporary staging during upload (auto-cleaned by Job)
    <uuid>/
```

- **Gallery upload** writes to `/srv/weaver/models/<model-name>/` on the selected node via a **hostPath** volume on the import Job. Verification runs in `.imports/{uuid}` before the move; rejected archives are discarded.
- **Gallery deploy** mounts that same hostPath into the vLLM pod at `/models/<name>` (`model_source: gallery`).
- Weights **stay on disk** when you delete a serving deployment — only the Deployment/Service/route are removed.

## Upload limits and progress

| Setting | Default | Source |
|---|---|---|
| Ephemeral bucket / keys | unset until admin saves | `PlatformSettings` (Management → Platform) |
| Gallery import Job image / pull policy / resources / TTL / pod YAML / **import script** | empty → built-in script (no `pip` at runtime) / `MODEL_IMPORT_IMAGE` / … | `PlatformSettings.gallery_import_*` (Management → Platform → Gallery import Job; Advanced: script + optional keep overlay command) |
| Gallery **ctr** helper image / pull policy | empty → `GALLERY_CTR_IMAGE` (default rancher/k3s) | `PlatformSettings.gallery_ctr_*` (Management → Platform → Gallery vLLM / ctr Jobs) |
| Gallery **vLLM GPU/CPU** source images | empty → `GALLERY_VLLM_SOURCE_IMAGE` / `GALLERY_VLLM_CPU_SOURCE_IMAGE` | `PlatformSettings.gallery_vllm_*_source_image` (same Platform section) |
| Presign URL TTL | **6 hours** | `MODEL_UPLOAD_URL_TTL_SECONDS` |
| Multipart part size | **256 MiB** | `MODEL_UPLOAD_PART_SIZE_MB` |
| Gallery base path | `/srv/weaver/models` | `GALLERY_MODELS_BASE_PATH` |
| Scanner / import Job image | **`python:3.11-slim`** | `MODEL_IMPORT_IMAGE` |
| Scanner Job timeout | **120s** | `GALLERY_SCANNER_TIMEOUT_SECONDS` |
| Deploy rollout wait | **600s** | `GALLERY_ROLLOUT_TIMEOUT_SECONDS` |
| Legacy direct-archive (API multipart → kubectl stream) | kept for rollback | `MODEL_UPLOAD_DIRECT_ARCHIVE_*` — gallery UI does **not** call `/import-archive` |

**Upload progress in the UI**

Four-step phase list on the upload page: **Uploading** (percent + bytes + % left to ephemeral S3) → **Extracting** → **Verifying** → **Finalizing**. While the browser uploads, progress is also reported to the operation (`POST /operations/{id}/progress`) so **Models → Gallery imports** shows `N% uploaded · M% left` if you leave the upload page. After `POST /import`, the node Job prints phase/progress markers; the UI polls live ops and **history** so the bar advances (`N% done · M% left`) and clears when the Job finishes (completed ops leave the live list). **Retry** on a failed import routes back to this page prefilled (`needs_reupload: true`); dismiss/retry/cancel best-effort delete leftover ephemeral objects.

If Management → Platform has a **custom Import script** saved from before progress markers existed, use **Load default** (or clear the field) after upgrading so Jobs emit the new markers.

**Accepted formats:** `.tar.gz`, `.tgz`, `.tar`, `.zip`

**Model name:** Kubernetes-safe slug (lowercase, alphanumeric + hyphens). Becomes the directory name under the gallery path. See `backend/app/services/model_gallery_names.py`.

**Archive contract (verifier rejects otherwise)**

- `config.json` must parse as JSON and include `model_type` or `architectures`.
- At least one readable weight file. For `*.safetensors`, the Job reads the 8-byte header length + JSON header and checks tensor `dtype`/`shape`.
- If `model.safetensors.index.json` exists, every referenced shard must be present and non-empty.
- Executables and scripts are rejected (ELF/PE/shebang, `*.sh`/`*.exe`/`*.so`/`*.dll`).
- Warnings (not rejections): `.bin`-only models with no safetensors; missing tokenizer files.

## Deploy from gallery (profiles + GPU + workload)

Route: `/inference/model-gallery/deploy` (prefilled from the gallery table).

Default form (short):

- **Deployment name**
- **Profile cards** from `GET /api/inference/deployment-profiles`, in two groups. Each card shows **Context** (tokens), **GPU memory** (`--gpu-memory-utilization` as a % of VRAM), **CPU** cores and **Memory** ranges, plus a one-line description. The gallery page forwards the model's verified `max_position_embeddings`, `weight_bytes`, and `model_type` so the recommendation and context clamping are based on the real model; the section header shows "Model native context: N tokens" (or a hint to open the form from the gallery when unknown).

### Deployment profiles

Defined in `backend/app/services/deployment_profiles.py`. Soft cap on committed GPU util: **0.90**.

| Group | Key | Label | Context | GPU mem util | CPU req–lim | Memory req–lim | When recommended / available |
|---|---|---|---|---|---|---|---|
| By model size | `embedding-small` | Embedding / reranker | 8K | 3% | 2–4 | 4–8 GiB | ≤ ~4 GiB pooling; name/arch hints (`bert`, `bge`, `embed`, …) |
| | `chat-small` | Size · Small (&lt;8 GiB) | 8K | 15% | 2–8 | 8–16 GiB | weight &lt; 8 GiB |
| | `chat-medium` | Size · Medium (8–20 GiB) | 16K | 35% | 4–12 | 16–32 GiB | weight 8–20 GiB |
| | `chat-large` | Size · Large (20 GiB+) | 16K | **85%** | 8–24 | 48–96 GiB | weight ≥ 20 GiB; size hints (`70b`, `72b`, `120b`) |
| By context length | `context-small` | Context · Small (32K) | 32K | 45% | 4–12 | 16–32 GiB | model window ≥ 32,768 (never auto-recommended) |
| | `context-medium` | Context · Medium (128K) | 128K | 65% | 8–16 | 32–64 GiB | model window ≥ 131,072 |
| | `context-large` | Context · Large (256K+) | **262,144** | **85%** | 8–24 | 48–96 GiB | model window ≥ 262,144; `--max-model-len` set to 262,144 then clamped |

Legacy keys `context-32k` / `context-128k` / `context-200k` still resolve via aliases to small / medium / large. Groups in the API are `by-size` and `by-context` (legacy `general` / `long-context` still map in the UI).

Profile → vLLM args (always applied, then clamped):

- `--max-model-len <effective>` (min of profile context and model `max_position_embeddings`)
- `--tensor-parallel-size 1`
- `--gpu-memory-utilization <n>`

The **recommended** profile is always a size tier (embedding by name/architecture hints, otherwise by weight bytes); context tiers are an explicit choice. A profile's context is **clamped** to the model's native window (`effective_max_model_len`, flagged "(model max)" on the card) so vLLM never receives a `--max-model-len` above `max_position_embeddings`. Profiles render disabled with a reason when the model's window is below a context tier's minimum, when committed `--gpu-memory-utilization` on the chosen card would exceed **0.90**, or when the card lacks free VRAM. Extending past 256K (YaRN / 1M) stays **Advanced → extra args** only.

- **GPU picker** from `GET /api/inference/gpu-devices`: physical cards with free VRAM, running processes, and **Committed VRAM**. Default is **Let Kubernetes choose** (`gpu_pinning_enabled: false`); the UI does not auto-pick the richest GPU. Changing node keeps the UUID if it still exists, otherwise clears the pin. Selecting a card turns on pinning (`gpu_device_index` / `gpu_device_uuid` / `cdi_device`). Projected VRAM reservation warns at ≥80% and asks to confirm before Deploy above 90% (recommended maximum 90%).
- **External access (HTTPRoute)** — checkbox on the main form; editable hostname (suggested, not overwritten after user edit). On route failure after a successful deploy, the API returns `external_access_error` (deploy still succeeds). **Models → Create External Access** opens a hostname modal; **Edit deployment** can create/update the route. `POST /api/inference/{name}/httproute` accepts optional `{ "hostname": "..." }`.
- LiteLLM toggle stays on the main form.
- Pre-deploy summary: effective resources, target card, and projected VRAM reservation (warns past 0.80, confirm past 0.90).

**Advanced** (same pattern as `DeployModelModal`): raw CPU/memory, GPU resource name/count, vLLM extra args, env vars, namespace, runtime class, manual CDI device string.

Other behaviors:

- **`model_source: gallery`** — Uses hostPath weights; no model PVC for weights.
- **`imagePullPolicy: Never`** — vLLM image must already exist on the node (`docker pull` / `crictl pull` on bare metal, or pre-loaded image on the node).
- **Pinned manifests** apply all seven requirements in [gpu-pinning.md](../../architecture/gpu-pinning.md) §3.1: CDI annotation on **pod template metadata**, `runtimeClassName: nvidia`, `nodeSelector`, `NVIDIA_VISIBLE_DEVICES=all`, `CUDA_VISIBLE_DEVICES=<index>`, **no** `nvidia.com/*` resources, `strategy: Recreate`.
- **LiteLLM** — Optional checkbox registers the model in the LiteLLM proxy after deploy (`POST /model/new` on the gateway). Deleting the serving deployment unregisters it (`GET /model/info` → `POST /model/delete` by model id), best-effort.

Deployed workloads appear on **Serving → Models** (`/inference/models`).

## Models page vs Gallery (after deploy)

| Concern | Model Gallery | Models |
|---|---|---|
| Source of truth | Directories on node disk | `InferenceDeployment` DB rows + live k8s status |
| Create | Upload / import Job | Deploy from gallery (or legacy Deploy / HF paths) |
| Progress of imports | Link out | **Gallery imports** panel (cancel / retry / dismiss) |
| Status / pods | — | Badge from container Ready (`Starting (loading)` while Running but not ready); pods summary `N / M pods ready`, optional secondary `Containers: a / b` |
| GPU column | Fit chip on browse | Pin identity, VRAM used/total, and **vLLM reservation N%** (from `--gpu-memory-utilization` / `gpu_reserved_util`) — never called utilization |
| External access | Checkbox + editable hostname on deploy | Create External modal; Edit deployment HTTPRoute section |
| Logs | — | `/inference/models/:name/logs` |
| Delete files | **Remove** on gallery row | Does **not** delete weights |
| Delete serving | Blocked while deployment exists | Deletes Deployment/Service/route/secrets/cache PVC |

Other ways to get a row on Models (outside gallery): HuggingFace download + Deploy modal, legacy PVC upload, whisper/llama.cpp — see [inference.md](inference.md).

## Legacy: Upload Model (`/inference/upload-model`)

Older **Upload Model** page (`UploadModel.tsx`) for clusters with **Garage/S3** (`weaverai-backups`):

1. Open `/inference/upload-model` (not linked in the sidebar).
2. Browser uploads via presigned Garage URL (single PUT ≤ 5 GiB, multipart above that).
3. Import Job pulls from S3 into a **PVC or hostPath** — not into the Model Gallery table.
4. Deploy separately (HuggingFace / Deploy modal / other paths), not “Deploy” from Gallery.

Still works when Garage backups storage is configured. Prefer **Model Gallery → Upload model** (`/inference/model-gallery/upload`), which uses a **separate** ephemeral bucket from Management → Platform and lands weights under `/srv/weaver/models/` for gallery browse + profile deploy.

## API reference

### Model Gallery (`/api/inference`)

| Method & path | Purpose |
|---|---|
| `GET /api/inference/model-gallery?node=<name>&include_gpu=true` | List staged models (verification, metadata, disk, `fit`, `deployments`). `include_gpu=false` skips the inventory Job on silent refresh. |
| `DELETE /api/inference/model-gallery/{directory_name}?node=<name>` | Delete staged model directory from a node's gallery path |
| `GET /api/inference/model-gallery/node-capacity?node=<name>` | GPU allocatable / allocated / free for deploy planning |
| `GET /api/inference/model-gallery/vllm-image?node=<name>&gpu_count=<n>` | Whether required vLLM image is present on the node |
| `GET /api/inference/deployment-profiles?gallery_model_name=&node=&gpu_uuid=&model_context=&weight_bytes=&model_type=` | Profile catalog (`group`, `effective_max_model_len`, `context_capped`, `available`/`unavailable_reason`) + `recommended` + `model_context`. The metadata params are optional; without them context is not clamped and the recommendation falls back to `chat-small` |
| `GET /api/inference/gpu-devices?node=<name>` | Physical GPU inventory (`nvidia-smi` + CDI) with committed utilization |
| `POST /api/inference/deploy` | Deploy (include `model_source: "gallery"`, `gallery_model_name`, `target_node`; optional `deployment_profile` and pinning fields) |

### Gallery ephemeral upload (`/api/model-uploads` + Management)

| Method & path | Purpose |
|---|---|
| `GET/PUT /api/management/platform-settings` | Default namespace + gallery ephemeral bucket/endpoint/keys (`secret_key` write-only; response has `secret_key_configured`) |
| `POST /api/management/platform-settings/test-gallery-ephemeral` | `HeadBucket` against saved or form-override credentials |
| `GET /api/model-uploads/capabilities` | Garage readiness + `ephemeral_s3_configured` / `ephemeral_s3_reason` (+ legacy `direct_archive_*`) |
| `POST /api/model-uploads/presign` | With `destination: "gallery"` + `gallery_model_name` + `target_node` → ephemeral bucket key under `gallery-imports/…` + `operation_id` |
| `POST /api/model-uploads/complete-multipart` \| `/abort-multipart` | Finish/cancel multipart; pass `destination: "gallery"` for ephemeral target |
| `POST /api/model-uploads/import` | `destination_kind: "gallery"` → Job pulls from ephemeral S3 (`DELETE_SOURCE=0`); pass `operation_id` |
| `POST /api/model-uploads/import-archive` | **Legacy** direct-archive path (API temp file → kubectl stream); gallery UI does not call this |
| `GET /api/model-uploads/jobs` | List import Jobs (gallery jobs have `destination_kind: gallery` and `phase` when active) |
| `GET /api/model-uploads/operations` | Live + failed-undismissed import operations (reconciles Job status; deletes ephemeral object on success) |
| `GET /api/model-uploads/operations/history` | Last 50 finished operations |
| `POST /api/model-uploads/operations/{id}/cancel` | Stop a queued/running import (not once `finalizing`); best-effort S3 delete |
| `POST /api/model-uploads/operations/{id}/retry` | Dismiss failure + delete leftover object; `{needs_reupload: true, target_node, gallery_model_name}` |
| `POST /api/model-uploads/operations/{id}/dismiss` | Acknowledge a finished failure; best-effort S3 delete |
| `DELETE /api/model-uploads/operations/history` | Clear finished records; live + undismissed failures stay |

## Code map

| Layer | Path |
|---|---|
| Gallery list / verification | `backend/app/services/model_gallery_service.py`, `backend/app/services/gallery_verify.py` |
| Ephemeral S3 settings | `backend/app/services/platform_settings_service.py`, Management Platform UI |
| Gallery import Job knobs | `PlatformSettings.gallery_import_*`, `apply_gallery_import_job_overrides` in `model_upload_service.py`, Management → Platform → Gallery import Job |
| Gallery S3 import | `backend/app/services/model_upload_service.py` (`get_gallery_ephemeral_target`, `presign_upload` gallery branch, `start_import_job`) |
| Legacy direct archive | `start_gallery_direct_archive_import` (kept; not used by gallery UI) |
| Import operations | `backend/app/services/model_import_operations.py` |
| VRAM fit + profiles | `backend/app/services/deployment_profiles.py` |
| Gallery imports on Models | `frontend/src/pages/Inference/ModelImportsPanel.tsx` |
| Operations strip | `frontend/src/components/Layout/OperationsStrip.tsx`, `frontend/src/contexts/ServingOpsContext.tsx` |
| GPU discovery | `backend/app/services/gpu_device_service.py` |
| Gallery deploy | `backend/app/services/inference_service.py` (gallery branch in deploy) |
| API routes | `backend/app/api/inference.py`, `backend/app/api/model_uploads.py`, `backend/app/api/management.py` |
| Gallery page | `frontend/src/pages/Inference/ModelGallery.tsx` |
| Upload page | `frontend/src/pages/Inference/GalleryUploadPage.tsx` |
| Deploy page | `frontend/src/pages/Inference/GalleryDeployPage.tsx` |
| Logs page | `frontend/src/pages/Inference/DeploymentLogs.tsx` |

## Prerequisites

**Must have (gallery will not load without these):**

- **Cluster connected** — Upload, list, and deploy shell out to `kubectl`.
- **Gallery ephemeral S3 configured** — Management → Platform (bucket + in-cluster endpoint + keys). Browser needs a reachable public endpoint when it differs from in-cluster. Key should allow put/get/delete and preferably PutBucketCors.
- **Gallery root on each GPU node** — Create `/srv/weaver/models` on the node before listing or uploading (`mkdir -p /srv/weaver/models`). The scanner mounts this path as a hostPath `Directory`; a missing path leaves the Job stuck and the UI on “Loading gallery…” until the gateway times out (504).
- **Import Job image with boto3 (no pip at runtime)** —
  1. Build a custom image with `boto3` preinstalled (e.g. `FROM python:3.11-slim` + `RUN pip install boto3`), tag it e.g. `weaverai-registry.local/library/python-boto3:3.11-slim`, and push it to your registry or load it on each GPU node.
  2. Management → Platform → Gallery import Job: set **Image** (and pull policy **Never** if the image is preloaded on the nodes).
  3. Optional: Advanced → **Import script** to replace the bash entrypoint (empty = built-in script that requires boto3 in the image and never calls pip). Enable **Keep Advanced command/args** only if your pod YAML overlay supplies `command`/`args` itself.
- **ctr / vLLM check Jobs on nodes that cannot pull** —
  1. Preload an image that ships `ctr` (e.g. `rancher/k3s`) on the GPU nodes, or push it to your registry.
  2. Management → Platform → **Gallery vLLM / ctr Jobs**: set **Ctr helper image** (pull policy **Never** if preloaded).
  3. Set **vLLM GPU** (and CPU if needed) **source image** to the exact names loaded on the node.
- **Node disk** — Enough space under `/srv/weaver/models` for archives + extracted weights.

**Also required for deploy (not for browsing an empty gallery):**

- **GPU Operator** (for GPU deploys) — Install from Serving → Overview; sidebar gallery link appears when operator is installed.
- **vLLM image on node** — Preload the image configured under Management → Platform → Gallery vLLM / ctr Jobs (or env defaults). Gallery deploys use `imagePullPolicy: Never`.

**Optional:**

- **Gateway API** — Only needed for HTTPRoute external access.
- **LiteLLM** — Install from Serving → Overview to use “Add to gateway after deploy”.

## Delete behavior

| Action | What is removed |
|---|---|
| **Remove** on Model Gallery row | Staged model **files on disk** only (e.g. `/srv/weaver/models/bert-micro/`). **Does not** stop or delete serving deployments. Blocked while a deployment or active import still references that model on the same node. |
| Delete **serving deployment** (Models page) | Deployment, Service, HTTPRoute, per-deploy secrets, cache PVC if any — **not** gallery files on disk (remove those separately from Model Gallery) |
| Gallery **import Job** | TTL auto-deletes finished Jobs (~24h, or Platform override) |
| Short helper Jobs (scan / gpu / vllm / delete) | TTL **300s** after finish; often deleted immediately after logs are read |
| Ephemeral S3 object | Deleted by API on Job success (or on cancel/dismiss/retry); bucket lifecycle covers orphans |

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Upload blocked / CTA to Management → Platform | Ephemeral bucket/endpoint/keys not saved (or incomplete) |
| Test connection fails | Wrong endpoint/keys, bucket missing, or API cannot reach in-cluster S3 |
| Browser PUT CORS / network error | Public endpoint wrong, or key lacks PutBucketCors / CORS not applied |
| **“Loading gallery…” then 504** / `model-gallery?node=…` pending | Scanner Job cannot start: missing **`python:3.11-slim`** (or `MODEL_IMPORT_IMAGE`) on the node (`ImagePullBackOff`), or **`/srv/weaver/models` missing** (`FailedMount`). Check `kubectl get/describe pods -n inference -l weaverai.io/gallery-job=gallery-scan`. Preload the image and create the directory — see **Prerequisites**. |
| Stuck at “Extracting” / Job logs show `pip` / `Network is unreachable` / `boto3` | The import image has no `boto3` and the built-in script never runs `pip`. Use a custom image with `boto3` preinstalled (see **Prerequisites**), push it to your registry or preload it on the node, and set Management → Platform → Gallery import Job image (pull policy `Never` if preloaded). |
| Model shows **Rejected** / **Invalid** | Verifier failed: missing `config.json` / `model_type`, unreadable safetensors, incomplete shards, or an executable in the archive. Expand the badge for the failed check. |
| Model shows **Verified with warnings** | `.bin`-only weights or missing tokenizer files. Deploy can still proceed. |
| Deploy blocked — vLLM image | Image not present on node; pull it locally first |
| Deploy blocked — GPU | Profile does not fit the selected card (committed util above 0.90 or not enough free VRAM) |
| Long-context profile disabled | Model's `max_position_embeddings` is below the tier minimum (32K / 128K / 200K). Pick a size tier; its context is already clamped to the model's window |
| Profile context shows "(model max)" | The profile's context was capped to the model's native window; the model cannot serve longer prompts without rope scaling in Advanced extra args |
| Pinned pod lands on the wrong card | Manifest missing one of the seven pinning requirements; see [gpu-pinning.md](../../architecture/gpu-pinning.md) |
| Delete blocked — deployment exists | Delete the serving deployment from **Models** first |
| Delete blocked — import running | Wait for upload/import to finish |

## Related docs

- [inference.md](inference.md) — All Serving routes (Models, HF, Monitoring, GPU Operator)
- [monitoring.md](monitoring.md) — What the deployed model's card shows on Serving → Monitoring
- [gpu-pinning.md](../../architecture/gpu-pinning.md) — Time-slicing plus the seven pinning requirements (manual procedure and gallery automation)
- [backend inference router](../../backend/routers/inference.md) — Full API surface including HuggingFace and legacy model upload

