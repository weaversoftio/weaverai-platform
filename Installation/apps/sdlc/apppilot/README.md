# AppPilot (sdlc)

Remote MCP tool server for the **AppPilot app lifecycle** — create, build,
deploy, update (via workspace edit + commit), and delete custom apps on the
platform. Lifecycle-only: alongside (not a replacement for)
[`Installation/apps/sdlc/dev-mcp`](../dev-mcp/), which keeps the broader
S3 / registry / PR-review surface.

All platform calls go through `/api/apppilot/...` (never `/api/components` or
`/api/dev-apps`).

## Tool inventory

| Tool | Purpose |
|------|---------|
| `app_create` | Create Gitea repo (org must already exist), seed template + CI, set secrets, scaffold, initial push |
| `app_list` | List AppPilot apps |
| `app_status` | Install / runtime status |
| `app_logs` | Pod logs |
| `app_deploy` | Scaffold (if needed) + install/upgrade a pre-built image |
| `app_build` | Empty commit + push to trigger CI, then watch the run |
| `app_delete` | Delete catalog entry + Gitea repo |
| `ci_status` / `ci_logs` / `ci_run_watch` | Gitea Actions visibility |
| `list_files` / `read_file` / `write_file` / `edit_file` / `commit_and_push` | Workspace edit path |

There is **no** `app_update` tool. To update an app: `write_file` / `edit_file`,
then `commit_and_push` (triggers CI). There is also no `run_bash` or
`export_archive`.

## Running tests

```bash
cd src && pip install -r requirements.txt
pip install pytest pytest-asyncio respx
cd .. && python -m pytest -q tests/
```

`fastmcp` isn't required to run the tests — `tests/conftest.py` stubs it so
tool bodies can be called directly.

## Build / push image

```bash
IMAGE=weaverai-registry.local/weaverai/apppilot:0.1.0 ./build.sh
```

## Install / roll out

MCP Store packaging and deploy runbook live under the catalog entry — see
[`Installation/apps/mcp/apppilot/README.md`](../../mcp/apppilot/README.md).
