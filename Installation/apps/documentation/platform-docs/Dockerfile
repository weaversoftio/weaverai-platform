# Build context MUST be the repo root, e.g.:
#   docker build -f Installation/apps/documentation/platform-docs/Dockerfile \
#     -t weaverai-registry.local/weaverai/platform-docs:0.1.3 .
#
# This mirrors the exact repo-relative paths that docs/**/*.md link to (backend/README.md,
# individual component pipeline.yaml files, etc.) so those relative links resolve
# correctly inside the built static site. Only files actually linked from docs/ are staged —
# not the whole repo — to keep the image lean and avoid publishing anything unreviewed.

FROM python:3.12-slim AS build
RUN pip install --no-cache-dir mkdocs==1.6.* mkdocs-material==9.*
WORKDIR /site
COPY Installation/apps/documentation/platform-docs/mkdocs.yml mkdocs.yml

# The docs/ tree itself (this is the actual content being published).
COPY docs/ site-src/docs/

# Repo-root reference files linked from docs/.
COPY backend/README.md site-src/backend/README.md
COPY backend/app/main.py site-src/backend/app/main.py
COPY mcp/README.md site-src/mcp/README.md
COPY mcp/docs/AGENT_CONTROL.md site-src/mcp/docs/AGENT_CONTROL.md
COPY Installation/INSTALLATION_USER_MANUAL.md site-src/Installation/INSTALLATION_USER_MANUAL.md
COPY Installation/core/protect-platform/README.md site-src/Installation/core/protect-platform/README.md

# Individual component pipeline.yaml/README files linked from docs/catalog/*.md tables.
COPY Installation/apps/automation/coworker/pipeline.yaml site-src/Installation/apps/automation/coworker/pipeline.yaml
COPY Installation/apps/automation/flowise/pipeline.yaml site-src/Installation/apps/automation/flowise/pipeline.yaml
COPY Installation/apps/automation/n8n/pipeline.yaml site-src/Installation/apps/automation/n8n/pipeline.yaml
COPY Installation/apps/chat/open-webui/README.md site-src/Installation/apps/chat/open-webui/README.md
COPY Installation/apps/chat/open-webui/pipeline.yaml site-src/Installation/apps/chat/open-webui/pipeline.yaml
COPY Installation/apps/code/code-server/pipeline.yaml site-src/Installation/apps/code/code-server/pipeline.yaml
COPY Installation/apps/code/gitea/pipeline.yaml site-src/Installation/apps/code/gitea/pipeline.yaml
COPY Installation/apps/database/garage/garage-env/README.md site-src/Installation/apps/database/garage/garage-env/README.md
COPY Installation/apps/database/garage/pipeline.yaml site-src/Installation/apps/database/garage/pipeline.yaml
COPY Installation/apps/database/percona-operator/pipeline.yaml site-src/Installation/apps/database/percona-operator/pipeline.yaml
COPY Installation/apps/database/percona-postgres/pipeline.yaml site-src/Installation/apps/database/percona-postgres/pipeline.yaml
COPY Installation/apps/database/qdrant/pipeline.yaml site-src/Installation/apps/database/qdrant/pipeline.yaml
COPY Installation/apps/database/redis/pipeline.yaml site-src/Installation/apps/database/redis/pipeline.yaml
COPY Installation/apps/database/velero/pipeline.yaml site-src/Installation/apps/database/velero/pipeline.yaml
COPY Installation/apps/database/wrenai/pipeline.yaml site-src/Installation/apps/database/wrenai/pipeline.yaml
COPY Installation/apps/documentation/dcs/pipeline.yaml site-src/Installation/apps/documentation/dcs/pipeline.yaml
COPY Installation/apps/documentation/platform-docs/pipeline.yaml site-src/Installation/apps/documentation/platform-docs/pipeline.yaml
COPY Installation/apps/documentation/platform-docs/README.md site-src/Installation/apps/documentation/platform-docs/README.md
COPY Installation/apps/gateway/litellm/pipeline.yaml site-src/Installation/apps/gateway/litellm/pipeline.yaml
COPY Installation/apps/gpu-operator/values.yaml site-src/Installation/apps/gpu-operator/values.yaml
COPY Installation/apps/mcp/example-echo/pipeline.yaml site-src/Installation/apps/mcp/example-echo/pipeline.yaml
COPY Installation/apps/sdlc/dev-mcp/README.md site-src/Installation/apps/sdlc/dev-mcp/README.md
COPY Installation/apps/ui-monitoring/headlamp/pipeline.yaml site-src/Installation/apps/ui-monitoring/headlamp/pipeline.yaml
COPY Installation/apps/ui-monitoring/langfuse/pipeline.yaml site-src/Installation/apps/ui-monitoring/langfuse/pipeline.yaml
COPY Installation/apps/ui-monitoring/zot/pipeline.yaml site-src/Installation/apps/ui-monitoring/zot/pipeline.yaml

# mkdocs only emits a physical site root index.html for a source file literally named
# index.md at the docs_dir root — nav order doesn't decide this, and docs/README.md can't
# just be copied there (its relative links assume it lives one level under docs_dir).
COPY Installation/apps/documentation/platform-docs/index.md site-src/index.md

RUN mkdocs build

FROM nginx:1.25-alpine
COPY --from=build /site/site /usr/share/nginx/html
# Raw markdown source tree (not the rendered HTML) at /raw/ — lets tooling (e.g. the
# platform-docs-mcp server) fetch a doc's actual markdown instead of scraping HTML.
COPY --from=build /site/site-src /usr/share/nginx/html/raw
EXPOSE 80
