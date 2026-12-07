#!/usr/bin/env bash
set -euo pipefail

# Build dist/Installation — self-extracting script for clients (embeds core/install.sh + core/registry + AppsBundle_installer.sh).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUTPUT_DIR="${SCRIPT_DIR}/dist"
INSTALLATION_FILE_NAME="Installation"

usage() {
    cat <<'EOF'
Build the client-facing self-extracting installer into Installation/dist.

Reads:
  - Installation/core/install.sh
  - Installation/core/registry/
  - Installation/dist/AppsBundle_installer.sh

Writes:
  - Installation/dist/Installation        (stub execs core/install.sh)

Usage:
  ./create-installation.sh [--output-dir <path>] [--installation-name <name>]

Options:
  --output-dir <path>         Default: Installation/dist
  --installation-name <name>  Output filename (default: Installation)
  -h, --help
EOF
}

log() { echo "[create-installation] $*"; }
die() { echo "[create-installation][ERROR] $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        --output-dir) OUTPUT_DIR="$2"; shift 2 ;;
        --installation-name) INSTALLATION_FILE_NAME="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown option: $1" ;;
    esac
done

[[ -f "${SCRIPT_DIR}/core/install.sh" ]] || die "Missing ${SCRIPT_DIR}/core/install.sh"
[[ -d "${SCRIPT_DIR}/core/registry" ]] || die "Missing ${SCRIPT_DIR}/core/registry"
[[ -f "${SCRIPT_DIR}/dist/AppsBundle_installer.sh" ]] || die "Missing ${SCRIPT_DIR}/dist/AppsBundle_installer.sh (build or vendor it before packaging Installation)"

# Entry the self-extractor execs, relative to the extracted Installation/ root.
ENTRY_REL="core/install.sh"

mkdir -p "${OUTPUT_DIR}"

local_tmp="$(mktemp -d -t weaverai-install-payload-XXXXXX)"
trap 'rm -rf "${local_tmp}"' EXIT

payload_root="${local_tmp}/payload/Installation"
mkdir -p "${payload_root}/core/registry"
cp "${SCRIPT_DIR}/core/install.sh" "${payload_root}/core/install.sh"
cp "${SCRIPT_DIR}/dist/AppsBundle_installer.sh" "${payload_root}/core/AppsBundle_installer.sh"
cp -a "${SCRIPT_DIR}/core/registry/." "${payload_root}/core/registry/"

payload_tar="${local_tmp}/installation-payload.tar.gz"
tar -czf "${payload_tar}" -C "${local_tmp}/payload" Installation

out_file="${OUTPUT_DIR}/${INSTALLATION_FILE_NAME}"
cat > "${out_file}" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail

ENTRY_REL="__ENTRY_REL__"

WORK_DIR="$(mktemp -d -t weaverai-installation-XXXXXX)"
cleanup() {
    rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

ARCHIVE_START_LINE="$(awk '/^__ARCHIVE_BELOW__$/ { print NR + 1; exit 0; }' "$0")"
if [[ -z "${ARCHIVE_START_LINE}" ]]; then
    echo "[Installation][ERROR] Invalid installer format (archive marker missing)." >&2
    exit 1
fi

tail -n +"${ARCHIVE_START_LINE}" "$0" | tar -xz -C "${WORK_DIR}"

ENTRY="${WORK_DIR}/Installation/${ENTRY_REL}"
if [[ ! -f "${ENTRY}" ]]; then
    echo "[Installation][ERROR] Extracted payload is missing Installation/${ENTRY_REL}." >&2
    exit 1
fi

exec bash "${ENTRY}" "$@"
exit 0
__ARCHIVE_BELOW__
STUB

# Portable in-place edit (BSD/macOS sed -i needs a suffix arg; GNU does not).
sed "s|__ENTRY_REL__|${ENTRY_REL}|" "${out_file}" > "${out_file}.tmp" && mv "${out_file}.tmp" "${out_file}"

cat "${payload_tar}" >> "${out_file}"
chmod +x "${out_file}"

log "Wrote ${out_file}"
