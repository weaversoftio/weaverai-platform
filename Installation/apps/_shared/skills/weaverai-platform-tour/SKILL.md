---
name: weaverai-platform-tour
description: Use when a question is about the WeaverAI platform itself — where a feature lives in the UI, what a component category means, how installs work, or what the platform can and cannot do. Orients you before you go looking through the interface.
license: Apache-2.0
metadata:
  version: 0.1.0
---

# The WeaverAI platform

WeaverAI is a Kubernetes infrastructure management UI. Users connect a cluster,
then install and manage components — chat apps, databases, inference models —
from a catalog of Helm charts driven by YAML pipelines.

## Sections of the UI

| Section | What lives there |
|---|---|
| **Cluster** | Connect a cluster, cluster overview, node and GPU status |
| **Serving / Inference** | Model deployments, HuggingFace model downloads, GPU operator |
| **Apps** | Installed catalog components and their per-app views |
| **Categories** | Browse the catalog by category (chat, code, automation, database, …) |
| **MCP Store** | Publish and install MCP servers; browse the public MCP registry |
| **Skills** | Agent Skills: upload, import from a marketplace, attach to Open WebUI |
| **Management** | Component files and images, registry credentials, service tokens |
| **Backups** | Velero app backups and database dumps (only when `BACKUP_FLAG` is on) |

Sections gated by a feature flag are hidden entirely when off, rather than
shown disabled — so a missing section usually means a flag, not a bug.

## How an install works

1. The user fills a form generated from the component's `pipeline.yaml` `vars:`.
2. The backend validates it and runs the pipeline's `install:` steps in order.
3. Steps shell out to `helm`, `kubectl`, and `skopeo`.
4. Progress streams over SSE; polling `/status` works too.

An install is asynchronous. It returns an installation id immediately; the
result comes from the stream or from polling — do not treat the POST response
as success.

## Catalog categories

`chat`, `code`, `automation`, `documentation`, `database`, `ui-monitoring`,
`gateway`, `gpu-operator`, `sdlc`, `mcp`. Plus `_shared`, which holds reusable
charts and the bundled seed skills, and is deliberately not a browsable
category.

## Roles

Two roles. `admin` can do everything. `viewer` is read-only — enforced by
middleware on the HTTP methods, so the UI hiding a button is a convenience,
not the security boundary.

Long-lived service tokens (`wpat_...`) authenticate agents and the MCP server
alongside normal user sessions.

## Clusters without internet access

The platform may run on a cluster with
no internet egress. Anything that reaches out to the network — a marketplace index, a
model download, a public chart repo — must degrade to a clear offline state
rather than an error, and the offline path (upload, bundled content) must keep
working. Assume no egress unless told otherwise.

## What it does not do

It does not build images (they are pre-built and pushed to the in-cluster
registry), and it is not a general-purpose Kubernetes dashboard — Headlamp is
installed for that.
