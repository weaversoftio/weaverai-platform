#!/usr/bin/env bash
set -euo pipefail

# Standalone Keycloak installer for environments that already run WeaverAI without SSO.
# Expects a KeycloakBundle directory or .tar.gz produced by create-keycloak-bundle.sh.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANSWERS_FILE="${SCRIPT_DIR}/install-answers.env"
BUNDLE_PATH=""
BUNDLE_WORK_DIR=""
WORK_DIR=""
VALIDATE_ONLY=false
BOOTSTRAP_ONLY=false

NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
REGISTRY_MODE="${REGISTRY_MODE:-zot}"
REGISTRY_HOST="${REGISTRY_HOST:-${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}}"
# Catalog/bundle YAMLs carry this placeholder token for the registry host; it is
# rewritten to the real REGISTRY_HOST at install time. Do not change it.
REGISTRY_PLACEHOLDER="weaverai-registry.local"
REGISTRY_INSECURE="${REGISTRY_INSECURE:-false}"

PLATFORM_HOSTNAME=""
API_HOSTNAME=""
KEYCLOAK_HOSTNAME=""
GATEWAY_SCHEME="http"
ENABLE_GATEWAY_TLS=false
KEYCLOAK_ADMIN_PASSWORD=""
GATEWAY_HOSTNAME=""

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() { echo -e "${BLUE}[INFO]${NC} $*"; }
log_success() { echo -e "${GREEN}[OK]${NC} $*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*" >&2; }
die() { log_error "$*"; exit 1; }

cleanup() {
    [[ -n "${WORK_DIR}" && -d "${WORK_DIR}" ]] && rm -rf "${WORK_DIR}"
    [[ -n "${BUNDLE_WORK_DIR}" && -d "${BUNDLE_WORK_DIR}" ]] && rm -rf "${BUNDLE_WORK_DIR}"
}
trap cleanup EXIT

usage() {
    cat <<'EOF'
Usage:
  ./install.sh [--bundle <path>] [--validate-only] [--bootstrap-only]

Install Keycloak SSO on an existing WeaverAI deployment (Gateway required).

Options:
  --bundle <path>       KeycloakBundle directory or .tar.gz (default: ./keycloak next to this script)
  --validate-only       Run prompts and preflight checks without installing
  --bootstrap-only      Keycloak already running: create weaverai realm/clients and configure backend

Answer file:
  Saves settings to install-answers.env beside this script on first run.
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --bundle)
                [[ -n "${2:-}" ]] || die "--bundle requires a path"
                BUNDLE_PATH="$2"
                shift 2
                ;;
            --validate-only)
                VALIDATE_ONLY=true
                shift
                ;;
            --bootstrap-only)
                BOOTSTRAP_ONLY=true
                shift
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                die "Unknown argument: $1"
                ;;
        esac
    done
}

require_cmd() {
    command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"
}

load_answers_file() {
    local file="$1"
    [[ -f "${file}" ]] || return 0
    # shellcheck disable=SC1090
    source "${file}"
    log_info "Loaded answers from ${file}"
}

save_answers() {
    cat > "${ANSWERS_FILE}" <<EOF
# Keycloak bundle installer — generated $(date -u +%Y-%m-%dT%H:%M:%SZ)
REGISTRY_MODE=${REGISTRY_MODE}
REGISTRY_HOST=${REGISTRY_HOST}
REGISTRY_INSECURE=${REGISTRY_INSECURE}
NAMESPACE=${NAMESPACE}
PLATFORM_HOSTNAME=${PLATFORM_HOSTNAME}
API_HOSTNAME=${API_HOSTNAME}
KEYCLOAK_HOSTNAME=${KEYCLOAK_HOSTNAME}
GATEWAY_SCHEME=${GATEWAY_SCHEME}
ENABLE_GATEWAY_TLS=${ENABLE_GATEWAY_TLS}
GATEWAY_HOSTNAME=${GATEWAY_HOSTNAME}
BUNDLE_PATH=${BUNDLE_PATH}
EOF
    log_success "Answers saved to ${ANSWERS_FILE}"
}

prompt_default() {
    local prompt="$1" default="$2" var_name="$3"
    if [[ -n "${!var_name:-}" ]]; then
        log_info "Answer: ${var_name}=${!var_name}"
        return
    fi
    local value=""
    read -r -p "${prompt} [${default}]: " value
    [[ -z "${value}" ]] && value="${default}"
    printf -v "${var_name}" '%s' "${value}"
}

prompt_yes_no() {
    local prompt="$1" default="$2" var_name="$3"
    if [[ -n "${!var_name:-}" ]]; then
        log_info "Answer: ${var_name}=${!var_name}"
        return
    fi
    local value="" display="[y/N]"
    [[ "${default}" == "y" ]] && display="[Y/n]"
    read -r -p "${prompt} ${display}: " value
    value="$(echo "${value:-${default}}" | tr '[:upper:]' '[:lower:]')"
    if [[ "${value}" == "y" || "${value}" == "yes" ]]; then
        printf -v "${var_name}" '%s' "true"
    else
        printf -v "${var_name}" '%s' "false"
    fi
}

normalize_hostname() {
    local host="$1"
    host="${host#http://}"
    host="${host#https://}"
    host="${host%%/*}"
    host="${host%%:*}"
    echo "${host}"
}

default_keycloak_hostname() {
    local platform_host
    platform_host="$(normalize_hostname "$1")"
    [[ -n "${platform_host}" ]] || { echo "auth.example.com"; return; }
    python3 -c "
h = '''${platform_host}'''.split('.')
h[0] = 'auth'
print('.'.join(h))
"
}

default_api_hostname() {
    local platform_host
    platform_host="$(normalize_hostname "$1")"
    [[ -n "${platform_host}" ]] || { echo "api.platform.example.com"; return; }
    python3 -c "
h = '''${platform_host}'''.split('.')
h[0] = 'api'
print('.'.join(h))
"
}

detect_platform_hostnames() {
    local route_json vite_api platform_host api_host
    route_json="$(kubectl get httproute -n "${NAMESPACE}" -o json 2>/dev/null || true)"

    if [[ -n "${route_json}" ]]; then
        read -r platform_host api_host <<< "$(python3 - <<'PY' "${route_json}"
import json, sys

data = json.loads(sys.argv[1])
items = data.get("items") or []

def hostnames(item):
    return (item.get("spec") or {}).get("hostnames") or []

def backend_services(item):
    services = set()
    for rule in (item.get("spec") or {}).get("rules") or []:
        for ref in rule.get("backendRefs") or []:
            name = ref.get("name")
            if name:
                services.add(name)
    return services

def first_host(item):
    hosts = hostnames(item)
    return hosts[0] if hosts else ""

platform = ""
api = ""

for item in items:
    name = (item.get("metadata") or {}).get("name", "")
    host = first_host(item)
    if not host:
        continue
    if name == "weaverai-frontend-route":
        platform = host
    if name == "weaverai-api-route":
        api = host

if not platform:
    for item in items:
        if "weaverai-platform-frontend" in backend_services(item):
            host = first_host(item)
            if host:
                platform = host
                break

if not api:
    for item in items:
        services = backend_services(item)
        if "weaverai-platform-backend" in services and "weaverai-platform-frontend" not in services:
            host = first_host(item)
            if host:
                api = host
                break

print(platform, api)
PY
)"
    fi

    if [[ -z "${API_HOSTNAME}" ]]; then
        vite_api="$(kubectl get deployment weaverai-platform-frontend -n "${NAMESPACE}" \
            -o jsonpath='{range .spec.template.spec.containers[*].env[?(@.name=="VITE_API_URL")]}{.value}{end}' 2>/dev/null || true)"
        if [[ -n "${vite_api}" ]]; then
            API_HOSTNAME="$(normalize_hostname "${vite_api}")"
            log_info "Detected API hostname from frontend VITE_API_URL: ${API_HOSTNAME}"
        elif [[ -n "${api_host}" ]]; then
            API_HOSTNAME="${api_host}"
            log_info "Detected API hostname from weaverai-api HTTPRoute: ${API_HOSTNAME}"
        fi
    fi

    if [[ -z "${PLATFORM_HOSTNAME}" && -n "${platform_host}" ]]; then
        PLATFORM_HOSTNAME="${platform_host}"
        log_info "Detected platform hostname from weaverai-frontend HTTPRoute: ${PLATFORM_HOSTNAME}"
    fi
}

resolve_bundle_root() {
    [[ -n "${BUNDLE_PATH}" ]] || BUNDLE_PATH="${SCRIPT_DIR}"

    if [[ -d "${BUNDLE_PATH}/keycloak" ]]; then
        BUNDLE_PATH="$(cd "${BUNDLE_PATH}" && pwd)"
        return
    fi

    case "${BUNDLE_PATH}" in
        *.tar.gz|*.tgz)
            require_cmd tar
            BUNDLE_WORK_DIR="$(mktemp -d -t weaverai-keycloak-bundle-XXXXXX)"
            tar -xzf "${BUNDLE_PATH}" -C "${BUNDLE_WORK_DIR}"
            ;;
        *)
            die "Bundle path must be a directory containing keycloak/ or a .tar.gz archive: ${BUNDLE_PATH}"
            ;;
    esac

    local candidate entry
    shopt -s nullglob
    for entry in "${BUNDLE_WORK_DIR:-}"/*; do
        [[ -d "${entry}/keycloak" ]] || continue
        BUNDLE_PATH="${entry}"
        shopt -u nullglob
        return
    done
    shopt -u nullglob
    die "Could not locate keycloak/ folder in bundle"
}

keycloak_dir() {
    echo "${BUNDLE_PATH}/keycloak"
}

first_chart() {
    local dir="$1"
    local charts=()
    shopt -s nullglob
    charts=("${dir}"/*.tgz)
    shopt -u nullglob
    [[ "${#charts[@]}" -gt 0 ]] && echo "${charts[0]}"
}

image_to_target() {
    local source_image="$1"
    local no_tag="${source_image%:*}"
    local tag="${source_image##*:}"
    [[ "${source_image}" == "${no_tag}" ]] && tag="latest"
    local remainder="${no_tag}"
    [[ "${no_tag}" == */* ]] && remainder="${no_tag#*/}"
    echo "${REGISTRY_HOST}/${remainder}:${tag}"
}

push_keycloak_images() {
    local image_tar
    image_tar="$(keycloak_dir)/image.tar"
    [[ -f "${image_tar}" ]] || die "Missing ${image_tar} (required unless REGISTRY_MODE=internet)"

    log_info "Loading Keycloak images from ${image_tar}"
    local load_output
    load_output="$(docker load -i "${image_tar}" 2>&1)" || die "docker load failed: ${load_output}"

    local src dst
    while IFS= read -r line; do
        [[ "${line}" == "Loaded image: "* ]] || continue
        src="${line#Loaded image: }"
        dst="$(image_to_target "${src}")"
        log_info "Tag/push ${src} -> ${dst}"
        docker tag "${src}" "${dst}"
        if [[ "${REGISTRY_INSECURE}" == "true" ]]; then
            docker push --tls-verify=false "${dst}" 2>/dev/null || docker push "${dst}"
        else
            docker push "${dst}"
        fi
    done <<< "${load_output}"
}

prepare_keycloak_workdir() {
    WORK_DIR="$(mktemp -d -t weaverai-keycloak-install-XXXXXX)"
    cp -a "$(keycloak_dir)/." "${WORK_DIR}/"
    if [[ "${REGISTRY_MODE}" != "internet" ]]; then
        local yaml_file
        for yaml_file in "${WORK_DIR}"/*.yaml "${WORK_DIR}"/*.yml; do
            [[ -f "${yaml_file}" ]] || continue
            sed -i "s|${REGISTRY_PLACEHOLDER}|${REGISTRY_HOST}|g" "${yaml_file}"
        done
    fi
}

preflight_checks() {
    require_cmd kubectl
    require_cmd helm
    require_cmd openssl
    if [[ "${REGISTRY_MODE}" != "internet" ]]; then
        require_cmd docker
    fi
    if [[ "${VALIDATE_ONLY}" == "false" ]]; then
        kubectl cluster-info >/dev/null 2>&1 || die "kubectl is not connected to a cluster"
    fi

    local kc_src
    kc_src="$(keycloak_dir)"
    [[ -d "${kc_src}" ]] || die "Missing keycloak component directory: ${kc_src}"
    [[ -f "${kc_src}/install.sh" ]] || die "Missing keycloak/install.sh"
    [[ -f "${kc_src}/values.yaml" ]] || die "Missing keycloak/values.yaml"
    [[ -f "${kc_src}/configure-weaverai-oidc.sh" ]] || die "Missing keycloak/configure-weaverai-oidc.sh"
    if [[ "${BOOTSTRAP_ONLY}" != "true" ]]; then
        [[ -n "$(first_chart "${kc_src}")" ]] || die "Missing keycloak chart .tgz"
        if [[ "${REGISTRY_MODE}" != "internet" ]]; then
            [[ -f "${kc_src}/image.tar" ]] || die "Missing keycloak/image.tar"
        fi
    fi

    if [[ "${VALIDATE_ONLY}" == "false" ]]; then
        kubectl get gateway weaverai-gateway-fabric -n "${NAMESPACE}" >/dev/null 2>&1 \
            || die "Gateway weaverai-gateway-fabric not found in ${NAMESPACE}. Install Gateway-Fabric before Keycloak."
        kubectl get deployment weaverai-platform-backend -n "${NAMESPACE}" >/dev/null 2>&1 \
            || die "Deployment weaverai-platform-backend not found in ${NAMESPACE}. Install WeaverAI first."
        if [[ "${BOOTSTRAP_ONLY}" == "true" ]]; then
            kubectl get svc keycloak -n "${NAMESPACE}" >/dev/null 2>&1 \
                || die "Service keycloak not found in ${NAMESPACE}. Install Keycloak first or run without --bootstrap-only."
        fi
    fi
}

detect_gateway_scheme() {
    if [[ -n "${GATEWAY_SCHEME:-}" && "${GATEWAY_SCHEME}" != "http" ]]; then
        ENABLE_GATEWAY_TLS="true"
        return
    fi

    local vite_api redirect_uri
    vite_api="$(kubectl get deployment weaverai-platform-frontend -n "${NAMESPACE}" \
        -o jsonpath='{range .spec.template.spec.containers[*].env[?(@.name=="VITE_API_URL")]}{.value}{end}' 2>/dev/null || true)"
    if [[ "${vite_api}" == https://* ]]; then
        GATEWAY_SCHEME="https"
        ENABLE_GATEWAY_TLS="true"
        log_info "Detected HTTPS from frontend VITE_API_URL"
        return
    fi

    redirect_uri="$(kubectl get deployment weaverai-platform-backend -n "${NAMESPACE}" \
        -o jsonpath='{range .spec.template.spec.containers[*].env[?(@.name=="OIDC_REDIRECT_URI")]}{.value}{end}' 2>/dev/null || true)"
    if [[ "${redirect_uri}" == https://* ]]; then
        GATEWAY_SCHEME="https"
        ENABLE_GATEWAY_TLS="true"
        log_info "Detected HTTPS from backend OIDC_REDIRECT_URI"
    fi
}

collect_inputs() {
    load_answers_file "${ANSWERS_FILE}"
    detect_platform_hostnames
    detect_gateway_scheme

    prompt_default "Platform hostname (WeaverAI UI)" "platform.example.com" PLATFORM_HOSTNAME
    prompt_default "API hostname" "$(default_api_hostname "${PLATFORM_HOSTNAME}")" API_HOSTNAME
    prompt_default "Keycloak hostname" "$(default_keycloak_hostname "${PLATFORM_HOSTNAME}")" KEYCLOAK_HOSTNAME

    local https_default="n"
    [[ "${GATEWAY_SCHEME}" == "https" ]] && https_default="y"
    prompt_yes_no "Gateway uses HTTPS?" "${https_default}" ENABLE_GATEWAY_TLS
    if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
        GATEWAY_SCHEME="https"
    else
        GATEWAY_SCHEME="http"
    fi

    prompt_default "Kubernetes namespace" "${NAMESPACE}" NAMESPACE
    prompt_default "Registry mode (zot|your_registry|internet)" "${REGISTRY_MODE}" REGISTRY_MODE
    if [[ "${REGISTRY_MODE}" != "internet" ]]; then
        prompt_default "Registry host" "${REGISTRY_HOST}" REGISTRY_HOST
    fi

    save_answers
}

run_install() {
    if [[ "${VALIDATE_ONLY}" == "true" ]]; then
        log_success "Validation completed. No installation was performed (--validate-only)."
        return
    fi

    local oidc_env="${WORK_DIR:-}/keycloak-oidc.env"
    if [[ "${BOOTSTRAP_ONLY}" != "true" ]]; then
        prepare_keycloak_workdir
        oidc_env="${WORK_DIR}/keycloak-oidc.env"
        if [[ "${REGISTRY_MODE}" != "internet" ]]; then
            push_keycloak_images
        fi
    else
        WORK_DIR="$(keycloak_dir)"
        oidc_env="${SCRIPT_DIR}/keycloak-oidc.env"
        [[ -d "${WORK_DIR}" ]] || die "Keycloak bundle directory not found (use --bundle or extract archive)"
    fi

    if [[ "${BOOTSTRAP_ONLY}" == "true" ]]; then
        log_info "Bootstrapping weaverai realm and OIDC clients (Keycloak already installed)..."
    else
        log_info "Installing Keycloak..."
    fi

    (
        cd "${WORK_DIR}"
        INSTALL_GATEWAY=true \
        BOOTSTRAP_ONLY="${BOOTSTRAP_ONLY}" \
        PLATFORM_NAMESPACE="${NAMESPACE}" \
        KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME}" \
        PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME}" \
        API_HOSTNAME="${API_HOSTNAME}" \
        GATEWAY_SCHEME="${GATEWAY_SCHEME}" \
        KEYCLOAK_ADMIN_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD}" \
        OIDC_ENV_FILE="${oidc_env}" \
        bash "./install.sh"
    )

    log_info "Configuring WeaverAI backend for SSO..."
    PLATFORM_NAMESPACE="${NAMESPACE}" \
    KEYCLOAK_OIDC_ENV_FILE="${oidc_env}" \
    PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME}" \
    API_HOSTNAME="${API_HOSTNAME}" \
    KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME}" \
    GATEWAY_SCHEME="${GATEWAY_SCHEME}" \
    bash "${WORK_DIR}/configure-weaverai-oidc.sh"

    log_success "Keycloak SSO is ready."
    log_info "Issuer: $(grep '^KEYCLOAK_ISSUER_URL=' "${oidc_env}" | cut -d= -f2-)"
    log_info "Sign in at ${GATEWAY_SCHEME}://$(normalize_hostname "${PLATFORM_HOSTNAME}") — use Sign in with SSO or local login."
}

print_summary() {
    echo ""
    echo "Keycloak bundle install summary"
    echo "  Namespace:         ${NAMESPACE}"
    echo "  Platform hostname: ${PLATFORM_HOSTNAME}"
    echo "  API hostname:      ${API_HOSTNAME}"
    echo "  Keycloak hostname: ${KEYCLOAK_HOSTNAME}"
    echo "  Gateway scheme:    ${GATEWAY_SCHEME}"
    echo "  Registry mode:     ${REGISTRY_MODE}"
    [[ "${REGISTRY_MODE}" != "internet" ]] && echo "  Registry host:     ${REGISTRY_HOST}"
}

main() {
    parse_args "$@"
    resolve_bundle_root
    preflight_checks
    collect_inputs
    print_summary
    if [[ "${VALIDATE_ONLY}" == "false" ]]; then
        if [[ "${BOOTSTRAP_ONLY}" == "true" ]]; then
            read -r -p "Bootstrap weaverai realm/clients and configure backend now? [y/N]: " confirm
        else
            read -r -p "Start Keycloak installation now? [y/N]: " confirm
        fi
        confirm="$(echo "${confirm}" | tr '[:upper:]' '[:lower:]')"
        [[ "${confirm}" == "y" || "${confirm}" == "yes" ]] || die "Installation cancelled."
    fi
    run_install
}

main "$@"
