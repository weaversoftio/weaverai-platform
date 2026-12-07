#!/usr/bin/env bash
# Apply Keycloak OIDC settings to an existing weaverai-platform-backend deployment.
set -euo pipefail

NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
KEYCLOAK_OIDC_ENV_FILE="${KEYCLOAK_OIDC_ENV_FILE:-}"
PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME:-}"
API_HOSTNAME="${API_HOSTNAME:-}"
KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME:-}"
GATEWAY_SCHEME="${GATEWAY_SCHEME:-http}"
BACKEND_DEPLOYMENT="${BACKEND_DEPLOYMENT:-weaverai-platform-backend}"
LOCAL_LOGIN_ENABLED="${WEAVERAI_LOCAL_LOGIN_ENABLED:-true}"

log() { echo "[WeaverAI-OIDC] $*"; }
die() { echo "[WeaverAI-OIDC][ERROR] $*" >&2; exit 1; }

[[ -n "${KEYCLOAK_OIDC_ENV_FILE}" ]] || die "KEYCLOAK_OIDC_ENV_FILE is required"
[[ -f "${KEYCLOAK_OIDC_ENV_FILE}" ]] || die "Keycloak OIDC env file missing: ${KEYCLOAK_OIDC_ENV_FILE}"

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"

# shellcheck disable=SC1090
source "${KEYCLOAK_OIDC_ENV_FILE}"

platform_host="${PLATFORM_HOSTNAME#http://}"
platform_host="${platform_host#https://}"
platform_host="${platform_host%%/*}"
platform_host="${platform_host%%:*}"

api_host="${API_HOSTNAME#http://}"
api_host="${api_host#https://}"
api_host="${api_host%%/*}"
api_host="${api_host%%:*}"

kc_host="${KEYCLOAK_HOSTNAME#http://}"
kc_host="${kc_host#https://}"
kc_host="${kc_host%%/*}"
kc_host="${kc_host%%:*}"

cors_origins="$(
  {
    [[ -n "${platform_host}" ]] && echo "http://${platform_host}" && echo "https://${platform_host}"
    [[ -n "${api_host}" ]] && echo "http://${api_host}" && echo "https://${api_host}"
    [[ -n "${kc_host}" ]] && echo "http://${kc_host}" && echo "https://${kc_host}"
  } | awk 'NF && !seen[$0]++' | paste -sd',' -
)"

kubectl get deployment "${BACKEND_DEPLOYMENT}" -n "${NAMESPACE}" >/dev/null 2>&1 \
  || die "Deployment ${NAMESPACE}/${BACKEND_DEPLOYMENT} not found — is WeaverAI installed?"

log "Applying OIDC env vars to ${BACKEND_DEPLOYMENT}..."
oidc_env=(
  KEYCLOAK_ISSUER_URL="${KEYCLOAK_ISSUER_URL}"
  KEYCLOAK_INTERNAL_ISSUER_URL="${KEYCLOAK_INTERNAL_ISSUER_URL:-http://keycloak.platform.svc.cluster.local/realms/weaverai}"
  KEYCLOAK_CLIENT_ID="${KEYCLOAK_CLIENT_ID:-platform}"
  KEYCLOAK_CLIENT_SECRET="${KEYCLOAK_CLIENT_SECRET}"
  OIDC_REDIRECT_URI="${OIDC_REDIRECT_URI}"
  SESSION_SECRET_KEY="${SESSION_SECRET_KEY}"
  WEAVERAI_LOCAL_LOGIN_ENABLED="${LOCAL_LOGIN_ENABLED}"
)
# platform-admin-svc secret: written by the realm bootstrap (bootstrap-realm.sh);
# optional for env files that do not carry it.
if [[ -n "${KEYCLOAK_ADMIN_SVC_SECRET:-}" ]]; then
  oidc_env+=(KEYCLOAK_ADMIN_SVC_SECRET="${KEYCLOAK_ADMIN_SVC_SECRET}")
fi
kubectl set env deployment/"${BACKEND_DEPLOYMENT}" -n "${NAMESPACE}" "${oidc_env[@]}" >/dev/null

if [[ -n "${cors_origins}" ]]; then
  log "Updating backend CORS origins..."
  kubectl set env deployment/"${BACKEND_DEPLOYMENT}" -n "${NAMESPACE}" \
    CORS_ORIGINS="${cors_origins}" >/dev/null
fi

kubectl rollout status deployment/"${BACKEND_DEPLOYMENT}" -n "${NAMESPACE}" --timeout=300s
log "WeaverAI backend configured for Keycloak SSO."
