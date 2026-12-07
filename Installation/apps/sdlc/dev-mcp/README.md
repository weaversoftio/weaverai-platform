# dev-mcp

Remote MCP tool server for scaffolding, iterating on, and shipping agent-built
apps on the platform — plus S3/Garage object storage, Gitea PR/issue review,
CI build-log inspection, and internal-registry browsing, so an external agent
has one MCP connection for the whole build→ship→operate loop.

## Running tests

```bash
cd src && pip install -r requirements.txt
pip install pytest pytest-asyncio respx
cd .. && python -m pytest -q tests/
```

`fastmcp` isn't required to run the tests — `tests/conftest.py` stubs it so
tool bodies can be called directly.

## Rolling out a new version

This component has no CI pipeline of its own (the in-cluster Gitea CI that
agent-built apps use does not build this repository), so a new version is
built and rolled out by hand:

1. **Build + push the image:**
   ```bash
   IMAGE=weaverai-registry.local/weaverai/dev-mcp:0.2.0 ./build.sh
   ```

2. **Publish a new version of the `dev-mcp` MCP Store entry**, bumping the
   image and (if applicable) the tool inventory. `version` must be a new
   semver — the backend rejects re-publishing an existing name+version.

   **Include the full `env` block below, unchanged.** Reinstalling renders
   the deployment *entirely* from the newly published manifest — it does
   not merge with the previous install's env — so omitting `env` here would
   wipe `WAIP_TOKEN`/`GITEA_URL`/etc. on the next install and break dev-mcp
   outright. This is the exact `env` list `run_dev_mcp_bootstrap_once`
   (`backend/app/main.py`) builds at first-install time, referencing the
   same `dev-mcp-secrets` k8s Secret created back then:
   ```bash
   curl -sS -X POST "$WAIP_BASE_URL/api/mcp/publish" \
     -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
     -d '{
       "name": "dev-mcp",
       "version": "0.2.0",
       "manifest": {
         "kind": "http",
         "transport": "http",
         "image": "weaverai-registry.local/weaverai/dev-mcp:0.2.0",
         "env": [
           {"name": "WAIP_TOKEN", "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "WAIP_TOKEN"}}},
           {"name": "GITEA_ADMIN_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "GITEA_ADMIN_PASSWORD"}}},
           {"name": "REGISTRY_USERNAME", "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "REGISTRY_USERNAME"}}},
           {"name": "REGISTRY_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "REGISTRY_PASSWORD"}}},
           {"name": "GITEA_ADMIN_USER", "value": "<same value as settings.dev_mcp_gitea_admin_user>"},
           {"name": "GITEA_URL", "value": "<same value as settings.dev_mcp_gitea_url>"},
           {"name": "WAIP_BASE_URL", "value": "http://weaverai-platform-backend.platform.svc:9000"},
           {"name": "PLATFORM_BASE_DOMAIN", "value": "<same value as settings.platform_base_domain>"}
         ],
         "allowed_roles": ["admin"]
       }
     }'
   ```
   Fill in the three `<...>` placeholders from the running backend's actual
   config (`GET /api/config` or the deployed env) — they must match what was
   used at bootstrap, not be re-derived or guessed. Keep `REGISTRY_USERNAME` /
   `REGISTRY_PASSWORD` keys on `dev-mcp-secrets` in sync with Zot (required for
   kaniko push and dev-mcp registry tools against authenticated registries).

3. **Reinstall to actually roll out the new image** (publishing alone only
   marks `upgrade_available`; this is what applies it and re-runs pod-side
   tool introspection):
   ```bash
   curl -sS -X POST "$WAIP_BASE_URL/api/mcp/dev-mcp/install" \
     -H "Authorization: Bearer $ADMIN_TOKEN"
   ```

4. **Confirm the new tools showed up** in the MCP Store's dev-mcp detail
   page (Tools tab), or force a re-check without reinstalling:
   ```bash
   curl -sS -X POST "$WAIP_BASE_URL/api/mcp/dev-mcp/refresh-tools" \
     -H "Authorization: Bearer $ADMIN_TOKEN"
   ```

`$ADMIN_TOKEN` needs the `admin` role (a user JWT or a `wpat_...` service
token minted with the admin role) — separate from dev-mcp's own internal
`WAIP_TOKEN`, which is scoped to calling `/api/dev-apps` and
`/api/components/*` on agents' behalf, not to publishing MCP Store entries.
