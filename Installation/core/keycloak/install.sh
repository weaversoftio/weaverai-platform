#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
VALIDATE_ONLY="${VALIDATE_ONLY:-false}"
BOOTSTRAP_ONLY="${BOOTSTRAP_ONLY:-false}"
INSTALL_GATEWAY="${INSTALL_GATEWAY:-false}"
VALUES_FILE="${VALUES_FILE:-${SCRIPT_DIR}/values.yaml}"
HTTPROUTE_FILE="${HTTPROUTE_FILE:-${SCRIPT_DIR}/HTTPRoute.yaml}"
CHART_FILE="${CHART_FILE:-}"
KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME:-auth.example.com}"
API_HOSTNAME="${API_HOSTNAME:-api.example.com}"
PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME:-platform.example.com}"
GATEWAY_SCHEME="${GATEWAY_SCHEME:-http}"
KEYCLOAK_ADMIN_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD:-}"
KEYCLOAK_DB_PASSWORD="${KEYCLOAK_DB_PASSWORD:-}"
OIDC_ENV_FILE="${OIDC_ENV_FILE:-${SCRIPT_DIR}/keycloak-oidc.env}"

log() { echo "[Keycloak] $*"; }
die() { echo "[Keycloak][ERROR] $*" >&2; exit 1; }

if [[ -z "${CHART_FILE}" ]]; then
    shopt -s nullglob
    _charts=("${SCRIPT_DIR}"/keycloak-*.tgz "${SCRIPT_DIR}"/chart.tgz)
    shopt -u nullglob
    if [[ "${#_charts[@]}" -gt 0 ]]; then
        CHART_FILE="${_charts[0]}"
    fi
fi

[[ -f "${VALUES_FILE}" ]] || die "Missing values file: ${VALUES_FILE}"
[[ -f "${HTTPROUTE_FILE}" ]] || die "Missing HTTPRoute file: ${HTTPROUTE_FILE}"

if [[ "${INSTALL_GATEWAY}" != "true" ]]; then
    die "Keycloak requires Gateway-Fabric (INSTALL_GATEWAY=true). Enable Gateway in the installer."
fi

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    log "Validation successful."
    exit 0
fi

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v helm >/dev/null 2>&1 || die "helm is required"
command -v openssl >/dev/null 2>&1 || die "openssl is required"
command -v curl >/dev/null 2>&1 || die "curl is required"

load_existing_credentials() {
    local admin_b64 db_b64

    if [[ -z "${KEYCLOAK_ADMIN_PASSWORD}" ]]; then
        admin_b64="$(kubectl get secret keycloak -n "${NAMESPACE}" -o jsonpath='{.data.admin-password}' 2>/dev/null || true)"
        if [[ -n "${admin_b64}" ]]; then
            KEYCLOAK_ADMIN_PASSWORD="$(printf '%s' "${admin_b64}" | base64 -d)"
            log "Using Keycloak admin password from secret keycloak"
        fi
    fi

    if [[ -z "${KEYCLOAK_DB_PASSWORD}" ]]; then
        db_b64="$(kubectl get secret keycloak-postgresql -n "${NAMESPACE}" -o jsonpath='{.data.password}' 2>/dev/null || true)"
        if [[ -n "${db_b64}" ]]; then
            KEYCLOAK_DB_PASSWORD="$(printf '%s' "${db_b64}" | base64 -d)"
            log "Using Keycloak DB password from secret keycloak-postgresql"
        fi
    fi
}

resolve_credentials() {
    load_existing_credentials
    [[ -n "${KEYCLOAK_ADMIN_PASSWORD}" ]] || KEYCLOAK_ADMIN_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=')"
    [[ -n "${KEYCLOAK_DB_PASSWORD}" ]] || KEYCLOAK_DB_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=')"
}

normalize_platform_host() {
    local host="${PLATFORM_HOSTNAME#http://}"
    host="${host#https://}"
    host="${host%%/*}"
    host="${host%%:*}"
    echo "${host}"
}

normalize_keycloak_hostname() {
    local host="${KEYCLOAK_HOSTNAME#http://}"
    host="${host#https://}"
    host="${host%%/*}"
    host="${host%%:*}"
    echo "${host}"
}

run_bootstrap() {
    local platform_host oidc_redirect_uri kc_host
    platform_host="$(normalize_platform_host)"
    kc_host="$(normalize_keycloak_hostname)"
    [[ -n "${kc_host}" ]] || die "KEYCLOAK_HOSTNAME is required"
    oidc_redirect_uri="${GATEWAY_SCHEME}://${platform_host}/api/auth/oidc/callback"

    [[ -n "${KEYCLOAK_ADMIN_PASSWORD}" ]] || die "KEYCLOAK_ADMIN_PASSWORD is empty (set env or ensure secret keycloak exists)"

    log "Bootstrapping Keycloak realm and OIDC clients..."
    chmod +x "${SCRIPT_DIR}/bootstrap-realm.sh"

    local kc_pf_port="${KEYCLOAK_PF_PORT:-18080}"
    kubectl port-forward -n "${NAMESPACE}" "svc/keycloak" "${kc_pf_port}:80" >/dev/null 2>&1 &
    local kc_pf_pid=$!
    trap 'kill "${kc_pf_pid}" 2>/dev/null || true' RETURN

    log "Waiting for Keycloak admin API via port-forward (127.0.0.1:${kc_pf_port})..."
    local ready=false attempt
    for attempt in $(seq 1 90); do
        if curl -sf "http://127.0.0.1:${kc_pf_port}/realms/master" >/dev/null 2>&1; then
            if curl -sf -X POST "http://127.0.0.1:${kc_pf_port}/realms/master/protocol/openid-connect/token" \
                -d "grant_type=password" \
                -d "client_id=admin-cli" \
                -d "username=admin" \
                -d "password=${KEYCLOAK_ADMIN_PASSWORD}" >/dev/null 2>&1; then
                ready=true
                break
            fi
        fi
        if (( attempt % 10 == 0 )); then
            log "Still waiting for Keycloak admin API (${attempt}/90)..."
        fi
        sleep 2
    done
    [[ "${ready}" == "true" ]] || die "Keycloak admin API not reachable (check admin password and svc/keycloak)"

    KEYCLOAK_URL="http://127.0.0.1:${kc_pf_port}" \
    KEYCLOAK_HOSTNAME="${kc_host}" \
    KEYCLOAK_ADMIN_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD}" \
    OIDC_REDIRECT_URI="${oidc_redirect_uri}" \
    PLATFORM_HOSTNAME="${platform_host}" \
    GATEWAY_SCHEME="${GATEWAY_SCHEME}" \
    PLATFORM_NAMESPACE="${NAMESPACE}" \
    bash "${SCRIPT_DIR}/bootstrap-realm.sh" "${OIDC_ENV_FILE}"

    # Group → role model (idempotent). Prefer python3; skip with a warning if missing.
    if command -v python3 >/dev/null 2>&1; then
        log "Applying weaverai group/role RBAC model..."
        KEYCLOAK_URL="http://127.0.0.1:${kc_pf_port}" \
        KEYCLOAK_ADMIN_USER="${KEYCLOAK_ADMIN_USER:-admin}" \
        KEYCLOAK_ADMIN_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD}" \
        KEYCLOAK_REALM="${KEYCLOAK_REALM:-weaverai}" \
        python3 "${SCRIPT_DIR}/setup-rbac-groups.py" \
            || log "WARNING: setup-rbac-groups.py failed (realm bootstrap still OK); re-run later"
    else
        log "WARNING: python3 not found; skip setup-rbac-groups.py (see apps/_shared/skills/keycloak-user-permissions/SKILL.md)"
    fi

    kill "${kc_pf_pid}" 2>/dev/null || true
    trap - RETURN
}

apply_httproute() {
    [[ -f "${HTTPROUTE_FILE}" ]] || return 0
    local tmp_route kc_host
    kc_host="$(normalize_keycloak_hostname)"
    tmp_route="$(mktemp)"
    cp "${HTTPROUTE_FILE}" "${tmp_route}"
    sed -i "s|{{KEYCLOAK_HOSTNAME}}|${kc_host}|g" "${tmp_route}"
    kubectl apply -f "${tmp_route}" -n "${NAMESPACE}"
    rm -f "${tmp_route}"
}

install_chart() {
    [[ -n "${CHART_FILE}" ]] || die "No keycloak chart .tgz found in ${SCRIPT_DIR}"

    local kc_host keycloak_public_url tmp_values
    kc_host="$(normalize_keycloak_hostname)"
    [[ -n "${kc_host}" ]] || die "KEYCLOAK_HOSTNAME is required"
    keycloak_public_url="${GATEWAY_SCHEME}://${kc_host}"

    tmp_values="$(mktemp)"
    cp "${VALUES_FILE}" "${tmp_values}"
    sed -i "s|{{KEYCLOAK_ADMIN_PASSWORD}}|${KEYCLOAK_ADMIN_PASSWORD}|g" "${tmp_values}"
    sed -i "s|{{KEYCLOAK_DB_PASSWORD}}|${KEYCLOAK_DB_PASSWORD}|g" "${tmp_values}"
    sed -i "s|{{KEYCLOAK_PUBLIC_URL}}|${keycloak_public_url}|g" "${tmp_values}"

    kubectl get ns "${NAMESPACE}" >/dev/null 2>&1 || kubectl create ns "${NAMESPACE}"

    log "Installing Keycloak chart ${CHART_FILE}"
    helm upgrade --install keycloak "${CHART_FILE}" \
        -f "${tmp_values}" \
        -n "${NAMESPACE}" \
        --create-namespace \
        --wait \
        --timeout 20m
    rm -f "${tmp_values}"

    kubectl rollout status statefulset/keycloak -n "${NAMESPACE}" --timeout=600s 2>/dev/null \
        || kubectl rollout status deployment/keycloak -n "${NAMESPACE}" --timeout=600s
}

resolve_credentials

if [[ "${BOOTSTRAP_ONLY}" == "true" ]]; then
    kubectl get svc keycloak -n "${NAMESPACE}" >/dev/null 2>&1 \
        || die "Service keycloak not found in ${NAMESPACE} (install Keycloak first or omit --bootstrap-only)"
    apply_httproute
    run_bootstrap
    log "Bootstrap complete. OIDC env written to ${OIDC_ENV_FILE}"
    exit 0
fi

install_chart
apply_httproute
run_bootstrap

log "Installation complete. OIDC env written to ${OIDC_ENV_FILE}"
