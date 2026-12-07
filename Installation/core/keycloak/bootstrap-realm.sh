#!/usr/bin/env bash
# Bootstrap weaverai realm, OIDC clients, and platform roles via Keycloak Admin REST API.
set -euo pipefail

KEYCLOAK_URL="${KEYCLOAK_URL:-http://keycloak.platform.svc.cluster.local:80}"
KEYCLOAK_ADMIN_USER="${KEYCLOAK_ADMIN_USER:-admin}"
KEYCLOAK_ADMIN_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD:?KEYCLOAK_ADMIN_PASSWORD required}"
REALM="${KEYCLOAK_REALM:-weaverai}"
OIDC_REDIRECT_URI="${OIDC_REDIRECT_URI:?OIDC_REDIRECT_URI required}"
PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME:-weaverai.io}"
GATEWAY_SCHEME="${GATEWAY_SCHEME:-http}"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
SECRET_NAME="${KEYCLOAK_OIDC_SECRET_NAME:-weaverai-keycloak-oidc}"

log() { echo "[Keycloak-Bootstrap] $*"; }
die() { echo "[Keycloak-Bootstrap][ERROR] $*" >&2; exit 1; }

rand_secret() { openssl rand -base64 32 | tr -d '/+=' | head -c 43; }

admin_token() {
  local resp
  resp="$(curl -sf -X POST "${KEYCLOAK_URL}/realms/master/protocol/openid-connect/token" \
    -d "grant_type=password" \
    -d "client_id=admin-cli" \
    -d "username=${KEYCLOAK_ADMIN_USER}" \
    -d "password=${KEYCLOAK_ADMIN_PASSWORD}")" || return 1
  echo "${resp}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])"
}

api() {
  local method="$1" path="$2" body="${3:-}"
  local token="$4"
  if [[ -n "${body}" ]]; then
    curl -sf -X "${method}" "${KEYCLOAK_URL}${path}" \
      -H "Authorization: Bearer ${token}" \
      -H "Content-Type: application/json" \
      -d "${body}"
  else
    curl -sf -X "${method}" "${KEYCLOAK_URL}${path}" \
      -H "Authorization: Bearer ${token}"
  fi
}

realm_exists() {
  local token="$1"
  curl -sf -o /dev/null -H "Authorization: Bearer ${token}" "${KEYCLOAK_URL}/admin/realms/${REALM}" 2>/dev/null
}

create_realm() {
  local token="$1"
  api POST "/admin/realms" "$(cat <<EOF
{"realm":"${REALM}","enabled":true,"displayName":"WeaverAI","loginWithEmailAllowed":true,"registrationAllowed":false}
EOF
)" "${token}" >/dev/null 2>&1 || true
}

ensure_client() {
  local token="$1" client_id="$2" secret="$3" redirect_uris="$4" service_account="${5:-false}"
  local existing uuid payload
  existing="$(api GET "/admin/realms/${REALM}/clients?clientId=${client_id}" "" "${token}" 2>/dev/null || echo '[]')"
  uuid="$(echo "${existing}" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d[0]['id'] if d else '')" 2>/dev/null || true)"

  if [[ "${service_account}" == "true" ]]; then
    payload="$(python3 -c "
import json
print(json.dumps({
  'clientId': '${client_id}',
  'enabled': True,
  'protocol': 'openid-connect',
  'publicClient': False,
  'secret': '${secret}',
  'serviceAccountsEnabled': True,
  'standardFlowEnabled': False,
  'directAccessGrantsEnabled': False,
  'attributes': {'pkce.code.challenge.method': 'S256'},
}))")"
  else
    payload="$(python3 -c "
import json
print(json.dumps({
  'clientId': '${client_id}',
  'enabled': True,
  'protocol': 'openid-connect',
  'publicClient': False,
  'secret': '${secret}',
  'redirectUris': json.loads('${redirect_uris}'),
  'webOrigins': ['${GATEWAY_SCHEME}://${PLATFORM_HOSTNAME}', '*'],
  'standardFlowEnabled': True,
  'directAccessGrantsEnabled': False,
  # logout sends post_logout_redirect_uri=<origin>; without this Keycloak falls back to
  # redirectUris (callback only) and shows \"Invalid redirect uri\"
  'attributes': {
    'pkce.code.challenge.method': 'S256',
    'post.logout.redirect.uris': '${GATEWAY_SCHEME}://${PLATFORM_HOSTNAME}##${GATEWAY_SCHEME}://${PLATFORM_HOSTNAME}/*',
  },
}))")"
  fi

  if [[ -n "${uuid}" ]]; then
    api PUT "/admin/realms/${REALM}/clients/${uuid}" "${payload}" "${token}" >/dev/null
  else
    api POST "/admin/realms/${REALM}/clients" "${payload}" "${token}" >/dev/null
    existing="$(api GET "/admin/realms/${REALM}/clients?clientId=${client_id}" "" "${token}")"
    uuid="$(echo "${existing}" | python3 -c "import sys,json; print(json.load(sys.stdin)[0]['id'])")"
  fi
  echo "${uuid}"
}

ensure_client_role() {
  local token="$1" client_uuid="$2" role="$3"
  if ! api GET "/admin/realms/${REALM}/clients/${client_uuid}/roles/${role}" "" "${token}" >/dev/null 2>&1; then
    api POST "/admin/realms/${REALM}/clients/${client_uuid}/roles" "{\"name\":\"${role}\"}" "${token}" >/dev/null
  fi
}

log "Waiting for Keycloak admin API at ${KEYCLOAK_URL}..."
token=""
for _ in $(seq 1 60); do
  token="$(admin_token 2>/dev/null || true)"
  [[ -n "${token}" ]] && break
  sleep 5
done
[[ -n "${token}" ]] || die "Could not obtain Keycloak admin token"

if ! realm_exists "${token}"; then
  log "Creating realm ${REALM}..."
  create_realm "${token}"
fi

platform_secret="$(rand_secret)"
admin_svc_secret="$(rand_secret)"
session_secret="$(openssl rand -hex 32)"
redirect_json="$(python3 -c "import json; print(json.dumps(['${OIDC_REDIRECT_URI}']))")"

log "Ensuring OIDC clients..."
platform_uuid="$(ensure_client "${token}" "platform" "${platform_secret}" "${redirect_json}" "false")"
admin_uuid="$(ensure_client "${token}" "platform-admin-svc" "${admin_svc_secret}" "[]" "true")"

for role in admin viewer; do
  ensure_client_role "${token}" "${platform_uuid}" "${role}"
done

issuer_host="${KEYCLOAK_HOSTNAME:-auth.example.com}"
issuer_host="${issuer_host#http://}"
issuer_host="${issuer_host#https://}"
issuer_host="${issuer_host%%/*}"
issuer_host="${issuer_host%%:*}"

discover_issuer_url() {
  local discovered=""
  if [[ -n "${KEYCLOAK_URL:-}" ]]; then
    local curl_args=(-sf "${KEYCLOAK_URL}/realms/${REALM}/.well-known/openid-configuration")
    if [[ -n "${issuer_host}" ]]; then
      curl_args+=(-H "Host: ${issuer_host}" -H "X-Forwarded-Host: ${issuer_host}")
    fi
    if [[ -n "${GATEWAY_SCHEME:-}" ]]; then
      curl_args+=(-H "X-Forwarded-Proto: ${GATEWAY_SCHEME}")
    fi
    discovered="$(curl "${curl_args[@]}" 2>/dev/null \
      | python3 -c "import sys,json; print(json.load(sys.stdin).get('issuer','').rstrip('/'))" 2>/dev/null || true)"
  fi
  if [[ -n "${discovered}" ]]; then
    echo "${discovered}"
  else
    echo "${GATEWAY_SCHEME}://${issuer_host}/realms/${REALM}"
  fi
}

KEYCLOAK_ISSUER_URL="$(discover_issuer_url)"
KEYCLOAK_INTERNAL_ISSUER_URL="${KEYCLOAK_INTERNAL_ISSUER_URL:-http://keycloak.${NAMESPACE}.svc.cluster.local/realms/${REALM}}"

log "Using issuer URL: ${KEYCLOAK_ISSUER_URL}"

kubectl create secret generic "${SECRET_NAME}" -n "${NAMESPACE}" \
  --from-literal=KEYCLOAK_CLIENT_SECRET="${platform_secret}" \
  --from-literal=KEYCLOAK_ADMIN_SVC_SECRET="${admin_svc_secret}" \
  --from-literal=SESSION_SECRET_KEY="${session_secret}" \
  --dry-run=client -o yaml | kubectl apply -f -

env_file="${1:-}"
if [[ -n "${env_file}" ]]; then
  cat > "${env_file}" <<EOF
KEYCLOAK_ISSUER_URL=${KEYCLOAK_ISSUER_URL}
KEYCLOAK_INTERNAL_ISSUER_URL=${KEYCLOAK_INTERNAL_ISSUER_URL}
KEYCLOAK_CLIENT_ID=platform
KEYCLOAK_CLIENT_SECRET=${platform_secret}
KEYCLOAK_ADMIN_SVC_SECRET=${admin_svc_secret}
OIDC_REDIRECT_URI=${OIDC_REDIRECT_URI}
SESSION_SECRET_KEY=${session_secret}
EOF
fi

log "Realm ${REALM} ready. Issuer: ${KEYCLOAK_ISSUER_URL}"
