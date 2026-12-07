#!/usr/bin/env bash
# Build and push apppilot's own image. There is no CI wired up for this yet
# (this monorepo is not built by the in-cluster Gitea CI that agent-built
# apps use for their .gitea/workflows/ci.yml) — run this by hand whenever
# apppilot/ source changes.
#
# Usage:
#   IMAGE=weaverai-registry.local/weaverai/apppilot:0.1.0 ./build.sh
#
# After it pushes, redeploy via Installation/apps/mcp/apppilot (see README).
set -euo pipefail

REGISTRY_HOST="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"

cd "$(dirname "$0")/src"

: "${IMAGE:?Set IMAGE, e.g. ${REGISTRY_HOST}/weaverai/apppilot:0.1.0}"

docker build -t "$IMAGE" .
docker push "$IMAGE"

echo "Built and pushed $IMAGE"
