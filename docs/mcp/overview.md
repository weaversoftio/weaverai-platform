# MCP Server (`waip-mcp`) — Overview

The WeaverAI Platform ships a stdio MCP server (`mcp/`, package `waip-mcp`) that wraps the WAIP REST API as MCP tools, so an agent can drive the platform — clusters, component installs, inference deploys, S3, skills, admin management — without screen-driving the UI.

## Read the source docs, not this page

This page is a pointer, not a duplicate. The full tool inventory, both auth modes (`WAIP_TOKEN` long-lived service token vs. interactive `auth_login`/`auth_logout`), env vars, and end-to-end usage recipes (install-and-verify, deploy a vLLM model, S3 upload/download, kubeconfig export, coverage-audit codegen) already live in:

- `mcp/README.md` — install, configure, tool groups, usage recipes, test/codegen commands.
- `mcp/docs/AGENT_CONTROL.md` — architecture diagram, both auth modes in depth, full end-to-end recipes, backend additions (service tokens, S3 discovery, kubeconfig export) and security notes.

Read those two files for anything beyond "what is this and where do I look."

## Don't confuse this with `dev-mcp`

This repository contains a **second, unrelated** MCP server: `dev-mcp` (`Installation/apps/sdlc/dev-mcp/`). It is a **remote HTTP** MCP server for **scaffolding and publishing agent-built apps** (project scaffolding, Gitea operations, CI status/logs, container registry inspection, S3 object operations against the platform's own infra) — a developer-tooling surface, not a WAIP control-plane client. It is documented separately in its own component docs.

In short:

| | `waip-mcp` (this page) | `dev-mcp` |
|---|---|---|
| Location | `mcp/` | `Installation/apps/sdlc/dev-mcp/` |
| Transport | stdio | remote HTTP |
| Purpose | Drive the WeaverAI Platform itself via its REST API | Scaffold/publish agent-built apps; CI/registry/Gitea/S3 dev operations |

## See also

- `mcp/README.md`
- `mcp/docs/AGENT_CONTROL.md`
- `docs/mcp/tool-domains.md` — table mapping each MCP tool file to the backend router(s) it wraps
