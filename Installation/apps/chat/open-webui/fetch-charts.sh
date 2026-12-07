#!/usr/bin/env bash
# Pin and download the Open WebUI Helm chart for offline bundles.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHART_VERSION="${OPEN_WEBUI_CHART_VERSION:-14.6.0}"
REPO_NAME="open-webui"
REPO_URL="https://open-webui.github.io/helm-charts"

helm repo add "${REPO_NAME}" "${REPO_URL}" 2>/dev/null || true
helm repo update "${REPO_NAME}"

OUT="${SCRIPT_DIR}/chart-${CHART_VERSION}.tgz"
helm pull "${REPO_NAME}/open-webui" --version "${CHART_VERSION}" -d "${SCRIPT_DIR}"

PULLED="${SCRIPT_DIR}/open-webui-${CHART_VERSION}.tgz"
if [[ -f "${PULLED}" ]]; then
  mv -f "${PULLED}" "${OUT}"
fi

echo "Chart ready: ${OUT} (app $(helm show chart "${OUT}" | awk '/^appVersion:/ {print $2}'))"
