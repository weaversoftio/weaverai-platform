#!/usr/bin/env bash
# Build and push the combined Node+kaniko runner image used by the Gitea
# Actions runner's "kaniko" label (see ../act-runner.yaml). No CI builds
# this -- run it by hand whenever the Dockerfile changes.
#
# Usage:
#   IMAGE=weaverai-registry.local/weaverai/kaniko-node:0.1.0 ./build-and-push.sh
set -euo pipefail

REGISTRY_HOST="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"

cd "$(dirname "$0")"

: "${IMAGE:?Set IMAGE, e.g. ${REGISTRY_HOST}/weaverai/kaniko-node:0.1.0}"

docker build -t "$IMAGE" .
docker push "$IMAGE"

echo "Built and pushed $IMAGE"
