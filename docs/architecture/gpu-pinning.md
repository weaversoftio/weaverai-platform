# GPU sharing and pinning for inference workloads

How to share one physical GPU between several inference workloads, and how to
make a given Deployment land on a *specific* physical card.

Two separate concerns, in order:

1. **Sharing** — replacing MIG with time-slicing so one card can host a large
   model plus several small ones without fixed partition sizes.
2. **Pinning** — telling an individual Deployment which physical card to use,
   because time-slicing on its own gives no placement guarantee.

Everything here is environment-specific. No cluster identifiers, node names, or
GPU UUIDs are hard-coded in this document — each step tells you how to obtain
the value for your own cluster. Placeholders are written as `<LIKE_THIS>`.

## Why this document exists

Kubernetes will not choose a sensible GPU for you.

With **MIG**, each slice is a distinct schedulable resource
(`nvidia.com/mig-1g.18gb` and friends), so placement is handled for you — but
every slice on a card is the same fixed size. That does not work when you need
one very large model (tens of GiB) alongside several small ones (1–2 GiB each)
on the same card: you would have to size every slice for the largest tenant and
waste most of the card.

**Time-slicing** removes the fixed-size constraint. The device plugin advertises
N `nvidia.com/gpu.shared` slots per physical card, and any pod can request one.
The catch is that a slot is just a counter. The scheduler has no idea how much
VRAM is actually free on each card, so a new pod is perfectly happy to land on a
GPU that is already 90% consumed. vLLM then dies at startup:

```
ValueError: Free memory on device cuda:0 (9.25/139.8 GiB) on startup is less
than desired GPU memory utilization (0.1, 13.98 GiB).
```

So time-slicing buys flexibility and costs you the placement guarantee. The rest
of this document is about buying that guarantee back by hand.

---

## Part 1 — Node setup: MIG to time-slicing

One-time per node. Skip to [Part 2](#part-2--gather-the-values-for-your-cluster)
if time-slicing is already enabled.

> **Drain first.** Scale every GPU workload on the target card to zero before
> starting. Reconfiguring MIG resets the card. Only the card being changed needs
> draining, not the whole node.

### 1.1 Check the current MIG state

```bash
kubectl get node <GPU_NODE> -o jsonpath='{.metadata.labels}' | tr ',' '\n' | grep mig
kubectl describe node <GPU_NODE> | grep -E 'nvidia\.com/(gpu|mig)'
```

Existing MIG slices appear as `nvidia.com/mig-<profile>` resources.

### 1.2 Disable MIG

```bash
kubectl label node <GPU_NODE> nvidia.com/mig.config=all-disabled --overwrite
```

Watch it converge — this takes a minute or two and restarts the card:

```bash
kubectl get node <GPU_NODE> \
  -o jsonpath='{.metadata.labels.nvidia\.com/mig\.config\.state}{"\n"}'
```

Wait for `success`, then confirm the `nvidia.com/mig-*` resources are gone:

```bash
kubectl describe node <GPU_NODE> | grep -E 'nvidia\.com/'
```

### 1.3 Create the time-slicing config

`replicas` is how many slots each physical GPU is split into. Choose it to match
the number of pods you intend to run per card — extra slots only create more
opportunities for the scheduler to overfill a card.

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: time-slicing-config
  namespace: gpu-operator
data:
  any: |-
    version: v1
    flags:
      migStrategy: none
    sharing:
      timeSlicing:
        resources:
          - name: nvidia.com/gpu
            replicas: <REPLICAS>
```

```bash
kubectl apply -f time-slicing-config.yaml
```

### 1.4 Point the device plugin at it

```bash
kubectl patch clusterpolicies.nvidia.com/cluster-policy \
  -n gpu-operator --type merge \
  -p '{"spec":{"devicePlugin":{"config":{"name":"time-slicing-config","default":"any"}}}}'
```

The operator rolls the device plugin automatically. To apply the config to one
node only, label it instead:

```bash
kubectl label node <GPU_NODE> nvidia.com/device-plugin.config=any --overwrite
```

### 1.5 Verify

```bash
kubectl describe node <GPU_NODE> | grep -E 'nvidia\.com/gpu'
```

You should see `nvidia.com/gpu.shared` with a capacity of `<REPLICAS>` ×
number of physical GPUs.

### 1.6 Update existing manifests

Any Deployment that requested a MIG resource (`nvidia.com/mig-1g.18gb`) or plain
`nvidia.com/gpu` will now fail to schedule, because that resource no longer
exists on the node. Remove the request entirely — pinned pods (Part 3) do not
request a GPU resource at all.

### What time-slicing does *not* give you

- **No memory isolation.** Slots are time-multiplexed on the same VRAM. Two pods
  on the same card can still OOM each other.
- **No VRAM-aware scheduling.** The scheduler counts slots, not free memory.
- **No control over which card a slot maps to.** This is the gap Part 3 fills.

---

## Part 2 — Gather the values for your cluster

### 2.1 Node name

```bash
kubectl get nodes -l nvidia.com/gpu.present=true
```

Call the result `<GPU_NODE>`.

### 2.2 GPU inventory

SSH to `<GPU_NODE>` and run:

```bash
nvidia-smi --query-gpu=index,uuid,memory.used,memory.total --format=csv
```

Example shape of the output (values will differ):

```
index, uuid, memory.used [MiB], memory.total [MiB]
0, GPU-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx, 133161 MiB, 143771 MiB
1, GPU-yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy, 2351 MiB, 143771 MiB
```

Pick the card with the most free memory as your target and record both:

- `<TARGET_INDEX>` — the index (`1` in the example above)
- `<TARGET_UUID>` — the UUID

You need both. The index drives `CUDA_VISIBLE_DEVICES`; the UUID drives the CDI
annotation and is what you check during verification.

### 2.3 What is already running

```bash
nvidia-smi --query-compute-apps=pid,used_memory,gpu_uuid --format=csv
```

This tells you which processes hold memory on which card, so you know what you
are working around.

### 2.4 Get the CDI device name

```bash
/usr/local/nvidia/toolkit/nvidia-ctk cdi list
```

Expect something like:

```
k8s.device-plugin.nvidia.com/gpu=GPU-xxxxxxxx-...
k8s.device-plugin.nvidia.com/gpu=GPU-yyyyyyyy-...
management.nvidia.com/gpu=all
```

Take the entry matching `<TARGET_UUID>`, **including its kind prefix**. On GPU
Operator installs the kind is normally `k8s.device-plugin.nvidia.com/gpu`, not
`nvidia.com/gpu`. Use exactly what the command printed — call it `<CDI_DEVICE>`.

---

## Part 3 — Configure the Deployment

### 3.0 Automated path (Model Gallery)

Gallery deploy can apply all seven requirements in §3.1 without a hand-edited YAML.

1. Open **Serving → Model Gallery** → **Deploy** on a staged model (`/inference/model-gallery/deploy`).
2. Pick a **physical GPU**. `GET /api/inference/gpu-devices?node=` runs a privileged node Job (`nvidia-smi` plus `nvidia-ctk cdi list`) and returns index, UUID, free VRAM, processes, and the exact `<CDI_DEVICE>` string including its kind prefix.
3. Pick a **deployment profile**. The API sums `--gpu-memory-utilization` already pinned to that UUID (`committed_utilization`) and marks profiles unavailable when the sum would pass **0.75**.
4. Deploy. `generate_gallery_vllm_deployment` writes the CDI annotation on **pod template metadata**, `runtimeClassName: nvidia`, `nodeSelector kubernetes.io/hostname`, `NVIDIA_VISIBLE_DEVICES=all`, `CUDA_VISIBLE_DEVICES=<index>`, and **omits every `nvidia.com/*` resource**. `strategy: Recreate` is already the gallery default.

**Let Kubernetes choose** keeps the older `nvidia.com/gpu` (or `nvidia.com/gpu.shared`) request. Advanced mode still accepts a pasted CDI device string. The rest of Part 3 remains the reference for kubectl/Helm workloads that are not gallery deploys.

Do not put a GPU UUID in `NVIDIA_VISIBLE_DEVICES`.

### 3.1 What the Deployment must have

| # | What | Value | Where |
|---|---|---|---|
| 1 | CDI annotation | `cdi.k8s.io/<UNIQUE_NAME>: <CDI_DEVICE>` | **`spec.template.metadata.annotations`** |
| 2 | Runtime class | `runtimeClassName: nvidia` | `spec.template.spec` |
| 3 | Node selector | `kubernetes.io/hostname: <GPU_NODE>` | `spec.template.spec` |
| 4 | Device injection | `NVIDIA_VISIBLE_DEVICES: "all"` | container `env` |
| 5 | Device selection | `CUDA_VISIBLE_DEVICES: "<TARGET_INDEX>"` | container `env` |
| 6 | GPU resource request | **none** — no `nvidia.com/gpu`, `nvidia.com/gpu.shared`, or `nvidia.com/mig-*` | container `resources` |
| 7 | Update strategy | `strategy: Recreate` | `spec.strategy` |

All seven together. This is the combination verified working in this
environment; partial application produces confusing behaviour rather than a
clean error — most often a pod that starts happily on the wrong card.

### 3.2 Full example

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: <DEPLOYMENT>
  namespace: <NAMESPACE>
spec:
  replicas: 1
  strategy:
    type: Recreate                                    # 7
  selector:
    matchLabels:
      app.kubernetes.io/name: <DEPLOYMENT>
  template:
    metadata:
      labels:
        app.kubernetes.io/name: <DEPLOYMENT>
      annotations:
        # 1 — must be under template.metadata,
        #     NOT under the Deployment's top-level metadata.
        cdi.k8s.io/<UNIQUE_NAME>: <CDI_DEVICE>
    spec:
      nodeSelector:
        kubernetes.io/hostname: <GPU_NODE>            # 3
      runtimeClassName: nvidia                        # 2
      containers:
        - name: <CONTAINER_NAME>
          image: <IMAGE>
          args:
            - <MODEL_PATH>
            - '--gpu-memory-utilization'
            - '<UTILIZATION>'
            # ... remaining serve args
          env:
            - name: NVIDIA_VISIBLE_DEVICES            # 4 — inject all GPUs
              value: all
            - name: CUDA_VISIBLE_DEVICES              # 5 — select the target card
              value: '<TARGET_INDEX>'
          resources:                                  # 6 — no nvidia.com/* keys
            requests:
              cpu: '2'
              memory: 8Gi
            limits:
              cpu: '8'
              memory: 16Gi
```

With real values substituted, the annotation line reads like:

```yaml
        cdi.k8s.io/vllm: k8s.device-plugin.nvidia.com/gpu=GPU-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```

### 3.3 Notes on each requirement

**1 — The annotation** goes on `spec.template.metadata`, the pod template, not
the Deployment's own `metadata`. This is the most common mistake and it fails
silently. `<UNIQUE_NAME>` is an arbitrary short label for the injection (`vllm`,
`gpu`, anything); it only has to be unique among `cdi.k8s.io/*` keys on the same
pod.

**2 — `runtimeClassName: nvidia`** is mandatory. Without it the pod runs under
the default runtime, the NVIDIA hook never fires, and nothing else in this list
will get you a GPU.

**4 and 5 — both env vars, together.** They operate at different layers and are
not interchangeable:

| Variable | Layer | Effect |
|---|---|---|
| `NVIDIA_VISIBLE_DEVICES=all` | Container runtime | Injects every GPU's device nodes and driver libraries into the container |
| `CUDA_VISIBLE_DEVICES=<TARGET_INDEX>` | CUDA library | Restricts the process to one of the injected GPUs |

Because `NVIDIA_VISIBLE_DEVICES=all` injects every card, the indices inside the
container match the host indices — so `<TARGET_INDEX>` is the index from
`nvidia-smi` on the node, used directly.

Set `NVIDIA_VISIBLE_DEVICES` explicitly rather than relying on the image. Images
built on `nvidia/cuda` bases inherit `ENV NVIDIA_VISIBLE_DEVICES=all`, but
locally built images often do not — and when they don't, the container receives
zero GPUs and fails with `RuntimeError: Failed to infer device type`.

Do **not** put a GPU UUID in `NVIDIA_VISIBLE_DEVICES`. That variable resolves
against the `management.nvidia.com/gpu` CDI kind, whose spec contains only
`all`, so a UUID fails with `unresolvable CDI devices`.

**6 — No GPU resource request.** A device-plugin allocation overrides your
device selection and puts you back on whichever card the plugin picked. This
also means these pods are invisible to the scheduler's GPU accounting; see
[Capacity planning](#capacity-planning).

**7 — `strategy: Recreate`** is not part of the pin, but a GPU workload cannot
roll over in place: the outgoing pod holds VRAM the incoming one needs, so the
default `RollingUpdate` deadlocks.

### 3.4 vLLM-specific settings

Two args matter for co-tenancy on a shared card:

- `--gpu-memory-utilization` — see [Capacity planning](#capacity-planning). This
  is a fraction of the card's **total** memory, not its free memory.
- `--max-model-len` — caps KV cache growth. Set it explicitly rather than
  letting vLLM infer the model maximum.

`VLLM_ENABLE_CUDA_COMPATIBILITY` controls the CUDA compatibility shim, used when
the image's CUDA version is newer than the host driver. It is unrelated to
pinning, but it is worth knowing it exists if a container reports driver
problems after the image or driver changes.

---

## Part 4 — Verify

Because `NVIDIA_VISIBLE_DEVICES=all` injects every card, `nvidia-smi` **inside**
the container lists all GPUs on the node. That is expected and proves nothing
about the pin — `nvidia-smi` deliberately ignores `CUDA_VISIBLE_DEVICES`.

The check that actually proves placement runs on `<GPU_NODE>`:

```bash
nvidia-smi --query-compute-apps=pid,used_memory,gpu_uuid --format=csv
```

Every inference process should report `<TARGET_UUID>`. If one reports a
different UUID, that pod is on the wrong card.

Also confirm the pod is genuinely serving, not crash-looping into a card that
happened to have room:

```bash
kubectl get pods -n <NAMESPACE> -l app.kubernetes.io/name=<DEPLOYMENT>
kubectl logs -n <NAMESPACE> deploy/<DEPLOYMENT> -c <CONTAINER_NAME> | head -40
```

---

## Capacity planning

Because these pods bypass the device plugin, **the scheduler does not know they
hold a GPU** and will not stop you overcommitting a card. You are the accountant.

`--gpu-memory-utilization` is a fraction of the card's **total** memory. Sum the
fractions for everything you intend to run on a card:

| Workload class | Typical value | Notes |
|---|---|---|
| Large LLM | weights ÷ total, plus headroom | More headroom means longer context and better concurrency |
| Embedding / reranker (1–2 GiB model) | `0.03` | Already generous |
| Small chat / classification model | `0.03`–`0.05` | |
| Whisper / faster-whisper | flag unsupported | Budget 5–8 GiB of actual usage |

Rules of thumb:

1. Keep the sum at or below roughly `0.75`. The remainder absorbs CUDA context,
   fragmentation, and activation spikes.
2. Deploy the largest model **first**, before the card is fragmented.
3. Keep the running total somewhere your team can see it.

A worked example of how wrong this can go: an embedding model needing ~2 GiB,
left at the default `0.40` on a 140 GiB card, reserves 56 GiB — enough to starve
a large model that would otherwise have fit alongside it.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Free memory on device cuda:0 (...)` on a card you didn't target | Running on the wrong GPU | Check `CUDA_VISIBLE_DEVICES` is set to `<TARGET_INDEX>`; remove every `nvidia.com/*` resource request |
| `RuntimeError: Failed to infer device type` | Container sees zero GPUs | Check `runtimeClassName: nvidia` is present, then add `NVIDIA_VISIBLE_DEVICES=all` — the image did not supply it |
| `Triton is installed but 0 active driver(s) found` | Same as above | Same as above |
| `no CUDA GPUs available` | `CUDA_VISIBLE_DEVICES` points at an index that isn't injected | Ensure `NVIDIA_VISIBLE_DEVICES=all` so host indices are valid inside the container |
| `unresolvable CDI devices management.nvidia.com/gpu=GPU-...` | A UUID was placed in `NVIDIA_VISIBLE_DEVICES` | Set it to `all`; pin via `CUDA_VISIBLE_DEVICES` and the annotation |
| `failed to inject CDI devices: unresolvable CDI devices` | `<CDI_DEVICE>` doesn't match what the node has | Re-run `nvidia-ctk cdi list` and copy the string exactly, kind prefix included |
| Everything configured, still the wrong GPU | An `nvidia.com/gpu.shared` or `nvidia.com/mig-*` request remains in `requests` or `limits` | Remove it from both |
| Pod stuck `Pending` after enabling time-slicing | Manifest still requests a MIG resource that no longer exists | Remove the GPU resource request entirely |
| Placement changed after a reboot | No scheduler enforcement exists | Re-verify with Part 4, restart pods largest-first |

### Getting a shell when the container crashes on start

Temporarily override the container command so it stays up long enough to
inspect:

```yaml
          command: ["sh", "-c", "nvidia-smi -L; sleep 3600"]
```

Then read `kubectl logs`, or `kubectl exec` into it.

### Reading the right pod's logs

After an edit, confirm you are tailing the new pod — a stale ReplicaSet's logs
will show the old configuration's error and send you chasing a fixed problem:

```bash
kubectl get pods -n <NAMESPACE> -l app.kubernetes.io/name=<DEPLOYMENT> -o wide
```

---

## Approaches that do not work

Recorded so they are not re-attempted.

- **A GPU UUID in `NVIDIA_VISIBLE_DEVICES`.** The GPU Operator points that
  variable at the `management.nvidia.com/gpu` CDI kind, whose spec contains only
  `all`. The node's real per-GPU devices live under a different kind
  (`k8s.device-plugin.nvidia.com/gpu`) that this variable never consults, so any
  UUID fails with `unresolvable CDI devices`.
- **The CDI annotation on its own, without the env vars.** Depending on the
  image and the toolkit's
  `accept-nvidia-visible-devices-envvar-when-unprivileged` setting, this can
  leave the container with no GPU at all. The verified-working configuration in
  Part 3 sets the annotation *and* both env vars.
- **The NRI plugin (`spec.cdi.nriPluginEnabled` on the ClusterPolicy).** A GPU
  Operator v26.x feature. Patching it on v25.x fails.
- **Tuning time-slicing replica counts to influence placement.** Replicas change
  how many slots exist, never which physical card a slot maps to. Time-slicing
  cannot express "put this pod on that card."
- **Repointing the CDI default kind cluster-wide** via
  `NVIDIA_CONTAINER_RUNTIME_MODES_CDI_DEFAULT_KIND` on `spec.toolkit.env`. This
  can be made to work, but it restarts the toolkit DaemonSet on nodes running
  production GPU workloads, and the `management` kind exists precisely so
  operator components can obtain GPU access before the device plugin has
  generated its spec. Changing it risks a chicken-and-egg problem on node
  reboot.

## Longer-term options

The procedure above is manual placement. It works, but it does not scale beyond
a handful of pods and it carries no enforcement.

- **Dynamic Resource Allocation (DRA)** — supported from GPU Operator 25.10 and
  the sanctioned way to select a GPU by UUID. It is a separate allocation path
  that replaces time-slicing, so it needs a planned migration rather than an
  in-place tweak.
- **A memory-aware scheduler such as HAMi** — schedules on actual free VRAM,
  which is the real gap here.
- **More GPU nodes** — removes the contention rather than working around it.

## See also

- [`catalog/gpu-operator.md`](../catalog/gpu-operator.md) — the GPU Operator's place in the catalog
- [`backend/routers/inference.md`](../backend/routers/inference.md) — the model deploy API that generates these Deployments
- [`inference-metrics-history.md`](inference-metrics-history.md) — serving metrics for deployed models
