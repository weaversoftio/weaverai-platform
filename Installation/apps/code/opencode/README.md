# opencode

[OpenCode](https://opencode.ai) is an open-source, provider-agnostic AI coding
agent. This catalog component runs `opencode web` — the browser-based UI — as a
headless server bound to `0.0.0.0` and serves it through the platform Gateway.

## Install

Install from the **Code** category in the UI (or via `components_install`).
At minimum you must set:

- **`OPENCODE_SERVER_PASSWORD`** — HTTP basic-auth password for the web UI
  (username defaults to `opencode`; opencode refuses to listen on a non-local
  interface without a password set).
- **one provider API key** — e.g. `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`.
  Any env var opencode understands can be added by editing the component's
  `extraEnvVars` in `values.yaml`.

`HTTPROUTE_HOSTNAME` defaults to `opencode.example.com` — override
per install.

## Data

State (config, auth, sessions) and projects both live on a single PVC
(`opencode-data-v1`, 20Gi, mayastor) mounted at `/root` and `/workspace`.
Sessions and project files survive reinstalls; the PVC is intentionally **not**
deleted on uninstall. The web UI creates/opens projects under `/workspace`.

## Zot bundle

The image is `weaverai-registry.local/anomalyco/opencode:latest` (upstream
`ghcr.io/anomalyco/opencode`). `Installation/prepare-apps-images.sh` mirrors it into
`image.tar`, and `create-zot-bundle.sh --with-apps` ships it — no extra wiring
needed.

## Notes

- Image is pinned to the `latest` tag — re-run
  `Installation/prepare-apps-images.sh` (or `FORCE=1`) when you want to refresh the
  bundle's opencode image.
- opencode can also act as an MCP server; that is *not* what this component
  does — it is the standalone web coding agent.
