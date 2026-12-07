#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
VALIDATE_ONLY="${VALIDATE_ONLY:-false}"
GATEWAY_HOSTNAME="${GATEWAY_HOSTNAME:-*.example.com}"
ENABLE_GATEWAY_TLS="${ENABLE_GATEWAY_TLS:-false}"
GATEWAY_TLS_SECRET_NAME="${GATEWAY_TLS_SECRET_NAME:-tls-certificate}"
GATEWAY_TLS_CERT_FILE="${GATEWAY_TLS_CERT_FILE:-}"
GATEWAY_TLS_KEY_FILE="${GATEWAY_TLS_KEY_FILE:-}"
GATEWAY_TLS_CA_BUNDLE_FILE="${GATEWAY_TLS_CA_BUNDLE_FILE:-}"
VALUES_FILE="${VALUES_FILE:-${SCRIPT_DIR}/values.yaml}"
GATEWAY_FILE="${GATEWAY_FILE:-${SCRIPT_DIR}/gateway.yaml}"
GATEWAY_CRD_FILE="${GATEWAY_CRD_FILE:-${SCRIPT_DIR}/CustomResourceDefinition.yaml}"
CLIENT_POLICY_FILE="${CLIENT_POLICY_FILE:-${SCRIPT_DIR}/ClientSettingsPolicy.yaml}"
CHART_FILE="${CHART_FILE:-}"

log() { echo "[Gateway-Fabric] $*"; }
die() { echo "[Gateway-Fabric][ERROR] $*" >&2; exit 1; }

validate_pem_inputs() {
    local cert_content key_content
    cert_content="$(<"${GATEWAY_TLS_CERT_FILE}")"
    key_content="$(<"${GATEWAY_TLS_KEY_FILE}")"
    [[ "${cert_content}" == *"BEGIN CERTIFICATE"* ]] || die "TLS certificate file does not look like PEM: ${GATEWAY_TLS_CERT_FILE}"
    if [[ "${key_content}" != *"BEGIN PRIVATE KEY"* && "${key_content}" != *"BEGIN RSA PRIVATE KEY"* && "${key_content}" != *"BEGIN EC PRIVATE KEY"* ]]; then
        die "TLS private key file does not look like PEM: ${GATEWAY_TLS_KEY_FILE}"
    fi
}

strip_https_listener() {
    local gateway_file="$1"
    local tmp_file
    tmp_file="$(mktemp)"

    awk '
        BEGIN { skip=0 }
        /^  - name: / {
            if ($0 ~ /^  - name: https([[:space:]]|$)/) {
                skip=1
                next
            }
            if (skip == 1) {
                skip=0
            }
        }
        skip == 0 { print }
    ' "${gateway_file}" > "${tmp_file}"

    mv "${tmp_file}" "${gateway_file}"
}

if [[ -z "${CHART_FILE}" ]]; then
    shopt -s nullglob
    _charts=("${SCRIPT_DIR}"/*.tgz)
    shopt -u nullglob
    if [[ "${#_charts[@]}" -gt 0 ]]; then
        CHART_FILE="${_charts[0]}"
    fi
fi

[[ -n "${CHART_FILE}" ]] || die "No chart .tgz found in ${SCRIPT_DIR}"
[[ -f "${VALUES_FILE}" ]] || die "Missing values file: ${VALUES_FILE}"
[[ -f "${GATEWAY_FILE}" ]] || die "Missing gateway file: ${GATEWAY_FILE}"
[[ -f "${GATEWAY_CRD_FILE}" ]] || die "Missing Gateway CRD file: ${GATEWAY_CRD_FILE}"
[[ -f "${CLIENT_POLICY_FILE}" ]] || die "Missing ClientSettingsPolicy file: ${CLIENT_POLICY_FILE}"

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    log "Validation successful."
    exit 0
fi

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v helm >/dev/null 2>&1 || die "helm is required"

kubectl get ns "${NAMESPACE}" >/dev/null 2>&1 || kubectl create ns "${NAMESPACE}"

kubectl apply -f "${GATEWAY_CRD_FILE}"

helm upgrade --install nginx-gateway-fabric "${CHART_FILE}" \
  -f "${VALUES_FILE}" \
  -n "${NAMESPACE}" \
  --create-namespace \
  --timeout 10m

if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
    tls_cert_for_secret="${GATEWAY_TLS_CERT_FILE}"
    [[ -f "${GATEWAY_TLS_CERT_FILE}" ]] || die "TLS cert file not found: ${GATEWAY_TLS_CERT_FILE}"
    [[ -f "${GATEWAY_TLS_KEY_FILE}" ]] || die "TLS key file not found: ${GATEWAY_TLS_KEY_FILE}"
    validate_pem_inputs
    if [[ -n "${GATEWAY_TLS_CA_BUNDLE_FILE}" ]]; then
        [[ -f "${GATEWAY_TLS_CA_BUNDLE_FILE}" ]] || die "TLS CA bundle file not found: ${GATEWAY_TLS_CA_BUNDLE_FILE}"
        ca_content="$(<"${GATEWAY_TLS_CA_BUNDLE_FILE}")"
        [[ "${ca_content}" == *"BEGIN CERTIFICATE"* ]] || die "TLS CA bundle does not look like PEM: ${GATEWAY_TLS_CA_BUNDLE_FILE}"
        tls_cert_for_secret="$(mktemp)"
        {
            cat "${GATEWAY_TLS_CERT_FILE}"
            echo
            cat "${GATEWAY_TLS_CA_BUNDLE_FILE}"
            echo
        } > "${tls_cert_for_secret}"
    fi
    kubectl create secret tls "${GATEWAY_TLS_SECRET_NAME}" \
      -n "${NAMESPACE}" \
      --cert="${tls_cert_for_secret}" \
      --key="${GATEWAY_TLS_KEY_FILE}" \
      --dry-run=client -o yaml | kubectl apply -f -
    if [[ "${tls_cert_for_secret}" != "${GATEWAY_TLS_CERT_FILE}" ]]; then
        rm -f "${tls_cert_for_secret}"
    fi
    log "Configured TLS secret ${GATEWAY_TLS_SECRET_NAME}"
fi

TMP_GATEWAY="$(mktemp)"
cp "${GATEWAY_FILE}" "${TMP_GATEWAY}"
sed -i "s|{{GATEWAY_HOSTNAME}}|${GATEWAY_HOSTNAME}|g" "${TMP_GATEWAY}"
if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
    sed -i "s|name: tls-certificate|name: ${GATEWAY_TLS_SECRET_NAME}|g" "${TMP_GATEWAY}"
else
    strip_https_listener "${TMP_GATEWAY}"
fi
kubectl apply -f "${TMP_GATEWAY}" -n "${NAMESPACE}"
rm -f "${TMP_GATEWAY}"

NGINX_PROXY_HTTP1="${SCRIPT_DIR}/NginxProxy-disable-http2.yaml"
if [[ -f "${NGINX_PROXY_HTTP1}" ]]; then
    # NginxProxy is cluster-scoped; NGF 1.5.x applies it via GatewayClass parametersRef (not Gateway).
    kubectl apply -f "${NGINX_PROXY_HTTP1}"
    kubectl patch gatewayclass nginx --type=merge -p "$(cat <<'PATCH'
{"spec":{"parametersRef":{"group":"gateway.nginx.org","kind":"NginxProxy","name":"weaverai-gateway-disable-http2"}}}
PATCH
)" || log "Warning: could not attach NginxProxy to GatewayClass (SSO may return 421)"
fi

kubectl apply -f "${CLIENT_POLICY_FILE}" -n "${NAMESPACE}"
kubectl rollout status deployment/nginx-gateway-fabric -n "${NAMESPACE}" --timeout=300s
log "Installation complete."
