<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/weaverai-platform-logo-white.png">
  <img src=".github/assets/weaverai-platform-logo-dark.png" alt="WeaverAI Platform" width="360">
</picture>

# WeaverAI Platform

**A self-hosted control plane for running AI workloads on Kubernetes.**

Connect a cluster, then install, wire up and operate chat apps, LLM gateways, inference models, vector databases,
MCP servers and DevOps tooling from one UI.

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

[Quick start](#quick-start) · [Documentation](docs/README.md) · [Installation manual](Installation/INSTALLATION_USER_MANUAL.md) · [Contributing](CONTRIBUTING.md)

</div>

<div align="center">
  <img src=".github/assets/screenshots/weaverai-platform-tour.gif" alt="WeaverAI Platform tour" width="860">
</div>

---

## What is WeaverAI Platform?

Running an AI stack on your own infrastructure usually means stitching together a dozen Helm charts, an LLM
gateway, SSO, a registry, storage and monitoring, and then keeping it all consistent. WeaverAI Platform does that
for you:

- **Cluster management**: connect one or more Kubernetes clusters and see their nodes, workloads, storage and GPUs.
- **App catalog**: install curated apps through a declarative YAML pipeline plus Helm charts. Each app gets
  routing, SSO and its dependencies wired in automatically.
- **LLM gateway and inference**: deploy models (vLLM, Hugging Face), register them in a LiteLLM gateway, and
  manage API keys and limits.
- **MCP Store**: publish and run Model Context Protocol (MCP) servers in the cluster, behind an authenticated proxy.
- **Single sign-on**: Keycloak OIDC with role-based access control, including SSO into the installed apps.
- **Built-in registry**: a bundled OCI registry (Zot) holds the platform and app images inside your cluster.
- **Operations**: backups and database dumps (Velero), cluster and model-serving monitoring, a Trivy security
  audit, and an SBOM view.
- **Agent friendly**: a bundled MCP server (`mcp/`) exposes the platform API to AI agents, with human approval
  for actions that change things.

### App catalog (excerpt)

| Category | Apps |
|----------|------|
| Chat | Open WebUI, Open Terminal |
| Gateway | LiteLLM |
| Automation | n8n, Flowise |
| Code / SDLC | Gitea, code-server, OpenCode |
| Data | PostgreSQL (Percona), Redis, Qdrant, Garage (S3), WrenAI, Velero |
| Monitoring | kube-prometheus-stack, Langfuse, Headlamp, metrics-server, Zot |
| Security | trivy-operator |
| GPU | NVIDIA GPU Operator |

Third-party apps keep their own licenses. See [NOTICE](NOTICE).

## Screenshots

| | |
|---|---|
| **Cluster overview** — health, pods and nodes at a glance | **App catalog** — install and manage apps per category |
| <img src=".github/assets/screenshots/cluster-overview.png" alt="Cluster overview" width="420"> | <img src=".github/assets/screenshots/app-catalog-chat.png" alt="App catalog" width="420"> |
| **Automation** — agents, workflow and SDLC tools managed as catalog apps | **MCP Store** — publish, install and connect MCP servers, or import them from the public registry |
| <img src=".github/assets/screenshots/automation.png" alt="Automation" width="420"> | <img src=".github/assets/screenshots/mcp-store.png" alt="MCP Store" width="420"> |
| **Serving** — GPU Operator and LiteLLM gateway status | **Databases** — vector, object storage and SQL in one place |
| <img src=".github/assets/screenshots/serving-overview.png" alt="Serving overview" width="420"> | <img src=".github/assets/screenshots/databases.png" alt="Databases" width="420"> |
| **Apps bundle** — preview and apply release bundles to your registry |  |
| <img src=".github/assets/screenshots/apps-bundle.png" alt="Apps bundle" width="420"> |  |

## Architecture

```
            ┌──────────────────────────┐
 Browser ──▶│ Frontend (React + Vite)  │
            └────────────┬─────────────┘
                         │ REST /api
            ┌────────────▼─────────────┐       ┌──────────────────────┐
 Agents ───▶│ Backend (FastAPI)        │──────▶│ Kubernetes cluster(s)│
  (MCP)     │ pipelines · RBAC · SSO   │ helm  │ apps · models · MCPs │
            │ SQLite state             │kubectl└──────────────────────┘
            └──────────────────────────┘
```

| Directory | What's inside |
|-----------|---------------|
| [`backend/`](backend/) | FastAPI service: routers, services, the pipeline engine, auth |
| [`frontend/`](frontend/) | React + TypeScript UI |
| [`mcp/`](mcp/) | MCP server exposing the platform API to AI agents |
| [`Installation/`](Installation/) | Kubernetes installer, core bundle and the app catalog (`apps/`) |
| [`docs/`](docs/) | Architecture, API, UI and catalog documentation |

## Quick start

### Install on a server or VM

The installer sets up Kubernetes (kubeadm), the core services (Zot registry, gateway, storage, Keycloak) and the
platform itself. See the [Installation manual](Installation/INSTALLATION_USER_MANUAL.md) for prerequisites
and registry modes.

```bash
# 1. Kubernetes (Ubuntu/Debian)
sudo ./Installation/install-k8s.sh

# 2. Build the core bundle
./Installation/create-core-bundle.sh            # writes Installation/dist/CoreBundle*.tar.gz

# 3. Run the interactive install wizard (asks for bundle path, registry mode, domain, SSO, ...)
cd Installation/core && sudo ./install.sh       # --help lists unattended options
```

**Platform images** are public on Docker Hub:
[`weaversoft/weaverai_platform-backend`](https://hub.docker.com/r/weaversoft/weaverai_platform-backend) and
[`weaversoft/weaverai_platform-frontend`](https://hub.docker.com/r/weaversoft/weaverai_platform-frontend).
In **InternetAccess** registry mode the installer pulls them directly. For the **Zot** or **YourRegistry** modes,
run `./Installation/fetch-platform-images.sh` before building the core bundle so they are mirrored into your registry.

Configuration is done with environment variables. The most common ones:

| Variable | Purpose | Default |
|----------|---------|---------|
| `WEAVERAI_REGISTRY_HOST` | OCI registry host that images are pulled from and pushed to | `weaverai-registry.local` |
| `WEAVERAI_PUBLIC_REGISTRY` | Public registry for the platform images (InternetAccess mode, `fetch-platform-images.sh`) | `docker.io/weaversoft` |
| `BACKUP_FLAG`, `SKILLS_FLAG`, `ASSISTANT_FLAG`, `APPPILOT_FLAG` | Turn optional subsystems on | off |

The full list is in [docs/architecture/feature-flags.md](docs/architecture/feature-flags.md).

### Run locally for development

```bash
# Backend (Python 3.11)
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --host 0.0.0.0 --port 9000 --reload

# Frontend (Node 18+), in a second terminal
cd frontend
npm ci
npm run dev
```

## Documentation

- [Documentation index](docs/README.md)
- [Installation manual](Installation/INSTALLATION_USER_MANUAL.md)
- [Backend developer guide](backend/README.md)
- [MCP server](mcp/README.md)

## Community and support

- **Questions and ideas**: [GitHub Discussions](https://github.com/weaversoftio/weaverai-platform/discussions)
- **Bugs and feature requests**: [GitHub Issues](https://github.com/weaversoftio/weaverai-platform/issues)
- **Security issues**: please report them privately. See [SECURITY.md](SECURITY.md).
- **Commercial support, enterprise features and professional services** are available from Weaversoft, the
  company behind WeaverAI Platform.

## Contact us

| Role | Name |
|------|------|
| CEO | Assaf Shaikevich |
| Sales | Limor Rozilio |

- **Website**: <https://weaverai.marketing.weaversoft.io/>
- **LinkedIn**: [Weaversoft](https://www.linkedin.com/company/weaversoft-io/)

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md)
before opening a pull request.

## License

WeaverAI Platform is licensed under the [Apache License 2.0](LICENSE). Copyright © 2026 Weaversoft.

---

<div align="center">

Built and maintained by

<a href="https://github.com/weaversoftio">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/weaversoft-logo-white.svg">
    <img src=".github/assets/weaversoft-logo.svg" alt="Weaversoft" width="220">
  </picture>
</a>

</div>
