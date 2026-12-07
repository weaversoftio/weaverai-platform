#!/usr/bin/env bash
# Build and push dev-mcp's own image. There is no CI wired up for this yet
# (this monorepo is not built by the in-cluster Gitea CI that agent-built
# apps use for their .gitea/workflows/ci.yml -- that mechanism doesn't reach
# this monorepo at all) -- run this by hand whenever devmcp/ source changes.
#
# Usage:
#   IMAGE=weaverai-registry.local/weaverai/dev-mcp:0.2.0 ./build.sh
#
# After it pushes, redeploy the running dev-mcp component so the cluster
# actually picks up the new image -- see README.md's "Rolling out a new
# version" section for the publish/install API calls that does.
set -euo pipefail

REGISTRY_HOST="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"

cd "$(dirname "$0")/src"

: "${IMAGE:?Set IMAGE, e.g. ${REGISTRY_HOST}/weaverai/dev-mcp:0.2.0}"

docker build -t "$IMAGE" .
docker push "$IMAGE"

echo "Built and pushed $IMAGE"
