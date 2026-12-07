#!/bin/bash

set -euo pipefail

# ==========================================
# Zot Registry Installation Script
# Standalone installer for WeaverAI registry
# ==========================================

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() { echo -e "${GREEN}[INFO]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }
log_prompt() { echo -ne "${BLUE}[PROMPT]${NC} $1"; }

# Configuration
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# OS-aware system CA trust helper. Normally shipped next to this script; sourcing it
# unconditionally used to abort the whole installer when a bundle layout omitted it,
# so probe the known locations and fall back to an inline definition.
# Keep the fallback in sync with ca-trust.sh and with install.sh's copy.
for _ca_dir in "${SCRIPT_DIR}" "${SCRIPT_DIR}/registry" "${SCRIPT_DIR}/../registry"; do
    if [[ -f "${_ca_dir}/ca-trust.sh" ]]; then
        # shellcheck source=ca-trust.sh
        source "${_ca_dir}/ca-trust.sh"
        break
    fi
done
unset _ca_dir

if ! declare -F weaverai_ca_anchor_path >/dev/null 2>&1; then
    weaverai_ca_anchor_path() {
        local id="" like=""
        if [[ -r /etc/os-release ]]; then
            id="$(. /etc/os-release 2>/dev/null && echo "${ID:-}")"
            like="$(. /etc/os-release 2>/dev/null && echo "${ID_LIKE:-}")"
        fi
        case " ${id} ${like} " in
            *" rhel "*|*" fedora "*|*" centos "*|*" rocky "*|*" almalinux "*|*" ol "*)
                echo "/etc/pki/ca-trust/source/anchors/weaverai-ca.crt" ;;
            *" debian "*|*" ubuntu "*)
                echo "/usr/local/share/ca-certificates/weaverai-ca.crt" ;;
            *)
                if command -v update-ca-trust >/dev/null 2>&1; then
                    echo "/etc/pki/ca-trust/source/anchors/weaverai-ca.crt"
                else
                    echo "/usr/local/share/ca-certificates/weaverai-ca.crt"
                fi ;;
        esac
    }
    weaverai_install_system_ca() {
        local src="$1" dest
        dest="$(weaverai_ca_anchor_path)"
        if [[ ! -f "${src}" ]]; then echo "${dest}"; return 1; fi
        mkdir -p "$(dirname "${dest}")"
        cp -a "${src}" "${dest}"
        case "${dest}" in
            /etc/pki/ca-trust/*)
                command -v update-ca-trust >/dev/null 2>&1 && \
                    { update-ca-trust extract >/dev/null 2>&1 || update-ca-trust >/dev/null 2>&1 || true; } ;;
            *)
                command -v update-ca-certificates >/dev/null 2>&1 && \
                    { update-ca-certificates >/dev/null 2>&1 || true; } ;;
        esac
        command -v restorecon >/dev/null 2>&1 && restorecon "${dest}" >/dev/null 2>&1 || true
        echo "${dest}"
    }
fi

REGISTRY_HOST="${REGISTRY_HOST:-${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}}"
REGISTRY_PORT="443"
INSTALL_DIR="/opt/zot"
CERT_DIR="${INSTALL_DIR}/certs"
DATA_DIR="${INSTALL_DIR}/data"
IMAGES_DIR="${INSTALL_DIR}/images"
AUTH_DIR="${INSTALL_DIR}/auth"
HTPASSWD_FILE="${AUTH_DIR}/htpasswd"
ADMIN_CREDS_FILE="${AUTH_DIR}/admin-credentials"
CONFIG_FILE="${INSTALL_DIR}/config.json"
SERVICE_FILE="/etc/systemd/system/zot.service"
USER="zot"

# Optional inputs (set by core/install.sh):
#   ZOT_BINARY           explicit path to the zot binary (e.g. from a ZotBundle)
#   ZOT_IMAGES_SEED_DIR  directory of OCI image layouts to copy into the storage root,
#                        so images are served without any docker load/tag/push
#   ZOT_FORCE_REGEN      true = always regenerate the CA and server certificate
#   ZOT_ADMIN_USER       registry admin username (default: admin)
#   ZOT_ADMIN_PASSWORD   registry admin password (auto-generated and persisted to
#                        ADMIN_CREDS_FILE if left blank)
ZOT_BINARY="${ZOT_BINARY:-}"
ZOT_IMAGES_SEED_DIR="${ZOT_IMAGES_SEED_DIR:-}"
ZOT_FORCE_REGEN="${ZOT_FORCE_REGEN:-false}"
ZOT_ADMIN_USER="${ZOT_ADMIN_USER:-admin}"
ZOT_ADMIN_PASSWORD="${ZOT_ADMIN_PASSWORD:-}"
TOTAL_STEPS=11

# Prompts must reach the operator even when stdout is captured by the caller's transcript.
zot_read() {
    local __var="$1" __value=""
    if [[ -r /dev/tty ]]; then
        IFS= read -r __value < /dev/tty || __value=""
    else
        IFS= read -r __value || __value=""
    fi
    printf -v "${__var}" '%s' "${__value}"
}

# Check root
if [[ $EUID -ne 0 ]]; then
    log_error "This script must be run as root (use sudo)"
    exit 1
fi

# htpasswd (apache2-utils / httpd-tools) generates the bcrypt-hashed credentials file
# zot's "auth.htpasswd" extension expects. Required so the registry never runs open.
if ! command -v htpasswd >/dev/null 2>&1; then
    log_error "Required command not found: htpasswd"
    log_error "Install it first:"
    log_error "  Debian/Ubuntu: sudo apt-get install -y apache2-utils"
    log_error "  RHEL/Fedora/Rocky/Alma: sudo dnf install -y httpd-tools  (or: yum install -y httpd-tools)"
    exit 1
fi

log_info "=============================================="
log_info "WeaverAI Zot Registry Installation"
log_info "=============================================="
log_info ""

# Step 1: Install Zot binary
log_info "[1/${TOTAL_STEPS}] Installing Zot binary..."

ARCH=$(uname -m)
case $ARCH in
    x86_64) ARCH="amd64" ;;
    aarch64|arm64) ARCH="arm64" ;;
    *) log_error "Unsupported architecture: $ARCH"; exit 1 ;;
esac

# An explicit ZOT_BINARY (e.g. shipped inside a ZotBundle) wins over the one next to us.
if [[ -z "${ZOT_BINARY}" ]]; then
    ZOT_BINARY="${SCRIPT_DIR}/zot-linux-${ARCH}"
fi

if [ ! -f "${ZOT_BINARY}" ]; then
    log_error "Zot binary not found at ${ZOT_BINARY}"
    log_error "Please ensure zot-linux-${ARCH} is in the same directory as this script,"
    log_error "or pass ZOT_BINARY=/path/to/zot-linux-${ARCH}"
    exit 1
fi

mkdir -p "${INSTALL_DIR}"
install -m 755 "${ZOT_BINARY}" "${INSTALL_DIR}/zot"

# Create zot user if needed
if ! id "${USER}" &> /dev/null; then
    log_info "Creating zot system user..."
    useradd -r -s /bin/false -d "${INSTALL_DIR}" "${USER}"
fi

log_info "✓ Zot binary installed"

# Step 2: Create directory structure
log_info "[2/${TOTAL_STEPS}] Creating directory structure..."
mkdir -p "${INSTALL_DIR}" "${DATA_DIR}" "${IMAGES_DIR}" "${CERT_DIR}"
chown -R "${USER}:${USER}" "${INSTALL_DIR}"
chmod 755 "${INSTALL_DIR}" "${IMAGES_DIR}"
log_info "✓ Directories created"

# Step 3: SSL certificates
#
# Regenerating the CA is destructive: the old anchor is already installed in this host's
# system trust store, in /etc/docker/certs.d and in containerd's hosts.toml, and on any
# other machine that was told to trust this registry. A fresh CA silently invalidates all
# of them. So reuse an existing, still-valid certificate unless told otherwise — this is
# what makes re-running (or retrying) this installer safe.
log_info "[3/${TOTAL_STEPS}] Setting up SSL certificates..."
SERVER_IP=$(hostname -I | awk '{print $1}')

regenerate_certs=true
if [[ -s "${CERT_DIR}/ca.crt" && -s "${CERT_DIR}/server.crt" && -s "${CERT_DIR}/server.key" ]]; then
    cert_host_ok=false
    if openssl x509 -in "${CERT_DIR}/server.crt" -noout -checkhost "${REGISTRY_HOST}" >/dev/null 2>&1; then
        cert_host_ok=true
    fi
    cert_time_ok=false
    if openssl x509 -in "${CERT_DIR}/server.crt" -noout -checkend 0 >/dev/null 2>&1; then
        cert_time_ok=true
    fi

    if [[ "${ZOT_FORCE_REGEN}" == "true" ]]; then
        log_warn "ZOT_FORCE_REGEN=true — regenerating the CA and server certificate."
    elif [[ "${cert_host_ok}" != "true" ]]; then
        log_warn "Existing certificate does not cover ${REGISTRY_HOST}; it must be regenerated."
    elif [[ "${cert_time_ok}" != "true" ]]; then
        log_warn "Existing certificate has expired; it must be regenerated."
    else
        log_info "An existing CA and certificate for ${REGISTRY_HOST} are already present and valid."
        log_warn "Regenerating them invalidates every client that already trusts this registry"
        log_warn "(this host's trust store, /etc/docker/certs.d, containerd, and any other node)."
        log_prompt "Reuse the existing certificate? [Y/n]: "
        zot_read reuse_answer
        reuse_answer="$(echo "${reuse_answer}" | tr '[:upper:]' '[:lower:]')"
        if [[ -z "${reuse_answer}" || "${reuse_answer}" == "y" || "${reuse_answer}" == "yes" ]]; then
            regenerate_certs=false
            log_info "✓ Reusing the existing CA and server certificate"
        else
            log_warn "Regenerating — you must re-trust the new CA on every client."
        fi
    fi
fi

if [[ "${regenerate_certs}" == "true" ]]; then
    # Root CA
    openssl req -newkey rsa:4096 -nodes -sha256 -keyout "${CERT_DIR}/ca.key" \
        -x509 -days 3650 -out "${CERT_DIR}/ca.crt" \
        -subj "/CN=WeaverAI Internal CA" 2>/dev/null || {
        log_error "Failed to generate CA certificate"
        exit 1
    }

    # Server Certificate Request
    openssl req -newkey rsa:4096 -nodes -sha256 -keyout "${CERT_DIR}/server.key" \
        -out "${CERT_DIR}/server.csr" -subj "/CN=${REGISTRY_HOST}" 2>/dev/null || {
        log_error "Failed to generate server certificate request"
        exit 1
    }

    # SAN Configuration
    echo "subjectAltName=DNS:${REGISTRY_HOST},IP:${SERVER_IP}" > "${CERT_DIR}/extfile.cnf"

    # Sign Server Certificate
    openssl x509 -req -days 365 -sha256 -in "${CERT_DIR}/server.csr" \
        -CA "${CERT_DIR}/ca.crt" -CAkey "${CERT_DIR}/ca.key" -CAcreateserial \
        -out "${CERT_DIR}/server.crt" -extfile "${CERT_DIR}/extfile.cnf" 2>/dev/null || {
        log_error "Failed to sign server certificate"
        exit 1
    }
    log_info "✓ SSL certificates generated"
fi

chown -R "${USER}:${USER}" "${CERT_DIR}"
chmod 600 "${CERT_DIR}/server.key" "${CERT_DIR}/ca.key"

# Step 4: Registry authentication
#
# Anonymous pull/push leaves the registry wide open to anyone who can reach the port
# (host-level 0.0.0.0:443, and/or the k8s Gateway route in front of it). Always require
# credentials — there is no "no-auth" mode. The password is reused as-is unless the
# caller forces a rotation, mirroring the certificate-reuse behavior above: rotating it
# silently breaks every already-configured client (containerd's hosts.toml header, this
# host's `docker login`, the backend's push-image feature) until they're updated too.
log_info "[4/${TOTAL_STEPS}] Setting up registry authentication..."
mkdir -p "${AUTH_DIR}"
# Group-readable+executable so the zot service user can traverse in and read its
# htpasswd file; admin-credentials itself stays root:root 600 underneath regardless.
chown "root:${USER}" "${AUTH_DIR}"
chmod 750 "${AUTH_DIR}"

if [[ -z "${ZOT_ADMIN_PASSWORD}" ]]; then
    if [[ -s "${ADMIN_CREDS_FILE}" ]]; then
        # shellcheck disable=SC1090
        source "${ADMIN_CREDS_FILE}"
        ZOT_ADMIN_USER="${ZOT_ADMIN_USER:-admin}"
        log_info "Reusing the existing admin credentials at ${ADMIN_CREDS_FILE}"
    else
        ZOT_ADMIN_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=')"
        log_warn "No ZOT_ADMIN_PASSWORD given — generated one for ${ZOT_ADMIN_USER}."
    fi
fi

htpasswd -bBc "${HTPASSWD_FILE}" "${ZOT_ADMIN_USER}" "${ZOT_ADMIN_PASSWORD}" >/dev/null
chown "${USER}:${USER}" "${HTPASSWD_FILE}"
chmod 640 "${HTPASSWD_FILE}"

cat > "${ADMIN_CREDS_FILE}" <<EOF
ZOT_ADMIN_USER="${ZOT_ADMIN_USER}"
ZOT_ADMIN_PASSWORD="${ZOT_ADMIN_PASSWORD}"
EOF
chmod 600 "${ADMIN_CREDS_FILE}"
chown root:root "${ADMIN_CREDS_FILE}"
log_info "✓ Registry authentication configured for user '${ZOT_ADMIN_USER}'"

# Step 5: Create Zot configuration
log_info "[5/${TOTAL_STEPS}] Creating Zot configuration..."
cat > "${CONFIG_FILE}" <<EOF
{
  "distSpecVersion": "1.1.0",
  "http": {
    "address": "0.0.0.0",
    "port": "${REGISTRY_PORT}",
    "realm": "zot",
    "compat": ["docker2s2"],
    "tls": {
      "cert": "${CERT_DIR}/server.crt",
      "key": "${CERT_DIR}/server.key"
    },
    "auth": {
      "htpasswd": {
        "path": "${HTPASSWD_FILE}"
      }
    }
  },
  "storage": {
    "rootDirectory": "${IMAGES_DIR}",
    "dedupe": true
  },
  "log": {
    "level": "info",
    "output": "${DATA_DIR}/zot.log"
  },
  "extensions": {
    "ui": { "enable": true },
    "search": { "enable": true }
  }
}
EOF
chown "${USER}:${USER}" "${CONFIG_FILE}"
log_info "✓ Configuration file created"

# Step 6: Create systemd service
log_info "[6/${TOTAL_STEPS}] Creating systemd service..."
cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=Zot Registry
After=network.target

[Service]
Type=simple
User=${USER}
Group=${USER}
ExecStart=${INSTALL_DIR}/zot serve ${CONFIG_FILE}
Restart=on-failure
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
ProtectSystem=full
ReadWritePaths=${INSTALL_DIR}

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
log_info "✓ Systemd service created"

# Step 7: Configure /etc/hosts
log_info "[7/${TOTAL_STEPS}] Configuring /etc/hosts..."
# Match the hostname as a literal whitespace-delimited field. Passing it straight into a
# sed address treats its dots as regex wildcards, which can delete unrelated host entries.
HOST_RE="$(printf '%s' "${REGISTRY_HOST}" | sed 's/[][\.*^$/]/\\&/g')"
if grep -qE "(^|[[:space:]])${HOST_RE}([[:space:]]|$)" /etc/hosts; then
    sed -i -E "/(^|[[:space:]])${HOST_RE}([[:space:]]|$)/d" /etc/hosts
fi
echo "${SERVER_IP} ${REGISTRY_HOST}" >> /etc/hosts
log_info "✓ Added ${REGISTRY_HOST} -> ${SERVER_IP} to /etc/hosts"

# Step 8: Update system trust store (OS-aware: Debian update-ca-certificates / RHEL update-ca-trust)
log_info "[8/${TOTAL_STEPS}] Updating system trust store..."
CA_ANCHOR="$(weaverai_install_system_ca "${CERT_DIR}/ca.crt")" \
    || log_warn "System trust update reported a problem; continuing (containerd will reference ${CA_ANCHOR})."
log_info "✓ System trust store updated (${CA_ANCHOR})"

# Step 9: Configure Docker to trust registry
log_info "[9/${TOTAL_STEPS}] Configuring Docker to trust registry..."
if command -v docker &> /dev/null; then
    DOCKER_CERT_DIR="/etc/docker/certs.d/${REGISTRY_HOST}"
    mkdir -p "${DOCKER_CERT_DIR}"
    cp "${CERT_DIR}/ca.crt" "${DOCKER_CERT_DIR}/ca.crt"
    log_info "✓ Docker configured to trust registry"
else
    log_warn "Docker not found, skipping Docker configuration"
fi

# Step 10: Configure containerd to trust and authenticate to the registry
log_info "[10/${TOTAL_STEPS}] Configuring containerd to trust registry..."
if [[ -n "${CA_ANCHOR:-}" && -f "${CA_ANCHOR}" ]]; then
    CONTAINERD_CERT_DIR="/etc/containerd/certs.d/${REGISTRY_HOST}"
    HOSTS_TOML="${CONTAINERD_CERT_DIR}/hosts.toml"
    mkdir -p "${CONTAINERD_CERT_DIR}"

    # Node-level image pulls (kubelet -> containerd) go straight to this hosts.toml, not
    # through docker login or any imagePullSecret, so the credential has to live here or
    # every pod on this node starts failing ImagePullBackOff the moment auth turns on.
    # containerd registry trust + auth: https://github.com/containerd/containerd/blob/main/docs/hosts.md
    AUTH_B64="$(printf '%s:%s' "${ZOT_ADMIN_USER}" "${ZOT_ADMIN_PASSWORD}" | base64 -w0)"
    cat > "${HOSTS_TOML}" <<EOF
server = "https://${REGISTRY_HOST}"

[host."https://${REGISTRY_HOST}"]
  ca = "${CA_ANCHOR}"
  [host."https://${REGISTRY_HOST}".header]
    Authorization = "Basic ${AUTH_B64}"
EOF
    chmod 600 "${HOSTS_TOML}"

    log_info "✓ containerd registry hosts.toml written to ${HOSTS_TOML}"
    command -v restorecon >/dev/null 2>&1 && restorecon -R "${CONTAINERD_CERT_DIR}" >/dev/null 2>&1 || true

    if command -v systemctl &> /dev/null; then
        systemctl restart containerd 2>/dev/null || systemctl restart containerd.service 2>/dev/null || log_warn "Failed to restart containerd (you may need to restart it manually)."
    else
        log_warn "systemctl not found; you may need to restart containerd manually for hosts.toml to take effect."
    fi
else
    log_warn "System CA file not found at ${CA_ANCHOR:-<unknown>}; skipping containerd configuration."
fi

# Step 11: Seed pre-built images into the storage root
#
# zot stores images in storage.rootDirectory as plain OCI image layouts, so a layout built
# offline (see Installation/create-zot-bundle.sh) can simply be copied in. That serves every
# image without docker, without a push, and without the registry even being up yet.
log_info "[11/${TOTAL_STEPS}] Seeding pre-built images..."
if [[ -n "${ZOT_IMAGES_SEED_DIR}" ]]; then
    if [[ ! -d "${ZOT_IMAGES_SEED_DIR}" ]]; then
        log_error "ZOT_IMAGES_SEED_DIR is not a directory: ${ZOT_IMAGES_SEED_DIR}"
        exit 1
    fi
    # Stop zot first: copying into a live storage root can race its metadata scan.
    if systemctl is-active --quiet zot.service 2>/dev/null; then
        log_info "Stopping zot while images are copied in..."
        systemctl stop zot.service || true
    fi
    log_info "Copying OCI layouts from ${ZOT_IMAGES_SEED_DIR} into ${IMAGES_DIR}"
    # Merge into whatever is already there rather than replacing it.
    cp -a "${ZOT_IMAGES_SEED_DIR}/." "${IMAGES_DIR}/" || {
        log_error "Failed to copy seed images into ${IMAGES_DIR}"
        exit 1
    }
    chown -R "${USER}:${USER}" "${IMAGES_DIR}"
    command -v restorecon >/dev/null 2>&1 && restorecon -R "${IMAGES_DIR}" >/dev/null 2>&1 || true
    SEEDED_REPOS="$(find "${IMAGES_DIR}" -name oci-layout -type f 2>/dev/null | wc -l | tr -d '[:space:]')"
    log_info "✓ Seeded ${SEEDED_REPOS} OCI repositories"
else
    log_info "No ZOT_IMAGES_SEED_DIR given — starting with whatever is already in ${IMAGES_DIR}"
fi

# Start Zot service
log_info ""
log_info "Starting Zot service..."
systemctl enable zot.service
systemctl restart zot.service

sleep 3

if systemctl is-active --quiet zot.service; then
    # Self-verify auth actually took effect instead of trusting the config silently: a
    # bad htpasswd/config typo should fail loudly here, not ship as "still open" or
    # "admin locked out" and get discovered later.
    log_info "Verifying registry authentication..."
    if curl --silent --show-error --insecure --max-time 5 -o /dev/null -w '%{http_code}' \
        "https://${REGISTRY_HOST}/v2/_catalog" | grep -q '^401$'; then
        log_info "✓ Anonymous requests are rejected (401)"
    else
        log_error "Anonymous request to /v2/_catalog was NOT rejected — auth is not enforced."
        log_error "Check ${CONFIG_FILE} and journalctl -u zot.service for errors."
        exit 1
    fi
    if curl --silent --show-error --insecure --fail --max-time 5 \
        -u "${ZOT_ADMIN_USER}:${ZOT_ADMIN_PASSWORD}" \
        "https://${REGISTRY_HOST}/v2/_catalog" >/dev/null; then
        log_info "✓ Admin credentials authenticate successfully"
    else
        log_error "Admin credentials for '${ZOT_ADMIN_USER}' were rejected by the registry."
        log_error "Re-run with ZOT_FORCE_REGEN unset and check ${HTPASSWD_FILE}."
        exit 1
    fi

    log_info ""
    log_info "=============================================="
    log_info "SUCCESS! Zot Registry is running"
    log_info "=============================================="
    log_info ""
    log_info "Registry URL: https://${REGISTRY_HOST}"
    log_info "Web UI:       https://${REGISTRY_HOST}"
    log_info ""
    log_info "Service status: sudo systemctl status zot.service"
    log_info "View logs:      sudo journalctl -u zot.service -f"
    log_info ""
    log_info "Admin user:      ${ZOT_ADMIN_USER}"
    log_info "Credentials file: ${ADMIN_CREDS_FILE} (root-only)"
    log_info ""
    log_info "To view images: curl -k -u ${ZOT_ADMIN_USER}:<password> https://${REGISTRY_HOST}/v2/_catalog"
    log_info ""
else
    log_error ""
    log_error "=============================================="
    log_error "Zot service failed to start"
    log_error "=============================================="
    log_error ""
    log_error "Check logs with: sudo journalctl -u zot.service -n 50"
    exit 1
fi
