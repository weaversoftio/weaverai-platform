#!/usr/bin/env bash
set -euo pipefail

# WeaverAI Installer (CoreBundle) — source lives at Installation/core/install.sh.
# Packaged for clients as dist/Installation (self-extractor: core/install.sh + core/registry/ + AppsBundle_installer.sh in payload).
# Core bundle dirs: metalb, gateway, mayastore, lvmlocalpv, keycloak, weaverai (+ registry/ for Zot assets).
# AppsBundle is separate (WeaverAI UI); registry mode: Zot / YourRegistry / InternetAccess
#
# Structure — two step machines:
#   1. Wizard  (run_wizard)          one question per step; type "b" at any prompt to go back.
#   2. Pipeline (run_exec_pipeline)  named steps; a failed step offers retry/skip/back-to-wizard/abort
#                                    and resumes rather than killing the run.
# Everything is written to a transcript on disk (see init_transcript).
#
# BASH PORTABILITY: target is bash 3.2-compatible constructs (no `declare -A`, no mapfile,
# no ${v,,}). Under `set -u` on bash 3.2, "${arr[@]}" on an EMPTY array is fatal — always
# use "${arr[@]:-}" or guard with ${#arr[@]}.
#
# ERREXIT: a subshell/function on the left of `||`, or in an `if`, runs with errexit
# SUPPRESSED, and an inner `set -e` is ignored. A step invoked that way keeps running past
# a failed command and reports success. The only safe idiom, used by run_step, is:
#     set +e; ( set -e; fn ); rc=$?; set -e
# with nothing between the subshell and `rc=$?`.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR=""
CORE_BUNDLE_WORK_DIR=""
VALIDATE_ONLY=false
USE_ANSWERS=false

# State/log dir and answer file are resolved at runtime (see resolve_state_dir): SCRIPT_DIR is
# a mktemp dir that the self-extractor deletes on exit, so nothing durable may live there.
STATE_DIR=""
TRANSCRIPT=""
ANSWERS_FILE=""
LEGACY_ANSWERS_FILE="${SCRIPT_DIR}/install-answers.env"
LOG_KEEP=20

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m'

REGISTRY_MODE=""
REGISTRY_HOST=""
# Default offered by the Zot registry-host prompt (override with WEAVERAI_REGISTRY_HOST).
DEFAULT_REGISTRY_HOST="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"
# Catalog/bundle YAMLs carry this placeholder token for the registry host; it is
# rewritten to the real REGISTRY_HOST at install time. Do not change it.
REGISTRY_PLACEHOLDER="weaverai-registry.local"
# Public registry the WeaverAI platform images (backend/frontend) are published to.
# Used in InternetAccess mode; Zot/YourRegistry modes mirror them into your registry.
PUBLIC_PLATFORM_REGISTRY="${WEAVERAI_PUBLIC_REGISTRY:-docker.io/weaversoft}"
REGISTRY_USER=""
REGISTRY_PASSWORD=""
REGISTRY_INSECURE=false
REGISTRY_CA_FILE=""
# install-zot.sh auto-generates and persists an admin password here when the operator
# leaves REGISTRY_PASSWORD blank. Steps run in independent subshells (see step_kind), so
# they can't share an in-memory update after zot-seed runs — each re-reads this file.
ZOT_ADMIN_CREDS_FILE="/opt/zot/auth/admin-credentials"
BACKEND_PVC_SIZE=""
INSTALL_METALLB=false
METALLB_INTERFACE=""
INSTALL_GATEWAY=false
INSTALL_KEYCLOAK=false
KEYCLOAK_HOSTNAME=""
KEYCLOAK_ADMIN_PASSWORD=""
CLUSTER_NAME=""
STORAGE_BACKEND=""          # none | mayastor | lvmlocalpv
INSTALL_MAYASTOR=false      # derived from STORAGE_BACKEND
INSTALL_LVMLOCALPV=false    # derived from STORAGE_BACKEND
LVM_VG_NAME=""
CORE_BUNDLE_PATH=""
PLATFORM_NAMESPACE="platform"
GATEWAY_HOSTNAME="*.example.com"
PLATFORM_HOSTNAME="platform.example.com"
API_HOSTNAME="api.platform.example.com"
METALLB_IP_RANGE=""
METALLB_IP_MODE=""
METALLB_IP_LIST=""
MAYASTOR_NODE=""
MAYASTOR_DISK_URI=""
MAYASTOR_ALLOW_HOST_TUNING=false
MAYASTOR_HUGEPAGES_MIB="2048"
MAYASTOR_HUGEPAGES_2MI="1024"
ENABLE_GATEWAY_TLS=false
GATEWAY_SCHEME="http"
GATEWAY_TLS_SECRET_NAME="tls-certificate"
GATEWAY_TLS_CERT_FILE=""
GATEWAY_TLS_KEY_FILE=""
GATEWAY_TLS_CA_BUNDLE_FILE=""
APPS_BUNDLE_PATH=""
APPS_BUNDLE_FROM_CLI=false
APPS_CONFIGS_PATH=""
APPS_CONFIGS_FROM_CLI=false
ZOT_BUNDLE_PATH=""
ZOT_BUNDLE_FROM_CLI=false
INSTALL_ZOT=""
_CORE_BUNDLE_PATH_INPUT=""
USE_ZOT_BUNDLE=false        # derived: zot mode + a ZotBundle was supplied
_answered_vars=()

# Wizard/pipeline control. Helpers signal via these globals rather than return codes,
# because `helper || return $?` would put the helper in a `||` context and disable errexit
# inside it (see ERREXIT note above).
WIZ_SIGNAL=""               # "" | back | skip | jump
WIZ_JUMP=""
REPLY_VALUE=""
MENU_CHOICE=""
CURRENT_BEGIN_MARK=""
STEP_INTERRUPTED=0

EXEC_STEPS=()
EXEC_STATUS=()              # pending | done | skipped | n/a
EXEC_SIG=()
SKIPPED_STEPS=()
INSTALLED_COMPONENTS=()
ORPHAN_NOTES=()

log_info() { echo -e "${BLUE}[INFO]${NC} $*"; }
log_success() { echo -e "${GREEN}[OK]${NC} $*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*" >&2; }
die() { log_error "$*"; exit 1; }

log_banner() {
    echo
    echo -e "${CYAN}==============================================${NC}"
    echo -e "${CYAN}$*${NC}"
    echo -e "${CYAN}==============================================${NC}"
}

# OS-aware system CA trust helper (Debian update-ca-certificates / RHEL update-ca-trust).
# Shipped under registry/ alongside install-zot.sh; reachable whether run from core/ or a bundle.
for _ca_dir in "${SCRIPT_DIR}/registry" "${SCRIPT_DIR}/core/registry"; do
    if [[ -f "${_ca_dir}/ca-trust.sh" ]]; then
        # shellcheck source=registry/ca-trust.sh
        source "${_ca_dir}/ca-trust.sh"
        break
    fi
done

# Fallback: if the shared helper could not be located (some bundle layouts ship
# registry/ only under the interactively-provided CoreBundle), define it inline so
# CA-trust handling always works. Keep in sync with core/registry/ca-trust.sh.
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

cleanup() {
    if [[ -n "${WORK_DIR}" && -d "${WORK_DIR}" ]]; then
        rm -rf "${WORK_DIR}"
    fi
    if [[ -n "${CORE_BUNDLE_WORK_DIR}" && -d "${CORE_BUNDLE_WORK_DIR}" ]]; then
        rm -rf "${CORE_BUNDLE_WORK_DIR}"
    fi
    if [[ -n "${TRANSCRIPT}" ]]; then
        echo
        echo -e "${CYAN}Install log: ${TRANSCRIPT}${NC}" >&2
    fi
}
trap cleanup EXIT

usage() {
    cat <<'EOF'
Usage:
  ./install.sh [options]

Options:
  --validate-only        Run the wizard + bundle/preflight checks, then stop. Installs nothing.
  --apps-bundle <path>   AppsBundle .tar.gz to deploy after core install (skips the prompt).
  --apps-configs <path>  Directory of app configs (pipeline.yaml/charts) to sync to the catalog
                         after core install. Auto-detected as <zot-bundle-root>/apps when present.
                         Takes precedence over --apps-bundle.
  --zot-bundle <path>    Prebuilt ZotBundle .tar.gz or extracted directory with images already in
                         OCI layout. Zot mode then needs no docker and performs no image push.
  --use-answers          Treat the answer file as final: skip questions it already answers
                         instead of offering them as editable defaults. For unattended runs.
  --log-dir <path>       Where to write the install transcript and answer file.
  -h, --help             Show this help.

Navigation:
  Type "b" (or "back") at any wizard question to return to the previous one.
  Use "\b" if you need to enter a literal "b".

When a step fails you get a menu: retry it, skip it, go back to the questions and resume,
view the log, or abort. Progress is kept for the duration of the run.

Answer file:
  Inputs are saved to install-answers.env in the log dir (see --log-dir) and pre-fill the
  prompts on the next run. Edit it to change defaults between runs.
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --validate-only)
                VALIDATE_ONLY=true
                shift
                ;;
            --apps-bundle)
                [[ -n "${2:-}" ]] || die "--apps-bundle requires a path"
                APPS_BUNDLE_PATH="$2"
                APPS_BUNDLE_FROM_CLI=true
                shift 2
                ;;
            --apps-configs)
                [[ -n "${2:-}" ]] || die "--apps-configs requires a path"
                APPS_CONFIGS_PATH="$2"
                APPS_CONFIGS_FROM_CLI=true
                shift 2
                ;;
            --zot-bundle)
                [[ -n "${2:-}" ]] || die "--zot-bundle requires a path"
                ZOT_BUNDLE_PATH="$2"
                ZOT_BUNDLE_FROM_CLI=true
                shift 2
                ;;
            --use-answers)
                USE_ANSWERS=true
                shift
                ;;
            --log-dir)
                [[ -n "${2:-}" ]] || die "--log-dir requires a path"
                STATE_DIR="$2"
                shift 2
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

require_file() {
    local path="$1"
    [[ -f "${path}" ]] || die "Required file not found: ${path}"
}

# ---------------------------------------------------------------------------
# Transcript + terminal fd
# ---------------------------------------------------------------------------

# SCRIPT_DIR is unusable for anything durable: create-installation.sh builds a
# self-extractor whose stub extracts into `mktemp -d` and rm -rf's it on exit.
resolve_state_dir() {
    local base
    if [[ -n "${STATE_DIR}" ]]; then
        mkdir -p "${STATE_DIR}" 2>/dev/null \
            || die "Cannot create --log-dir: ${STATE_DIR}"
        [[ -w "${STATE_DIR}" ]] || die "--log-dir is not writable: ${STATE_DIR}"
        return 0
    fi
    for base in /var/log/weaverai "${HOME:-}/.weaverai" "${PWD}" /tmp; do
        case "${base}" in ""|"/.weaverai") continue ;; esac
        mkdir -p "${base}" 2>/dev/null || continue
        if : > "${base}/.weaverai-write-test.$$" 2>/dev/null; then
            rm -f "${base}/.weaverai-write-test.$$"
            STATE_DIR="${base}"
            return 0
        fi
    done
    die "Found no writable location for the install log (tried /var/log/weaverai, \$HOME/.weaverai, \$PWD, /tmp)"
}

init_transcript() {
    local ts
    ts="$(date -u +%Y%m%d-%H%M%SZ)"
    TRANSCRIPT="${STATE_DIR}/weaverai-install-${ts}.log"
    : > "${TRANSCRIPT}" || die "Cannot write ${TRANSCRIPT}"

    # One tee for the whole run. Per-step logs are slices of this file (see show_step_tail);
    # piping each step separately would break `read` in the steps that prompt and would
    # make the step's exit code depend on PIPESTATUS.
    # `exec tee` so the process substitution does not leave a spare bash behind.
    exec > >(exec tee -a "${TRANSCRIPT}") 2>&1

    # fd 3 is the human. Immune to the redirection above and to anything a step does.
    if [[ -r /dev/tty && -w /dev/tty ]]; then
        exec 3</dev/tty
    else
        exec 3<&0
    fi

    log_info "Install log: ${TRANSCRIPT}"
    prune_old_logs
    return 0
}

prune_old_logs() {
    local count files
    files="$(ls -1t "${STATE_DIR}"/weaverai-install-*.log 2>/dev/null || true)"
    [[ -n "${files}" ]] || return 0
    count="$(printf '%s\n' "${files}" | wc -l | tr -d '[:space:]')"
    if [[ "${count}" =~ ^[0-9]+$ ]] && (( count > LOG_KEEP )); then
        printf '%s\n' "${files}" | tail -n +$(( LOG_KEEP + 1 )) | while IFS= read -r old; do
            [[ -n "${old}" ]] && rm -f "${old}"
        done
    fi
    return 0
}

# tee is asynchronous, so wait for the marker to land before slicing the transcript.
transcript_barrier() {
    local needle="$1" i=0
    while (( i < 50 )); do
        if grep -F -q -- "${needle}" "${TRANSCRIPT}" 2>/dev/null; then
            return 0
        fi
        i=$(( i + 1 ))
        sleep 0.1 2>/dev/null || sleep 1
    done
    return 0
}

# Everything after the LAST occurrence of the begin marker = this step's newest attempt.
# index() rather than a regex: markers contain (), = and * which a regex would misread.
show_step_tail() {
    local begin="$1" lines="${2:-30}"
    # Goes to the terminal, not to stderr: stderr is tee'd into the transcript, and this
    # text IS a slice of the transcript — echoing it back would duplicate it on every
    # failure. Nothing is lost when there is no tty, because the content is already logged.
    local sink=/dev/tty
    [[ -w /dev/tty ]] || sink=/dev/stderr
    {
        echo "----- output of this step (last ${lines} lines) -----"
        awk -v m="${begin}" 'index($0,m){out="";next}{out=out $0 "\n"}END{printf "%s",out}' \
            "${TRANSCRIPT}" 2>/dev/null | tail -n "${lines}"
        echo "-----------------------------------------------------"
    } > "${sink}" 2>/dev/null || true
    return 0
}

view_transcript() {
    # stdout is the tee pipe, so a pager has to be pointed at the terminal explicitly.
    if command -v less >/dev/null 2>&1 && [[ -w /dev/tty ]]; then
        less -R -- "${TRANSCRIPT}" <&3 >/dev/tty || true
    else
        tail -n 400 -- "${TRANSCRIPT}" >&2
    fi
    return 0
}

# ---------------------------------------------------------------------------
# Answer file
# ---------------------------------------------------------------------------

load_answers_file() {
    local file="$1"
    [[ -f "${file}" ]] || return 0
    local line
    while IFS= read -r line; do
        [[ "${line}" =~ ^[[:space:]]*# ]] && continue
        [[ "${line}" =~ ^[[:space:]]*$ ]] && continue
        if [[ "${line}" =~ ^([A-Z_][A-Z0-9_]*)= ]]; then
            _answered_vars[${#_answered_vars[@]}]="${BASH_REMATCH[1]}"
        fi
    done < "${file}"
    # shellcheck disable=SC1090
    source "${file}"
    log_info "Loaded ${#_answered_vars[@]} saved answers from ${file}"
    if [[ "${USE_ANSWERS}" == "true" ]]; then
        log_info "--use-answers: questions already answered by that file will be skipped."
    else
        log_info "Saved values pre-fill the prompts; press Enter to accept each one."
    fi
    return 0
}

# With --use-answers, a variable supplied by the answer file suppresses its question.
# Without it (the default) the value only pre-fills the prompt, which is what keeps
# back-navigation reachable — a short-circuit here would make every step return instantly.
is_answered() {
    local var_name="$1" v
    [[ "${USE_ANSWERS}" == "true" ]] || return 1
    for v in "${_answered_vars[@]:-}"; do
        [[ "${v}" == "${var_name}" ]] && return 0
    done
    return 1
}

# Only non-empty values are written: an empty key used to come back as "answered but blank"
# and make the prompt helpers die instead of re-asking.
save_answers() {
    local file="$1" tmp
    tmp="${file}.tmp.$$"
    {
        echo "# WeaverAI Installer Answer File — generated $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "# Edit to change the defaults offered on the next run."
        echo
        _emit_answer REGISTRY_MODE
        _emit_answer REGISTRY_HOST
        _emit_answer REGISTRY_INSECURE
        _emit_answer REGISTRY_CA_FILE
        _emit_answer REGISTRY_USER
        _emit_answer INSTALL_ZOT
        _emit_answer ZOT_BUNDLE_PATH
        _emit_answer INSTALL_METALLB
        _emit_answer INSTALL_GATEWAY
        _emit_answer STORAGE_BACKEND
        _emit_answer LVM_VG_NAME
        _emit_answer GATEWAY_HOSTNAME
        _emit_answer ENABLE_GATEWAY_TLS
        _emit_answer GATEWAY_TLS_SECRET_NAME
        _emit_answer GATEWAY_TLS_CERT_FILE
        _emit_answer GATEWAY_TLS_KEY_FILE
        _emit_answer GATEWAY_TLS_CA_BUNDLE_FILE
        _emit_answer PLATFORM_HOSTNAME
        _emit_answer API_HOSTNAME
        _emit_answer METALLB_IP_MODE
        _emit_answer METALLB_IP_RANGE
        _emit_answer METALLB_IP_LIST
        _emit_answer METALLB_INTERFACE
        _emit_answer_value CORE_BUNDLE_PATH "${_CORE_BUNDLE_PATH_INPUT}"
        _emit_answer APPS_BUNDLE_PATH
        _emit_answer APPS_CONFIGS_PATH
        _emit_answer MAYASTOR_NODE
        _emit_answer MAYASTOR_ALLOW_HOST_TUNING
        _emit_answer MAYASTOR_HUGEPAGES_MIB
        _emit_answer MAYASTOR_DISK_URI
        _emit_answer BACKEND_PVC_SIZE
        _emit_answer INSTALL_KEYCLOAK
        _emit_answer KEYCLOAK_HOSTNAME
        _emit_answer CLUSTER_NAME
    } > "${tmp}" && mv "${tmp}" "${file}"
    log_success "Answers saved to ${file}"
    return 0
}

_emit_answer() {
    local var="$1"
    _emit_answer_value "${var}" "${!var}"
}

_emit_answer_value() {
    local var="$1" value="$2"
    [[ -n "${value}" ]] || return 0
    printf '%s=%s\n' "${var}" "${value}"
    return 0
}

# ---------------------------------------------------------------------------
# Prompt primitives
#
# All of these ALWAYS return 0 and communicate "back" through WIZ_SIGNAL. Prompt text goes
# to stderr and input comes from fd 3, because `read -p` only renders its prompt when stdin
# is a terminal — which is not true once stdout/stderr are redirected into the transcript.
# ---------------------------------------------------------------------------

ask() {
    local text="$1" value=""
    REPLY_VALUE=""
    printf '%s' "${text}" >&2
    if ! IFS= read -r value <&3; then
        echo >&2
        die "Unexpected end of input on the terminal. This installer is interactive; run it from a terminal (or use --use-answers with a complete answer file)."
    fi
    case "${value}" in
        b|B|back|BACK)
            WIZ_SIGNAL="back"
            return 0
            ;;
        '\'*)
            # "\b" enters a literal "b" for the rare answer that really is one character.
            value="${value#\\}"
            ;;
    esac
    REPLY_VALUE="${value}"
    return 0
}

prompt_default() {
    local text="$1" fallback="$2" var="$3" def
    if is_answered "${var}"; then
        [[ -n "${!var}" ]] || printf -v "${var}" '%s' "${fallback}"
        log_info "${var}=${!var} (from answer file)"
        return 0
    fi
    def="${!var}"
    [[ -n "${def}" ]] || def="${fallback}"
    ask "${text} [${def}] (b=back): "
    if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
    [[ -n "${REPLY_VALUE}" ]] || REPLY_VALUE="${def}"
    printf -v "${var}" '%s' "${REPLY_VALUE}"
    log_info "${var}=${!var}"
    return 0
}

prompt_optional() {
    # Like prompt_default but an empty answer really means empty, even if the variable
    # currently holds a value. Used for "leave blank to skip" questions.
    local text="$1" var="$2" def
    if is_answered "${var}"; then
        log_info "${var}=${!var} (from answer file)"
        return 0
    fi
    def="${!var}"
    if [[ -n "${def}" ]]; then
        ask "${text} [${def}, or \"-\" to clear] (b=back): "
    else
        ask "${text} (blank to skip, b=back): "
    fi
    if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
    if [[ -z "${REPLY_VALUE}" ]]; then
        REPLY_VALUE="${def}"
    elif [[ "${REPLY_VALUE}" == "-" ]]; then
        REPLY_VALUE=""
    fi
    printf -v "${var}" '%s' "${REPLY_VALUE}"
    log_info "${var}=${!var}"
    return 0
}

prompt_required() {
    local text="$1" var="$2" def
    if is_answered "${var}"; then
        [[ -n "${!var}" ]] || die "Answer file: ${var} is required but empty"
        log_info "${var}=${!var} (from answer file)"
        return 0
    fi
    def="${!var}"
    while : ; do
        if [[ -n "${def}" ]]; then
            ask "${text} [${def}] (b=back): "
        else
            ask "${text} (b=back): "
        fi
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${REPLY_VALUE}" && -n "${def}" ]]; then
            REPLY_VALUE="${def}"
        fi
        if [[ -n "${REPLY_VALUE}" ]]; then
            printf -v "${var}" '%s' "${REPLY_VALUE}"
            log_info "${var}=${!var}"
            return 0
        fi
        log_error "A value is required."
    done
}

prompt_secret() {
    local text="$1" var="$2" value=""
    printf '%s' "${text}" >&2
    if ! IFS= read -r -s value <&3; then
        echo >&2
        die "Unexpected end of input while reading a secret."
    fi
    echo >&2
    printf -v "${var}" '%s' "${value}"
    return 0
}

prompt_yes_no() {
    local text="$1" dflt="$2" var="$3" disp cur norm
    if is_answered "${var}"; then
        cur="${!var}"
        [[ "${cur}" == "true" || "${cur}" == "false" ]] || \
            die "Answer file: ${var} must be 'true' or 'false', got '${cur}'"
        log_info "${var}=${cur} (from answer file)"
        return 0
    fi
    # A value already held by the variable (saved answer, or an earlier pass through this
    # question before the user pressed "b") becomes the offered default.
    cur="${!var}"
    case "${cur}" in
        true)  dflt="y" ;;
        false) dflt="n" ;;
    esac
    if [[ "${dflt}" == "y" ]]; then disp="[Y/n]"; else disp="[y/N]"; fi
    while : ; do
        ask "${text} ${disp} (b=back): "
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        [[ -n "${REPLY_VALUE}" ]] || REPLY_VALUE="${dflt}"
        norm="$(printf '%s' "${REPLY_VALUE}" | tr '[:upper:]' '[:lower:]')"
        case "${norm}" in
            y|yes) printf -v "${var}" '%s' "true";  log_info "${var}=true";  return 0 ;;
            n|no)  printf -v "${var}" '%s' "false"; log_info "${var}=false"; return 0 ;;
            *)     log_error "Please answer y or n." ;;
        esac
    done
}

# prompt_select_option <prompt> <VAR> <option>...
prompt_select_option() {
    local text="$1" var="$2"
    shift 2
    local options=("$@")
    local choice="" idx=1 opt found=false cur

    [[ "${#options[@]}" -gt 0 ]] || die "prompt_select_option called with no options"

    if is_answered "${var}"; then
        cur="${!var}"
        for opt in "${options[@]}"; do
            [[ "${opt}" == "${cur}" ]] && found=true && break
        done
        [[ "${found}" == "true" ]] || \
            die "Answer file: ${var}='${cur}' is not a valid option (${options[*]})"
        log_info "${var}=${cur} (from answer file)"
        return 0
    fi

    cur="${!var}"
    {
        echo "${text}"
        for opt in "${options[@]}"; do
            if [[ "${opt}" == "${cur}" ]]; then
                echo "  ${idx}) ${opt}   <- current"
            else
                echo "  ${idx}) ${opt}"
            fi
            idx=$(( idx + 1 ))
        done
    } >&2

    while : ; do
        if [[ -n "${cur}" ]]; then
            ask "Select [1-${#options[@]}] (Enter keeps ${cur}, b=back): "
        else
            ask "Select [1-${#options[@]}] (b=back): "
        fi
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${REPLY_VALUE}" && -n "${cur}" ]]; then
            log_info "${var}=${cur}"
            return 0
        fi
        choice="${REPLY_VALUE}"
        if [[ "${choice}" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#options[@]} )); then
            printf -v "${var}" '%s' "${options[$(( choice - 1 ))]}"
            log_info "${var}=${!var}"
            return 0
        fi
        log_error "Invalid selection."
    done
}

# prompt_select_labeled <prompt> <VAR> <value1> <label1> [<value2> <label2> ...]
# Menu that shows friendly labels but stores short values.
prompt_select_labeled() {
    local text="$1" var="$2"
    shift 2
    local values=() labels=()
    while [[ $# -gt 1 ]]; do
        values[${#values[@]}]="$1"
        labels[${#labels[@]}]="$2"
        shift 2
    done
    [[ "${#values[@]}" -gt 0 ]] || die "prompt_select_labeled called with no options"

    local cur idx=1 i choice found=false
    if is_answered "${var}"; then
        cur="${!var}"
        for i in "${values[@]}"; do
            [[ "${i}" == "${cur}" ]] && found=true && break
        done
        [[ "${found}" == "true" ]] || \
            die "Answer file: ${var}='${cur}' is not a valid option (${values[*]})"
        log_info "${var}=${cur} (from answer file)"
        return 0
    fi

    cur="${!var}"
    {
        echo "${text}"
        idx=1
        while (( idx <= ${#values[@]} )); do
            if [[ "${values[$(( idx - 1 ))]}" == "${cur}" ]]; then
                echo "  ${idx}) ${labels[$(( idx - 1 ))]}   <- current"
            else
                echo "  ${idx}) ${labels[$(( idx - 1 ))]}"
            fi
            idx=$(( idx + 1 ))
        done
    } >&2

    while : ; do
        if [[ -n "${cur}" ]]; then
            ask "Select [1-${#values[@]}] (Enter keeps ${cur}, b=back): "
        else
            ask "Select [1-${#values[@]}] (b=back): "
        fi
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${REPLY_VALUE}" && -n "${cur}" ]]; then
            log_info "${var}=${cur}"
            return 0
        fi
        choice="${REPLY_VALUE}"
        if [[ "${choice}" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#values[@]} )); then
            printf -v "${var}" '%s' "${values[$(( choice - 1 ))]}"
            log_info "${var}=${!var}"
            return 0
        fi
        log_error "Invalid selection."
    done
}

# ---------------------------------------------------------------------------
# Small shared helpers (unchanged behaviour)
# ---------------------------------------------------------------------------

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
    if [[ -z "${platform_host}" ]]; then
        echo "auth.example.com"
        return 0
    fi
    # Replace the leftmost label with "auth" — pure shell, so python3 is not required
    # this early (preflight checks for python3 separately, for the component installers).
    if [[ "${platform_host}" == *.* ]]; then
        echo "auth.${platform_host#*.}"
    else
        echo "auth.${platform_host}"
    fi
}

hostname_matches_pattern() {
    local host="$1"
    local pattern="$2"
    local suffix=""

    [[ -n "${host}" && -n "${pattern}" ]] || return 1
    if [[ "${pattern}" == "*" ]]; then
        return 0
    fi
    if [[ "${host}" == "${pattern}" ]]; then
        return 0
    fi
    if [[ "${pattern}" == \*.* ]]; then
        suffix="${pattern#*.}"
        [[ "${host}" == *".${suffix}" ]] || return 1
        [[ "${host}" != "${suffix}" ]] || return 1
        return 0
    fi
    return 1
}

escape_sed_replacement() {
    printf '%s' "$1" | sed 's/[&#\\]/\\&/g'
}

trim_quotes() {
    local value="$1"
    value="${value%\"}"
    value="${value#\"}"
    echo "${value}"
}

component_dir() {
    local component="$1"
    echo "${CORE_BUNDLE_PATH}/${component}"
}

component_chart() {
    local dir="$1"
    local charts=()
    shopt -s nullglob
    charts=("${dir}"/*.tgz)
    shopt -u nullglob
    if [[ "${#charts[@]}" -gt 0 ]]; then
        echo "${charts[0]}"
    fi
}

# The components that may be installed, in dependency order.
ALL_COMPONENTS=(metalb gateway keycloak mayastore lvmlocalpv weaverai)

component_selected() {
    case "$1" in
        metalb)     [[ "${INSTALL_METALLB}" == "true" ]] ;;
        gateway)    [[ "${INSTALL_GATEWAY}" == "true" ]] ;;
        keycloak)   [[ "${INSTALL_KEYCLOAK}" == "true" ]] ;;
        mayastore)  [[ "${INSTALL_MAYASTOR}" == "true" ]] ;;
        lvmlocalpv) [[ "${INSTALL_LVMLOCALPV}" == "true" ]] ;;
        weaverai)   return 0 ;;
        *)          return 1 ;;
    esac
}

selected_components() {
    local c
    for c in "${ALL_COMPONENTS[@]}"; do
        if component_selected "${c}"; then
            echo "${c}"
        fi
    done
    return 0
}

extract_effective_chart_images() {
    local chart_file="$1"
    local values_file="$2"
    local release_name="$3"

    [[ -f "${chart_file}" ]] || return 0
    [[ -f "${values_file}" ]] || return 0

    helm template "${release_name}" "${chart_file}" -f "${values_file}" --namespace "${PLATFORM_NAMESPACE}" 2>/dev/null \
      | awk '
          /^[[:space:]]*image:[[:space:]]*/ {
              line=$0
              sub(/^[[:space:]]*image:[[:space:]]*/, "", line)
              gsub(/^"|"$/, "", line)
              gsub(/[[:space:]]+$/, "", line)
              if (length(line) > 0) print line
          }
      ' \
      | awk '!seen[$0]++'
}

extract_image_tar_repotags() {
    local image_tar="$1"
    [[ -f "${image_tar}" ]] || return 0

    # Extract every image reference listed in manifest.json RepoTags arrays.
    tar -xOf "${image_tar}" manifest.json 2>/dev/null \
      | tr -d '\n' \
      | sed 's/},{/}\n{/g' \
      | sed -n 's/.*"RepoTags":\[\([^]]*\)\].*/\1/p' \
      | tr ',' '\n' \
      | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' \
      | sed 's/^"//;s/"$//' \
      | awk 'NF'
}

map_image_to_registry() {
    local image="$1"
    local target_registry="$2"
    local remainder="${image}"
    local first_segment="${image%%/*}"
    if [[ "${image}" == */* ]]; then
        if [[ "${first_segment}" == *.* || "${first_segment}" == *:* || "${first_segment}" == "localhost" ]]; then
            remainder="${image#*/}"
        fi
    fi
    echo "${target_registry}/${remainder}"
}

validate_component_image_parity() {
    local component="$1"
    local image_tar chart_file
    image_tar="$(component_dir "${component}")/image.tar"
    chart_file="$(component_chart "$(component_dir "${component}")")"

    [[ -f "${image_tar}" ]] || return 0
    [[ -n "${chart_file}" ]] || return 0

    local src_values_file
    src_values_file="$(component_dir "${component}")/values.yaml"

    local required_images=()
    local image=""
    while IFS= read -r image; do
        [[ -n "${image}" ]] || continue
        if [[ "${REGISTRY_MODE}" != "internet" ]]; then
            required_images[${#required_images[@]}]="$(map_image_to_registry "${image}" "${REGISTRY_HOST}")"
        else
            required_images[${#required_images[@]}]="${image}"
        fi
    done < <(extract_effective_chart_images "${chart_file}" "${src_values_file}" "parity-${component}")

    [[ "${#required_images[@]}" -gt 0 ]] || return 0

    local available_images=()
    while IFS= read -r image; do
        [[ -n "${image}" ]] || continue
        if [[ "${REGISTRY_MODE}" != "internet" ]]; then
            available_images[${#available_images[@]}]="$(map_image_to_registry "${image}" "${REGISTRY_HOST}")"
        else
            available_images[${#available_images[@]}]="${image}"
        fi
    done < <(extract_image_tar_repotags "${image_tar}")

    local missing=()
    local required found available
    for required in "${required_images[@]}"; do
        found=false
        for available in "${available_images[@]:-}"; do
            if [[ "${available}" == "${required}" ]]; then
                found=true
                break
            fi
        done
        if [[ "${found}" == "false" ]]; then
            missing[${#missing[@]}]="${required}"
        fi
    done

    if [[ "${#missing[@]}" -gt 0 ]]; then
        log_error "Image parity check failed for component ${component}. Chart requires images missing from bundled image.tar:"
        for image in "${missing[@]}"; do
            log_error "  - ${image}"
        done
        die "Update CoreBundle image.tar for ${component} to match chart-declared images before running installer."
    fi
    return 0
}

quantity_to_gib() {
    local value="$1"
    value="$(trim_quotes "${value}")"
    [[ -n "${value}" ]] || { echo 0; return 0; }

    case "${value}" in
        *Ti) echo $(( ${value%Ti} * 1024 )) ;;
        *Gi) echo "${value%Gi}" ;;
        *Mi) echo $(( ${value%Mi} / 1024 )) ;;
        *Ki) echo $(( ${value%Ki} / 1048576 )) ;;
        *[0-9])
            if [[ "${value}" =~ ^[0-9]+$ ]]; then
                if (( value > 1099511627776 )); then
                    echo $(( value / 1073741824 ))
                else
                    echo "${value}"
                fi
            else
                echo 0
            fi
            ;;
        *)
            echo 0
            ;;
    esac
    return 0
}

detect_mayastor_pool_free_gib() {
    local line free_gib=0
    while IFS= read -r line; do
        [[ -n "${line}" ]] || continue
        IFS='|' read -r pool status available capacity used available_bytes capacity_bytes used_bytes <<< "${line}"
        [[ -n "${pool}" ]] || continue
        [[ "${status}" == "Online" ]] || continue

        local available_gib=0 capacity_gib=0 used_gib=0
        available_gib="$(quantity_to_gib "${available}")"
        capacity_gib="$(quantity_to_gib "${capacity}")"
        used_gib="$(quantity_to_gib "${used}")"
        if (( available_gib == 0 )); then
            available_gib="$(quantity_to_gib "${available_bytes}")"
        fi
        if (( capacity_gib == 0 )); then
            capacity_gib="$(quantity_to_gib "${capacity_bytes}")"
        fi
        if (( used_gib == 0 )); then
            used_gib="$(quantity_to_gib "${used_bytes}")"
        fi
        if (( available_gib == 0 && capacity_gib > 0 && used_gib >= 0 )); then
            available_gib=$(( capacity_gib - used_gib ))
        fi
        if (( available_gib > free_gib )); then
            free_gib="${available_gib}"
        fi
    done < <(kubectl get diskpool -n "${PLATFORM_NAMESPACE}" -o jsonpath='{range .items[*]}{.metadata.name}{"|"}{.status.pool_status}{"|"}{.status.available}{"|"}{.status.capacity}{"|"}{.status.used}{"|"}{.status.availableBytes}{"|"}{.status.capacityBytes}{"|"}{.status.usedBytes}{"\n"}{end}' 2>/dev/null || true)

    echo "${free_gib}"
    return 0
}

configure_containerd_registry_ca() {
    local registry_host="$1"
    local ca_file="$2"

    [[ -n "${registry_host}" ]] || return 0
    [[ -n "${ca_file}" ]] || return 0

    if [[ "${VALIDATE_ONLY}" == "true" ]]; then
        return 0
    fi

    if [[ $EUID -ne 0 ]]; then
        log_warn "Not running as root: configure containerd manually, e.g. sudo mkdir -p /etc/containerd/certs.d/${registry_host} && sudo tee /etc/containerd/certs.d/${registry_host}/hosts.toml >/dev/null <<'EOF'
server = \"https://${registry_host}\"

[host.\"https://${registry_host}\"]
  ca = \"${ca_file}\"
EOF"
        return 0
    fi

    if [[ ! -f "${ca_file}" ]]; then
        log_warn "CA file not found for containerd: ${ca_file} (skipping containerd setup)."
        return 0
    fi

    local cert_dir="/etc/containerd/certs.d/${registry_host}"
    local hosts_file="${cert_dir}/hosts.toml"
    local desired auth_block=""
    mkdir -p "${cert_dir}"

    # Node-level image pulls (kubelet -> containerd) go straight to this hosts.toml, not
    # through `docker login` or any imagePullSecret, so once the registry requires auth the
    # credential has to live here too or every pod on this node starts failing ImagePullBackOff.
    if [[ -n "${REGISTRY_USER}" && -n "${REGISTRY_PASSWORD}" ]]; then
        local auth_b64
        auth_b64="$(printf '%s:%s' "${REGISTRY_USER}" "${REGISTRY_PASSWORD}" | base64 -w0)"
        auth_block="
  [host.\"https://${registry_host}\".header]
    Authorization = \"Basic ${auth_b64}\""
    fi

    # containerd registry trust: https://github.com/containerd/containerd/blob/main/docs/hosts.md
    desired="$(cat <<EOF
server = "https://${registry_host}"

[host."https://${registry_host}"]
  ca = "${ca_file}"${auth_block}
EOF
)"

    # Skip the write and the restart when nothing changes — restarting containerd churns
    # every pod on the node, which is a nasty side effect for a retried step.
    if [[ -f "${hosts_file}" ]] && [[ "$(cat "${hosts_file}")" == "${desired}" ]]; then
        log_info "containerd hosts.toml already current at ${hosts_file}"
        return 0
    fi

    printf '%s\n' "${desired}" > "${hosts_file}"
    chmod 600 "${hosts_file}"
    log_success "Installed containerd registry hosts.toml at ${hosts_file}"

    if command -v systemctl >/dev/null 2>&1; then
        # Restart so containerd reloads /etc/containerd/certs.d.
        systemctl restart containerd 2>/dev/null || systemctl restart containerd.service 2>/dev/null || log_warn "Failed to restart containerd (you may need to restart it manually)."
    else
        log_warn "systemctl not found; you may need to restart containerd manually for hosts.toml to take effect."
    fi
    return 0
}

# Re-reads the real Zot admin password from disk when the operator left REGISTRY_PASSWORD
# blank (install-zot.sh auto-generated one). No-op outside zot mode or once a password is
# already known. Call this at the top of any zot-mode step that needs real credentials —
# each EXEC_STEP runs in its own subshell, so an in-memory update from zot-seed never
# reaches later steps.
resolve_zot_admin_credentials() {
    if [[ "${REGISTRY_MODE}" == "zot" && -z "${REGISTRY_PASSWORD}" && -r "${ZOT_ADMIN_CREDS_FILE}" ]]; then
        local ZOT_ADMIN_USER="" ZOT_ADMIN_PASSWORD=""
        # shellcheck disable=SC1090
        source "${ZOT_ADMIN_CREDS_FILE}"
        [[ -n "${ZOT_ADMIN_USER}" ]] && REGISTRY_USER="${ZOT_ADMIN_USER}"
        REGISTRY_PASSWORD="${ZOT_ADMIN_PASSWORD}"
    fi
    return 0
}

# Reachable at all (trust ignored). Answers "is something serving /v2/ there".
is_registry_healthy() {
    local host="$1"
    curl --silent --show-error --insecure --max-time 5 "https://${host}/v2/" >/dev/null 2>&1
}

# Reachable AND trusted by the system CA store. insecure-OK + strict-FAIL means the
# registry is up but this host does not trust it — a trust problem, not a registry problem.
# Once the registry requires auth, an unauthenticated request also gets --fail'd on 401, so
# send credentials when we have them or this would misreport "not trusted" for an auth issue.
is_registry_trusted() {
    local host="$1"
    local args=(--silent --show-error --fail --max-time 5)
    [[ -n "${REGISTRY_USER}" && -n "${REGISTRY_PASSWORD}" ]] && args+=(-u "${REGISTRY_USER}:${REGISTRY_PASSWORD}")
    curl "${args[@]}" "https://${host}/v2/" >/dev/null 2>&1
}

image_to_target() {
    local source_image="$1"
    local target_registry="$2"
    local no_tag="${source_image%:*}"
    local tag="${source_image##*:}"
    if [[ "${source_image}" == "${no_tag}" ]]; then
        tag="latest"
    fi

    local remainder="${no_tag}"
    if [[ "${no_tag}" == */* ]]; then
        remainder="${no_tag#*/}"
    fi

    echo "${target_registry}/${remainder}:${tag}"
}

push_images_for_component() {
    local component="$1"
    local image_tar
    image_tar="$(component_dir "${component}")/image.tar"
    require_file "${image_tar}"

    validate_component_image_parity "${component}"

    log_info "Loading images for ${component} from ${image_tar}"
    local load_output load_rc=0
    load_output="$(docker load -i "${image_tar}" 2>&1)" || load_rc=$?
    if [[ "${load_rc}" -ne 0 ]]; then
        log_error "docker load failed (exit ${load_rc}) for ${component}:"
        echo "${load_output}" >&2
        die "Failed to load images from ${image_tar} — check Docker socket permissions and image integrity"
    fi
    [[ "${load_output}" == *"Loaded image:"* ]] || log_warn "No explicit image lines found in docker load output for ${component}"

    local loaded_images=()
    local line
    while IFS= read -r line; do
        if [[ "${line}" == "Loaded image: "* ]]; then
            loaded_images[${#loaded_images[@]}]="${line#Loaded image: }"
        fi
    done <<< "${load_output}"

    if [[ "${#loaded_images[@]}" -eq 0 ]]; then
        die "Could not determine loaded images from ${image_tar}"
    fi

    local src dst total=0 n=0
    total="${#loaded_images[@]}"
    for src in "${loaded_images[@]}"; do
        n=$(( n + 1 ))
        dst="$(image_to_target "${src}" "${REGISTRY_HOST}")"
        log_info "[${n}/${total}] ${src} -> ${dst}"
        docker tag "${src}" "${dst}" || die "docker tag failed: ${src} -> ${dst}"
        docker push "${dst}" || die "docker push failed: ${dst}"
    done
    return 0
}

rewrite_images_for_component() {
    local component="$1"
    local src_dir
    local dst_dir
    src_dir="$(component_dir "${component}")"
    dst_dir="${WORK_DIR}/${component}"
    # Start from pristine files: a retried staging step must not layer sed rewrites on
    # top of already-rewritten output.
    rm -rf "${dst_dir}"
    mkdir -p "${dst_dir}"
    cp -R "${src_dir}/." "${dst_dir}/"

    if [[ "${REGISTRY_MODE}" != "internet" ]]; then
        # Rewrite image registry references in all YAML files for selected mode.
        local yaml_file
        for yaml_file in "${dst_dir}"/*.yaml "${dst_dir}"/*.yml; do
            [[ -f "${yaml_file}" ]] || continue
            sed -i "s|${REGISTRY_PLACEHOLDER}|${REGISTRY_HOST}|g" "${yaml_file}"
        done
    elif [[ "${component}" == "weaverai" && -f "${dst_dir}/values.yaml" ]]; then
        # InternetAccess: pull the platform's own images straight from the public registry.
        sed -i -E "s|^([[:space:]]*imageRegistry:[[:space:]]*)\"?${REGISTRY_PLACEHOLDER}\"?[[:space:]]*$|\1\"${PUBLIC_PLATFORM_REGISTRY}\"|" "${dst_dir}/values.yaml"
    fi
    return 0
}

render_weaverai_httproute() {
    local component="weaverai"
    local route_file="${WORK_DIR}/${component}/HTTPRoute.yaml"
    if [[ -f "${route_file}" ]]; then
        sed -i "s|{{API_HOSTNAME}}|${API_HOSTNAME}|g" "${route_file}"
        sed -i "s|{{PLATFORM_HOSTNAME}}|${PLATFORM_HOSTNAME}|g" "${route_file}"
    fi
    return 0
}

render_weaverai_values() {
    local values_file="${WORK_DIR}/weaverai/values.yaml"
    local platform_host api_host
    platform_host="$(normalize_hostname "${PLATFORM_HOSTNAME}")"
    api_host="$(normalize_hostname "${API_HOSTNAME}")"
    [[ -f "${values_file}" ]] || return 0

    local allowed_hosts_csv cors_origins_csv
    # Keep Vite host checks fully dynamic for customer environments.
    allowed_hosts_csv="*"

    cors_origins_csv="$(
        {
            echo "http://${platform_host}"
            echo "https://${platform_host}"
            echo "http://${api_host}"
            echo "https://${api_host}"
        } | awk 'NF && !seen[$0]++' | paste -sd',' -
    )"

    local api_url_esc allowed_hosts_esc cors_esc
    api_url_esc="$(escape_sed_replacement "${GATEWAY_SCHEME}://${api_host}")"
    allowed_hosts_esc="$(escape_sed_replacement "${allowed_hosts_csv}")"
    cors_esc="$(escape_sed_replacement "${cors_origins_csv}")"

    sed -i "s#^\\([[:space:]]*VITE_API_URL:[[:space:]]*\\).*#\\1\"${api_url_esc}\"#g" "${values_file}"
    sed -i "s#^\\([[:space:]]*VITE_ALLOWED_HOSTS:[[:space:]]*\\).*#\\1\"${allowed_hosts_esc}\"#g" "${values_file}"
    sed -i "s#^\\([[:space:]]*CORS_ORIGINS:[[:space:]]*\\).*#\\1\"${cors_esc}\"#g" "${values_file}"
    return 0
}

validate_bundle_structure() {
    [[ -d "${CORE_BUNDLE_PATH}" ]] || die "Core bundle path not found: ${CORE_BUNDLE_PATH}"

    local component dir chart
    while IFS= read -r component; do
        [[ -n "${component}" ]] || continue
        dir="$(component_dir "${component}")"
        [[ -d "${dir}" ]] || die "Missing component directory in bundle: ${dir}"
        require_file "${dir}/install.sh"
        require_file "${dir}/values.yaml"
        chart="$(component_chart "${dir}")"
        [[ -n "${chart}" ]] || die "Missing chart .tgz in ${dir}"
        # image.tar is only needed when this run actually pushes images. With a prebuilt
        # ZotBundle the images are already inside the registry payload.
        if [[ "${REGISTRY_MODE}" != "internet" && "${USE_ZOT_BUNDLE}" != "true" ]]; then
            require_file "${dir}/image.tar"
        fi
    done < <(selected_components)
    log_success "Bundle structure looks good."
    return 0
}

preflight_checks() {
    require_cmd kubectl
    require_cmd helm
    require_cmd tar
    require_cmd curl
    require_cmd awk
    require_cmd sed
    # Used by core/metalb/install.sh and the AppsBundle installer.
    require_cmd python3
    # Used by render_weaverai_values.
    require_cmd paste

    # docker is only needed to load and push image tars. A prebuilt ZotBundle already
    # contains the images, so Zot mode with a bundle needs no docker at all.
    if [[ "${REGISTRY_MODE}" != "internet" && "${USE_ZOT_BUNDLE}" != "true" ]]; then
        require_cmd docker
    fi
    if [[ "${USE_ZOT_BUNDLE}" == "true" ]]; then
        log_info "ZotBundle supplied: docker is not required on this host."
    fi

    if [[ "${VALIDATE_ONLY}" == "false" ]]; then
        kubectl cluster-info >/dev/null 2>&1 || die "kubectl is not connected to a cluster"
    fi
    log_success "Preflight checks passed."
    return 0
}

print_summary() {
    log_banner "WeaverAI installation summary"
    echo "Registry mode: ${REGISTRY_MODE}"
    if [[ "${REGISTRY_MODE}" != "internet" ]]; then
        echo "Registry host: ${REGISTRY_HOST}"
    fi
    if [[ "${REGISTRY_MODE}" == "zot" ]]; then
        if [[ -n "${ZOT_BUNDLE_PATH}" ]]; then
            echo "ZotBundle (pre-seeded images): ${ZOT_BUNDLE_PATH}"
        else
            echo "ZotBundle: none — images will be loaded and pushed with docker"
        fi
    fi
    echo "Install MetalLB: ${INSTALL_METALLB}"
    echo "Install Gateway-Fabric: ${INSTALL_GATEWAY}"
    echo "Install Keycloak (SSO): ${INSTALL_KEYCLOAK}"
    if [[ "${INSTALL_KEYCLOAK}" == "true" ]]; then
        echo "Keycloak hostname: ${KEYCLOAK_HOSTNAME}"
    fi
    echo "Storage backend: ${STORAGE_BACKEND}"
    if [[ "${INSTALL_GATEWAY}" == "true" ]]; then
        echo "Gateway hostname: ${GATEWAY_HOSTNAME}"
        echo "Gateway TLS enabled: ${ENABLE_GATEWAY_TLS}"
        echo "Gateway scheme: ${GATEWAY_SCHEME}"
        if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
            echo "Gateway TLS secret: ${GATEWAY_TLS_SECRET_NAME}"
            echo "Gateway TLS cert file: ${GATEWAY_TLS_CERT_FILE}"
            echo "Gateway TLS key file: ${GATEWAY_TLS_KEY_FILE}"
            if [[ -n "${GATEWAY_TLS_CA_BUNDLE_FILE}" ]]; then
                echo "Gateway TLS CA bundle file: ${GATEWAY_TLS_CA_BUNDLE_FILE}"
            fi
        fi
    fi
    if [[ "${INSTALL_METALLB}" == "true" ]]; then
        if [[ "${METALLB_IP_MODE}" == "set" ]]; then
            echo "MetalLB addresses: ${METALLB_IP_LIST}"
        else
            echo "MetalLB range: ${METALLB_IP_RANGE}"
        fi
        echo "MetalLB interface: ${METALLB_INTERFACE}"
    fi
    echo "Install WeaverAI: true"
    echo "Platform hostname: ${PLATFORM_HOSTNAME}"
    echo "API hostname: ${API_HOSTNAME}"
    echo "Cluster display name: ${CLUSTER_NAME}"
    echo "Core bundle path: ${_CORE_BUNDLE_PATH_INPUT:-${CORE_BUNDLE_PATH}}"
    if [[ -n "${APPS_CONFIGS_PATH}" ]]; then
        echo "App configs (after health check): ${APPS_CONFIGS_PATH}"
    elif [[ -n "${APPS_BUNDLE_PATH}" ]]; then
        echo "Apps bundle (after health check): ${APPS_BUNDLE_PATH}"
    fi
    echo "Namespace: ${PLATFORM_NAMESPACE}"
    if [[ "${INSTALL_MAYASTOR}" == "true" ]]; then
        echo "Mayastor node: ${MAYASTOR_NODE}"
        echo "Mayastor host auto-config: ${MAYASTOR_ALLOW_HOST_TUNING}"
        echo "Mayastor hugepages target: ${MAYASTOR_HUGEPAGES_MIB}Mi (${MAYASTOR_HUGEPAGES_2MI} x 2Mi pages)"
        if [[ -n "${MAYASTOR_DISK_URI}" ]]; then
            echo "Mayastor disk override: ${MAYASTOR_DISK_URI}"
        else
            echo "Mayastor disk selection: auto-discover"
        fi
    fi
    if [[ "${INSTALL_LVMLOCALPV}" == "true" ]]; then
        echo "LVM-LocalPV volume group: ${LVM_VG_NAME}"
    fi
    if [[ -n "${BACKEND_PVC_SIZE}" ]]; then
        echo "Backend PVC size: ${BACKEND_PVC_SIZE}"
    fi
    echo "Install log: ${TRANSCRIPT}"
    return 0
}

run_component_install() {
    local component="$1"
    local dir="${WORK_DIR}/${component}"
    local install_script="${dir}/install.sh"
    require_file "${install_script}"

    local extra_env=()
    extra_env[${#extra_env[@]}]="PLATFORM_NAMESPACE=${PLATFORM_NAMESPACE}"
    extra_env[${#extra_env[@]}]="REGISTRY_MODE=${REGISTRY_MODE}"
    extra_env[${#extra_env[@]}]="REGISTRY_HOST=${REGISTRY_HOST}"
    extra_env[${#extra_env[@]}]="VALIDATE_ONLY=${VALIDATE_ONLY}"

    if [[ "${component}" == "metalb" ]]; then
        extra_env[${#extra_env[@]}]="METALLB_IP_RANGE=${METALLB_IP_RANGE}"
        extra_env[${#extra_env[@]}]="METALLB_IP_MODE=${METALLB_IP_MODE}"
        extra_env[${#extra_env[@]}]="METALLB_IP_LIST=${METALLB_IP_LIST}"
        extra_env[${#extra_env[@]}]="METALLB_INTERFACE=${METALLB_INTERFACE}"
    fi
    if [[ "${component}" == "gateway" ]]; then
        extra_env[${#extra_env[@]}]="GATEWAY_HOSTNAME=${GATEWAY_HOSTNAME}"
        extra_env[${#extra_env[@]}]="ENABLE_GATEWAY_TLS=${ENABLE_GATEWAY_TLS}"
        extra_env[${#extra_env[@]}]="GATEWAY_TLS_SECRET_NAME=${GATEWAY_TLS_SECRET_NAME}"
        extra_env[${#extra_env[@]}]="GATEWAY_TLS_CERT_FILE=${GATEWAY_TLS_CERT_FILE}"
        extra_env[${#extra_env[@]}]="GATEWAY_TLS_KEY_FILE=${GATEWAY_TLS_KEY_FILE}"
        extra_env[${#extra_env[@]}]="GATEWAY_TLS_CA_BUNDLE_FILE=${GATEWAY_TLS_CA_BUNDLE_FILE}"
    fi
    if [[ "${component}" == "mayastore" ]]; then
        extra_env[${#extra_env[@]}]="MAYASTOR_TARGET_NODE=${MAYASTOR_NODE}"
        extra_env[${#extra_env[@]}]="MAYASTOR_DISK_URI=${MAYASTOR_DISK_URI}"
        extra_env[${#extra_env[@]}]="MAYASTOR_ALLOW_HOST_TUNING=${MAYASTOR_ALLOW_HOST_TUNING}"
        extra_env[${#extra_env[@]}]="MAYASTOR_HUGEPAGES_2MI=${MAYASTOR_HUGEPAGES_2MI}"
    fi
    if [[ "${component}" == "lvmlocalpv" ]]; then
        extra_env[${#extra_env[@]}]="LVM_VG_NAME=${LVM_VG_NAME}"
    fi
    if [[ "${component}" == "keycloak" ]]; then
        extra_env[${#extra_env[@]}]="INSTALL_GATEWAY=${INSTALL_GATEWAY}"
        extra_env[${#extra_env[@]}]="KEYCLOAK_HOSTNAME=${KEYCLOAK_HOSTNAME}"
        extra_env[${#extra_env[@]}]="API_HOSTNAME=${API_HOSTNAME}"
        extra_env[${#extra_env[@]}]="PLATFORM_HOSTNAME=${PLATFORM_HOSTNAME}"
        extra_env[${#extra_env[@]}]="GATEWAY_SCHEME=${GATEWAY_SCHEME}"
        # Empty means "generate one"; core/keycloak/install.sh reuses an existing secret
        # when the release is already installed.
        extra_env[${#extra_env[@]}]="KEYCLOAK_ADMIN_PASSWORD=${KEYCLOAK_ADMIN_PASSWORD}"
    fi
    if [[ "${component}" == "weaverai" ]]; then
        extra_env[${#extra_env[@]}]="INSTALL_GATEWAY=${INSTALL_GATEWAY}"
        extra_env[${#extra_env[@]}]="INSTALL_KEYCLOAK=${INSTALL_KEYCLOAK}"
        extra_env[${#extra_env[@]}]="ENABLE_GATEWAY_TLS=${ENABLE_GATEWAY_TLS}"
        extra_env[${#extra_env[@]}]="PLATFORM_HOSTNAME=${PLATFORM_HOSTNAME}"
        extra_env[${#extra_env[@]}]="API_HOSTNAME=${API_HOSTNAME}"
        extra_env[${#extra_env[@]}]="GATEWAY_SCHEME=${GATEWAY_SCHEME}"
        extra_env[${#extra_env[@]}]="KEYCLOAK_HOSTNAME=${KEYCLOAK_HOSTNAME}"
        extra_env[${#extra_env[@]}]="CLUSTER_NAME=${CLUSTER_NAME}"
        extra_env[${#extra_env[@]}]="WEAVERAI_AUTO_REGISTER_CLUSTER=true"
        # dev-mcp auto-bootstrap from the bundled registry image (airgap only — see
        # an unattended answers file). Empty ENABLE_DEV_MCP_AUTO_INSTALL/DEV_MCP_IMAGE
        # leave non-airgap installs untouched.
        extra_env[${#extra_env[@]}]="ENABLE_DEV_MCP_AUTO_INSTALL=${ENABLE_DEV_MCP_AUTO_INSTALL:-false}"
        extra_env[${#extra_env[@]}]="DEV_MCP_IMAGE=${DEV_MCP_IMAGE:-}"
        extra_env[${#extra_env[@]}]="DEV_MCP_GITEA_ADMIN_USER=${DEV_MCP_GITEA_ADMIN_USER:-}"
        extra_env[${#extra_env[@]}]="DEV_MCP_GITEA_ADMIN_PASSWORD=${DEV_MCP_GITEA_ADMIN_PASSWORD:-}"
        if [[ "${INSTALL_KEYCLOAK}" == "true" ]]; then
            local kc_env="${WORK_DIR}/keycloak/keycloak-oidc.env"
            [[ -f "${kc_env}" ]] && extra_env[${#extra_env[@]}]="KEYCLOAK_OIDC_ENV_FILE=${kc_env}"
        fi
    fi

    log_info "Running ${component} installer..."
    (
        cd "${dir}"
        env "${extra_env[@]}" bash "./install.sh"
    )
    return 0
}

wait_for_pvc_bound() {
    local namespace="$1"
    local pvc="$2"
    local timeout_s="${3:-300}"
    local waited=0
    local phase=""

    while (( waited < timeout_s )); do
        phase="$(kubectl get pvc -n "${namespace}" "${pvc}" -o jsonpath='{.status.phase}' 2>/dev/null || true)"
        if [[ "${phase}" == "Bound" ]]; then
            return 0
        fi
        sleep 5
        waited=$(( waited + 5 ))
    done

    kubectl describe pvc -n "${namespace}" "${pvc}" || true
    die "PVC ${namespace}/${pvc} did not bind within ${timeout_s}s"
}

validate_platform_health() {
    if [[ "${INSTALL_MAYASTOR}" == "true" ]]; then
        local waited=0
        local desired ready
        while (( waited < 300 )); do
            desired="$(kubectl get daemonset mayastor-io-engine -n "${PLATFORM_NAMESPACE}" -o jsonpath='{.status.desiredNumberScheduled}' 2>/dev/null || echo 0)"
            ready="$(kubectl get daemonset mayastor-io-engine -n "${PLATFORM_NAMESPACE}" -o jsonpath='{.status.numberReady}' 2>/dev/null || echo 0)"
            if [[ "${desired}" =~ ^[0-9]+$ && "${ready}" =~ ^[0-9]+$ ]] && (( desired > 0 )) && (( ready >= desired )); then
                break
            fi
            sleep 5
            waited=$(( waited + 5 ))
        done
        (( waited < 300 )) || die "Mayastor io-engine is not ready"

        local online_pool_count
        online_pool_count="$(kubectl get diskpool -n "${PLATFORM_NAMESPACE}" -o jsonpath='{range .items[*]}{.status.pool_status}{"\n"}{end}' | awk '$1=="Online"{count++} END{print count+0}')"
        [[ "${online_pool_count}" -gt 0 ]] || die "No online Mayastor DiskPool detected in namespace ${PLATFORM_NAMESPACE}"
    fi

    wait_for_pvc_bound "${PLATFORM_NAMESPACE}" "weaverai-platform-backend-data" 300
    kubectl rollout status deployment/weaverai-platform-backend -n "${PLATFORM_NAMESPACE}" --timeout=300s || die "Backend deployment not ready"
    kubectl rollout status deployment/weaverai-platform-frontend -n "${PLATFORM_NAMESPACE}" --timeout=300s || die "Frontend deployment not ready"
    return 0
}

run_apps_bundle_installer_if_configured() {
    local apps_target=""
    if [[ -n "${APPS_CONFIGS_PATH}" ]]; then
        apps_target="${APPS_CONFIGS_PATH}"
    elif [[ -n "${APPS_BUNDLE_PATH}" ]]; then
        apps_target="${APPS_BUNDLE_PATH}"
    else
        return 0
    fi

    local apps_installer="${SCRIPT_DIR}/AppsBundle_installer.sh"
    if [[ ! -f "${apps_installer}" ]]; then
        apps_installer="${SCRIPT_DIR}/../dist/AppsBundle_installer.sh"
    fi
    [[ -f "${apps_installer}" ]] || die "AppsBundle_installer.sh not found next to install.sh or under Installation/dist. Run Installation/create-installation.sh to build a payload, or copy AppsBundle_installer.sh into Installation/core/."

    log_info "Deploying Apps Bundle (backend is ready)..."
    NAMESPACE="${PLATFORM_NAMESPACE}" \
    REGISTRY_HOST="${REGISTRY_HOST}" \
    REGISTRY_MODE="${REGISTRY_MODE}" \
    REGISTRY_INSECURE="${REGISTRY_INSECURE}" \
    bash "${apps_installer}" "${apps_target}"
    return 0
}

# ---------------------------------------------------------------------------
# Wizard
# ---------------------------------------------------------------------------

# Order matters:
#   - hostnames come before w_cluster_name and w_keycloak_hostname, which default from them;
#   - w_keycloak comes before the gateway questions, because answering yes forces
#     INSTALL_GATEWAY=true and must not skip past the gateway hostname/TLS prompts.
WIZARD_STEPS=(
    w_cluster_probe
    w_registry_mode
    w_registry_host
    w_registry_insecure
    w_registry_ca
    w_registry_user
    w_registry_password
    w_zot_bundle
    w_platform_hostname
    w_api_hostname
    w_cluster_name
    w_metallb
    w_metallb_mode
    w_metallb_addresses
    w_metallb_iface
    w_keycloak
    w_keycloak_hostname
    w_gateway
    w_gateway_hostname
    w_gateway_tls
    w_tls_secret
    w_tls_cert
    w_tls_key
    w_tls_ca
    w_storage_backend
    w_lvm_vg
    w_mayastor_node
    w_mayastor_tuning
    w_mayastor_hugepages
    w_mayastor_disk
    w_core_bundle
    w_apps_bundle
    w_apps_configs
    w_validate
)

wizard_index() {
    local want="$1" k=0
    while (( k < ${#WIZARD_STEPS[@]} )); do
        if [[ "${WIZARD_STEPS[$k]}" == "${want}" ]]; then
            echo "${k}"
            return 0
        fi
        k=$(( k + 1 ))
    done
    echo ""
    return 0
}

# errexit stays armed for the whole wizard: every step returns 0 and signals via WIZ_SIGNAL.
run_wizard() {
    local n="${#WIZARD_STEPS[@]}" i=0 dir=1 name j
    log_banner "WeaverAI Installer — configuration"
    echo "Answer the questions below. Type \"b\" at any prompt to go back one question."
    echo
    while (( i < n )); do
        name="${WIZARD_STEPS[$i]}"
        WIZ_SIGNAL=""
        WIZ_JUMP=""
        "${name}"
        case "${WIZ_SIGNAL}" in
            back)
                dir=-1
                ;;
            skip)
                # Keep travelling the same way, otherwise an inapplicable question
                # ping-pongs forward and back forever.
                :
                ;;
            jump)
                j="$(wizard_index "${WIZ_JUMP}")"
                if [[ -n "${j}" ]]; then
                    i="${j}"
                    dir=1
                    continue
                fi
                dir=1
                ;;
            *)
                dir=1
                ;;
        esac
        i=$(( i + dir ))
        # Walked off the front. Leading steps that skip themselves (e.g. the cluster probe
        # under --validate-only) are what makes this, not index 0, the real boundary.
        if (( i < 0 )); then
            log_warn "Already at the first question."
            i=0
            dir=1
        fi
    done
    post_wizard_apply
    return 0
}

post_wizard_apply() {
    case "${STORAGE_BACKEND}" in
        none)       INSTALL_MAYASTOR=false; INSTALL_LVMLOCALPV=false ;;
        mayastor)   INSTALL_MAYASTOR=true;  INSTALL_LVMLOCALPV=false ;;
        lvmlocalpv) INSTALL_MAYASTOR=false; INSTALL_LVMLOCALPV=true  ;;
    esac
    if [[ "${INSTALL_KEYCLOAK}" == "true" ]]; then
        INSTALL_GATEWAY=true
    fi
    if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
        GATEWAY_SCHEME="https"
    else
        GATEWAY_SCHEME="http"
    fi
    if [[ "${REGISTRY_MODE}" == "zot" && -n "${ZOT_BUNDLE_PATH}" ]]; then
        USE_ZOT_BUNDLE=true
    else
        USE_ZOT_BUNDLE=false
    fi
    if [[ "${MAYASTOR_HUGEPAGES_MIB}" =~ ^[0-9]+$ ]]; then
        MAYASTOR_HUGEPAGES_2MI=$(( MAYASTOR_HUGEPAGES_MIB / 2 ))
    fi
    return 0
}

w_cluster_probe() {
    if [[ "${VALIDATE_ONLY}" == "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if kubectl cluster-info >/dev/null 2>&1; then
        return 0
    fi
    log_error "kubectl cannot reach a cluster. Bring the cluster up (or fix KUBECONFIG) before installing."
    local answer=""
    while : ; do
        ask "Retry the cluster check? [Y/n] (n aborts): "
        answer="$(printf '%s' "${REPLY_VALUE}" | tr '[:upper:]' '[:lower:]')"
        case "${answer}" in
            ""|y|yes)
                if kubectl cluster-info >/dev/null 2>&1; then
                    log_success "Cluster reachable."
                    return 0
                fi
                log_error "Still cannot reach a cluster."
                ;;
            n|no) die "Aborted: no reachable Kubernetes cluster." ;;
            *) log_error "Please answer y or n." ;;
        esac
    done
}

w_registry_mode() {
    prompt_select_labeled "Where do container images come from?" REGISTRY_MODE \
        zot      "ZotRegistry     (installed here; images shipped in the bundle)" \
        your     "YourRegistry    (push into a registry you already run)" \
        internet "InternetAccess  (pull directly from the internet)"
    return 0
}

w_registry_host() {
    if [[ "${REGISTRY_MODE}" == "internet" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ "${REGISTRY_MODE}" == "zot" ]]; then
        prompt_default "Zot registry host/domain" "${DEFAULT_REGISTRY_HOST}" REGISTRY_HOST
        return 0
    fi
    prompt_required "Your registry host (example registry.example.com:5000)" REGISTRY_HOST
    return 0
}

w_registry_insecure() {
    if [[ "${REGISTRY_MODE}" != "your" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_yes_no "Does that registry use a self-signed or private CA (docker --tls-verify=false for login/push)?" "n" REGISTRY_INSECURE
    return 0
}

w_registry_ca() {
    if [[ "${REGISTRY_MODE}" != "your" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    while : ; do
        prompt_optional "Path to the registry CA certificate PEM (installs under /etc/docker/certs.d; needs root)" REGISTRY_CA_FILE
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${REGISTRY_CA_FILE}" || -f "${REGISTRY_CA_FILE}" ]]; then
            return 0
        fi
        log_error "File not found: ${REGISTRY_CA_FILE}"
        REGISTRY_CA_FILE=""
    done
}

w_registry_user() {
    if [[ "${REGISTRY_MODE}" == "internet" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ "${REGISTRY_MODE}" == "zot" ]]; then
        # Zot has no anonymous mode — always require a username, unlike "your" registry
        # below where auth is optional.
        prompt_default "Zot registry admin username" "admin" REGISTRY_USER
        return 0
    fi
    prompt_optional "Registry username (blank to skip docker login)" REGISTRY_USER
    return 0
}

w_registry_password() {
    if [[ "${REGISTRY_MODE}" == "internet" || -z "${REGISTRY_USER}" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ "${VALIDATE_ONLY}" == "true" ]]; then
        log_info "Validate-only: skipping the registry password prompt."
        WIZ_SIGNAL="skip"
        return 0
    fi
    # Never saved to the answer file and never echoed.
    if [[ "${REGISTRY_MODE}" == "zot" ]]; then
        prompt_secret "Zot registry admin password for ${REGISTRY_USER} (blank = auto-generate): " REGISTRY_PASSWORD
    else
        prompt_secret "Registry password for ${REGISTRY_USER}: " REGISTRY_PASSWORD
    fi
    return 0
}

# Look for a ZotBundle next to the installer or the core bundle so the default is useful.
_guess_zot_bundle() {
    local candidates=() dir hit
    for dir in "${SCRIPT_DIR}" "${SCRIPT_DIR}/.." "${PWD}" "$(dirname "${_CORE_BUNDLE_PATH_INPUT:-.}")"; do
        [[ -d "${dir}" ]] || continue
        shopt -s nullglob
        candidates=("${dir}"/ZotBundle*.tar.gz "${dir}"/ZotBundle*.tgz "${dir}"/zot)
        shopt -u nullglob
        for hit in "${candidates[@]:-}"; do
            if [[ -f "${hit}" || -d "${hit}" ]]; then
                echo "${hit}"
                return 0
            fi
        done
    done
    echo ""
    return 0
}

w_zot_bundle() {
    if [[ "${REGISTRY_MODE}" != "zot" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ "${ZOT_BUNDLE_FROM_CLI}" == "true" ]]; then
        log_info "ZOT_BUNDLE_PATH=${ZOT_BUNDLE_PATH} (from --zot-bundle)"
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ -z "${ZOT_BUNDLE_PATH}" ]]; then
        ZOT_BUNDLE_PATH="$(_guess_zot_bundle)"
        [[ -n "${ZOT_BUNDLE_PATH}" ]] && log_info "Found a ZotBundle: ${ZOT_BUNDLE_PATH}"
    fi
    while : ; do
        prompt_optional "ZotBundle .tar.gz or directory with pre-seeded images (blank = load and push with docker instead)" ZOT_BUNDLE_PATH
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${ZOT_BUNDLE_PATH}" ]]; then
            log_warn "No ZotBundle: images will be loaded and pushed with docker (docker required on this host)."
            return 0
        fi
        if [[ -f "${ZOT_BUNDLE_PATH}" || -d "${ZOT_BUNDLE_PATH}" ]]; then
            return 0
        fi
        log_error "Not found: ${ZOT_BUNDLE_PATH}"
        ZOT_BUNDLE_PATH=""
    done
}

w_metallb() {
    prompt_yes_no "Install MetalLB? (No if a LoadBalancer already exists)" "n" INSTALL_METALLB
    return 0
}

w_metallb_mode() {
    if [[ "${INSTALL_METALLB}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_select_labeled "How should MetalLB get its addresses?" METALLB_IP_MODE \
        range "IP range   (e.g. 192.0.2.50-192.0.2.80)" \
        set   "Set of IPs (e.g. 192.0.2.50,192.0.2.51)"
    return 0
}

w_metallb_addresses() {
    if [[ "${INSTALL_METALLB}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ "${METALLB_IP_MODE}" == "set" ]]; then
        prompt_required "MetalLB IP addresses (comma-separated)" METALLB_IP_LIST
    else
        prompt_required "MetalLB IP range (e.g. 192.0.2.50-192.0.2.80)" METALLB_IP_RANGE
    fi
    return 0
}

w_metallb_iface() {
    if [[ "${INSTALL_METALLB}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    local guess=""
    guess="$(ip route show default 2>/dev/null | awk '/^default/{print $5; exit}')"
    prompt_default "Network interface for MetalLB L2 announcements (run 'ip route' to check)" "${guess}" METALLB_INTERFACE
    return 0
}

w_gateway() {
    prompt_yes_no "Install Gateway-Fabric? (No if HTTPRoute/Gateway already exists)" "n" INSTALL_GATEWAY
    return 0
}

w_gateway_hostname() {
    if [[ "${INSTALL_GATEWAY}" != "true" && "${INSTALL_KEYCLOAK}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_default "Gateway wildcard hostname" "*.example.com" GATEWAY_HOSTNAME
    return 0
}

w_gateway_tls() {
    if [[ "${INSTALL_GATEWAY}" != "true" && "${INSTALL_KEYCLOAK}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_yes_no "Configure an HTTPS certificate for the Gateway now?" "y" ENABLE_GATEWAY_TLS
    return 0
}

w_tls_secret() {
    if [[ "${ENABLE_GATEWAY_TLS}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_default "Gateway TLS secret name" "tls-certificate" GATEWAY_TLS_SECRET_NAME
    return 0
}

# Validate the PEM at the prompt, so a wrong path is caught here instead of aborting
# the installer several questions later.
_check_pem() {
    local path="$1" needle="$2" label="$3" content
    if [[ ! -f "${path}" ]]; then
        log_error "${label} not found: ${path}"
        return 1
    fi
    content="$(<"${path}")"
    case "${needle}" in
        cert)
            if [[ "${content}" != *"BEGIN CERTIFICATE"* ]]; then
                log_error "${label} does not look like PEM (no BEGIN CERTIFICATE): ${path}"
                return 1
            fi
            ;;
        key)
            if [[ "${content}" != *"BEGIN PRIVATE KEY"* && "${content}" != *"BEGIN RSA PRIVATE KEY"* && "${content}" != *"BEGIN EC PRIVATE KEY"* ]]; then
                log_error "${label} does not look like a PEM private key: ${path}"
                return 1
            fi
            ;;
    esac
    return 0
}

w_tls_cert() {
    if [[ "${ENABLE_GATEWAY_TLS}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    while : ; do
        prompt_required "Full path to the TLS certificate file (.crt/.pem)" GATEWAY_TLS_CERT_FILE
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if _check_pem "${GATEWAY_TLS_CERT_FILE}" cert "TLS certificate"; then
            return 0
        fi
        GATEWAY_TLS_CERT_FILE=""
    done
}

w_tls_key() {
    if [[ "${ENABLE_GATEWAY_TLS}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    while : ; do
        prompt_required "Full path to the TLS private key file (.key)" GATEWAY_TLS_KEY_FILE
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if _check_pem "${GATEWAY_TLS_KEY_FILE}" key "TLS private key"; then
            return 0
        fi
        GATEWAY_TLS_KEY_FILE=""
    done
}

w_tls_ca() {
    if [[ "${ENABLE_GATEWAY_TLS}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    while : ; do
        prompt_optional "Full path to the TLS CA bundle / intermediate file" GATEWAY_TLS_CA_BUNDLE_FILE
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${GATEWAY_TLS_CA_BUNDLE_FILE}" ]]; then
            return 0
        fi
        if _check_pem "${GATEWAY_TLS_CA_BUNDLE_FILE}" cert "TLS CA bundle"; then
            return 0
        fi
        GATEWAY_TLS_CA_BUNDLE_FILE=""
    done
}

w_platform_hostname() {
    prompt_default "Platform hostname (the UI)" "platform.example.com" PLATFORM_HOSTNAME
    return 0
}

w_api_hostname() {
    prompt_default "API hostname" "api.platform.example.com" API_HOSTNAME
    return 0
}

w_cluster_name() {
    prompt_default "Cluster display name (shown in the UI; auto-registered)" "${PLATFORM_HOSTNAME%%.*}" CLUSTER_NAME
    return 0
}

w_keycloak() {
    prompt_yes_no "Install Keycloak for SSO? (implies Gateway)" "n" INSTALL_KEYCLOAK
    if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
    if [[ "${INSTALL_KEYCLOAK}" == "true" && "${INSTALL_GATEWAY}" != "true" ]]; then
        log_info "Keycloak requires the Gateway — enabling Gateway-Fabric."
        INSTALL_GATEWAY=true
    fi
    return 0
}

w_keycloak_hostname() {
    if [[ "${INSTALL_KEYCLOAK}" != "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    local guess
    guess="$(default_keycloak_hostname "${PLATFORM_HOSTNAME}")"
    prompt_default "Keycloak hostname (SSO / admin console)" "${guess}" KEYCLOAK_HOSTNAME
    return 0
}

w_storage_backend() {
    prompt_select_labeled "Which storage backend?" STORAGE_BACKEND \
        none       "None          (use an existing storage class)" \
        mayastor   "Mayastor      (NVMe; needs a dedicated raw disk)" \
        lvmlocalpv "LVM-LocalPV   (LVM volume group; good for RAID / existing disks)"
    if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
    post_wizard_apply
    return 0
}

w_lvm_vg() {
    if [[ "${STORAGE_BACKEND}" != "lvmlocalpv" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_required "LVM volume group name (run 'vgs' on the node to list groups)" LVM_VG_NAME
    return 0
}

w_mayastor_node() {
    if [[ "${STORAGE_BACKEND}" != "mayastor" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    local nodes=() node
    while IFS= read -r node; do
        [[ -n "${node}" ]] || continue
        nodes[${#nodes[@]}]="${node}"
    done < <(kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' 2>/dev/null || true)

    if [[ "${#nodes[@]}" -eq 0 ]]; then
        log_warn "Could not list cluster nodes; enter the Mayastor target node name manually."
        prompt_required "Mayastor target node name" MAYASTOR_NODE
        return 0
    fi
    if [[ "${#nodes[@]}" -eq 1 ]]; then
        MAYASTOR_NODE="${nodes[0]}"
        log_info "Mayastor target node auto-detected: ${MAYASTOR_NODE}"
        return 0
    fi
    prompt_select_option "Choose the node that will run the Mayastor io-engine:" MAYASTOR_NODE "${nodes[@]}"
    return 0
}

w_mayastor_tuning() {
    if [[ "${STORAGE_BACKEND}" != "mayastor" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_yes_no "Let the installer configure Mayastor host prerequisites on ${MAYASTOR_NODE} (node label, hugepages, kubelet restart)?" "y" MAYASTOR_ALLOW_HOST_TUNING
    return 0
}

w_mayastor_hugepages() {
    if [[ "${STORAGE_BACKEND}" != "mayastor" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    while : ; do
        prompt_default "Mayastor hugepages total (MiB)" "2048" MAYASTOR_HUGEPAGES_MIB
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        MAYASTOR_HUGEPAGES_MIB="$(printf '%s' "${MAYASTOR_HUGEPAGES_MIB}" | tr -d '[:space:]')"
        if [[ ! "${MAYASTOR_HUGEPAGES_MIB}" =~ ^[0-9]+$ ]]; then
            log_error "Enter a positive integer."
        elif (( MAYASTOR_HUGEPAGES_MIB < 2 )); then
            log_error "Must be at least 2 MiB."
        elif (( MAYASTOR_HUGEPAGES_MIB % 2 != 0 )); then
            log_error "Must be even — the kernel allocates 2Mi huge pages."
        else
            MAYASTOR_HUGEPAGES_2MI=$(( MAYASTOR_HUGEPAGES_MIB / 2 ))
            return 0
        fi
        # Clear so the rejected value is not offered back as the default.
        MAYASTOR_HUGEPAGES_MIB=""
    done
}

w_mayastor_disk() {
    if [[ "${STORAGE_BACKEND}" != "mayastor" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    prompt_optional "Mayastor disk aio URI (aio:///dev/disk/by-id/..., aio:///dev/sdb) — blank for guided discovery" MAYASTOR_DISK_URI
    return 0
}

w_core_bundle() {
    while : ; do
        prompt_required "Core Apps Bundle path (folder or .tar.gz/.tgz archive)" CORE_BUNDLE_PATH
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -d "${CORE_BUNDLE_PATH}" || -f "${CORE_BUNDLE_PATH}" ]]; then
            _CORE_BUNDLE_PATH_INPUT="${CORE_BUNDLE_PATH}"
            return 0
        fi
        log_error "Not found: ${CORE_BUNDLE_PATH}"
        CORE_BUNDLE_PATH=""
    done
}

w_apps_bundle() {
    if [[ "${APPS_BUNDLE_FROM_CLI}" == "true" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    # App configs ship in a dist/apps/ tree next to the ZotBundle. Detect it before asking
    # about a legacy AppsBundle archive, so the zot+apps flow needs no extra question.
    if [[ -z "${APPS_CONFIGS_PATH}" ]]; then
        local guess=""
        guess="$(_guess_apps_configs)"
        if [[ -n "${guess}" ]]; then
            APPS_CONFIGS_PATH="${guess}"
            log_info "Found app configs alongside the ZotBundle: ${APPS_CONFIGS_PATH}"
            WIZ_SIGNAL="skip"
            return 0
        fi
    fi
    if [[ -n "${APPS_CONFIGS_PATH}" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    while : ; do
        prompt_optional "Apps Bundle .tar.gz to install after the platform (blank to skip)" APPS_BUNDLE_PATH
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${APPS_BUNDLE_PATH}" || -f "${APPS_BUNDLE_PATH}" ]]; then
            return 0
        fi
        log_error "Not found: ${APPS_BUNDLE_PATH}"
        APPS_BUNDLE_PATH=""
    done
}

# App configs ship in a dist/apps/ tree next to the ZotBundle (zot carries all images,
# apps/ carries pipeline.yaml + charts). Auto-detect that folder when present.
_guess_apps_configs() {
    local candidates=() dir zot_dir hit
    if [[ -n "${ZOT_BUNDLE_PATH}" ]]; then
        if [[ -d "${ZOT_BUNDLE_PATH}" ]]; then
            # apps/ may live inside the zot dir OR beside it (10-platform/zot + 10-platform/apps).
            candidates+=("${ZOT_BUNDLE_PATH}/apps" "$(dirname "${ZOT_BUNDLE_PATH}")/apps")
        else
            zot_dir="$(dirname "${ZOT_BUNDLE_PATH}")"
            candidates+=("${zot_dir}/apps")
        fi
    fi
    for dir in "${SCRIPT_DIR}" "${SCRIPT_DIR}/.." "${PWD}"; do
        candidates+=("${dir}/apps")
    done
    for hit in "${candidates[@]:-}"; do
        if [[ -d "${hit}" ]] && [[ -n "$(find "${hit}" -name pipeline.yaml 2>/dev/null | head -1)" ]]; then
            echo "${hit}"
            return 0
        fi
    done
    echo ""
    return 0
}

w_apps_configs() {
    if [[ "${REGISTRY_MODE}" != "zot" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ "${APPS_CONFIGS_FROM_CLI}" == "true" ]]; then
        log_info "APPS_CONFIGS_PATH=${APPS_CONFIGS_PATH} (from --apps-configs)"
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ -n "${APPS_BUNDLE_PATH}" || -n "${APPS_CONFIGS_PATH}" ]]; then
        WIZ_SIGNAL="skip"
        return 0
    fi
    if [[ -z "${APPS_CONFIGS_PATH}" ]]; then
        APPS_CONFIGS_PATH="$(_guess_apps_configs)"
        if [[ -n "${APPS_CONFIGS_PATH}" ]]; then
            log_info "Found app configs alongside the ZotBundle: ${APPS_CONFIGS_PATH}"
            return 0
        fi
    fi
    while : ; do
        prompt_optional "Directory of app configs (pipeline.yaml/charts) to sync to the catalog (blank to skip)" APPS_CONFIGS_PATH
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then return 0; fi
        if [[ -z "${APPS_CONFIGS_PATH}" ]]; then
            return 0
        fi
        if [[ -d "${APPS_CONFIGS_PATH}" ]]; then
            return 0
        fi
        log_error "Not found: ${APPS_CONFIGS_PATH}"
        APPS_CONFIGS_PATH=""
    done
}

# Cross-field checks. On failure, jump straight back to the question at fault instead of
# aborting the run (which is what the old validate_* functions did).
w_validate() {
    post_wizard_apply
    local platform_host api_host kc_host
    platform_host="$(normalize_hostname "${PLATFORM_HOSTNAME}")"
    api_host="$(normalize_hostname "${API_HOSTNAME}")"

    if [[ -z "${platform_host}" ]]; then
        log_error "Platform hostname is empty."
        WIZ_SIGNAL="jump"; WIZ_JUMP="w_platform_hostname"
        return 0
    fi
    if [[ -z "${api_host}" ]]; then
        log_error "API hostname is empty."
        WIZ_SIGNAL="jump"; WIZ_JUMP="w_api_hostname"
        return 0
    fi

    if [[ "${INSTALL_GATEWAY}" == "true" ]]; then
        if ! hostname_matches_pattern "${platform_host}" "${GATEWAY_HOSTNAME}"; then
            log_error "Platform hostname '${platform_host}' is not covered by the Gateway pattern '${GATEWAY_HOSTNAME}'."
            WIZ_SIGNAL="jump"; WIZ_JUMP="w_gateway_hostname"
            return 0
        fi
        if ! hostname_matches_pattern "${api_host}" "${GATEWAY_HOSTNAME}"; then
            log_error "API hostname '${api_host}' is not covered by the Gateway pattern '${GATEWAY_HOSTNAME}'."
            WIZ_SIGNAL="jump"; WIZ_JUMP="w_api_hostname"
            return 0
        fi
    fi
    if [[ "${INSTALL_KEYCLOAK}" == "true" ]]; then
        kc_host="$(normalize_hostname "${KEYCLOAK_HOSTNAME}")"
        if ! hostname_matches_pattern "${kc_host}" "${GATEWAY_HOSTNAME}"; then
            log_error "Keycloak hostname '${kc_host}' is not covered by the Gateway pattern '${GATEWAY_HOSTNAME}'."
            WIZ_SIGNAL="jump"; WIZ_JUMP="w_keycloak_hostname"
            return 0
        fi
    fi
    if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
        if ! _check_pem "${GATEWAY_TLS_CERT_FILE}" cert "TLS certificate"; then
            WIZ_SIGNAL="jump"; WIZ_JUMP="w_tls_cert"
            return 0
        fi
        if ! _check_pem "${GATEWAY_TLS_KEY_FILE}" key "TLS private key"; then
            WIZ_SIGNAL="jump"; WIZ_JUMP="w_tls_key"
            return 0
        fi
    fi
    if [[ -n "${APPS_CONFIGS_PATH}" && ! -d "${APPS_CONFIGS_PATH}" ]]; then
        log_error "App configs directory not found: ${APPS_CONFIGS_PATH}"
        WIZ_SIGNAL="jump"; WIZ_JUMP="w_apps_configs"
        return 0
    fi
    if [[ -n "${APPS_BUNDLE_PATH}" && ! -f "${APPS_BUNDLE_PATH}" ]]; then
        log_error "Apps Bundle archive not found: ${APPS_BUNDLE_PATH}"
        WIZ_SIGNAL="jump"; WIZ_JUMP="w_apps_bundle"
        return 0
    fi
    log_success "Answers are internally consistent."
    return 0
}

confirm_start() {
    local answer
    while : ; do
        {
            echo
            echo "  [y] start the installation"
            echo "  [w] go back to the questions"
            echo "  [a] abort"
        } >&2
        ask "Choice [y/w/a]: "
        answer="$(printf '%s' "${REPLY_VALUE}" | tr '[:upper:]' '[:lower:]')"
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then
            echo "wizard"
            return 0
        fi
        case "${answer}" in
            y|yes) echo "start"; return 0 ;;
            w)     echo "wizard"; return 0 ;;
            a)     echo "abort"; return 0 ;;
            *)     log_error "Please answer y, w or a." ;;
        esac
    done
}

# ---------------------------------------------------------------------------
# Execution pipeline
# ---------------------------------------------------------------------------

exec_steps_init() {
    EXEC_STEPS=(
        resolve-bundle
        validate-bundle
        preflight
        init-workspace
        zot-seed
        registry-trust
        registry-login
        stage-components
        push-metalb
        push-gateway
        push-keycloak
        push-mayastore
        push-lvmlocalpv
        push-weaverai
        install-metalb
        install-gateway
        install-keycloak
        install-mayastore
        install-lvmlocalpv
        backend-pvc-size
        install-weaverai
        health-check
        apps-bundle
    )
    local k=0
    EXEC_STATUS=()
    EXEC_SIG=()
    while (( k < ${#EXEC_STEPS[@]} )); do
        EXEC_STATUS[${k}]="pending"
        EXEC_SIG[${k}]=""
        k=$(( k + 1 ))
    done
    return 0
}

# Steps that mutate globals cannot run in a subshell. They run inline instead, which means
# errexit is OFF inside them: they must never call `die` and must check every command.
step_kind() {
    case "$1" in
        resolve-bundle|init-workspace|backend-pvc-size) echo "inline" ;;
        *) echo "subshell" ;;
    esac
}

# With --validate-only we stop after the read-only checks.
VALIDATE_ONLY_STEPS="resolve-bundle validate-bundle preflight"

step_applies() {
    local name="$1"
    if [[ "${VALIDATE_ONLY}" == "true" ]]; then
        case " ${VALIDATE_ONLY_STEPS} " in
            *" ${name} "*) ;;
            *) return 1 ;;
        esac
    fi
    case "${name}" in
        zot-seed)
            [[ "${REGISTRY_MODE}" == "zot" ]]
            ;;
        registry-trust)
            [[ "${REGISTRY_MODE}" != "internet" ]]
            ;;
        registry-login)
            [[ "${REGISTRY_MODE}" != "internet" && -n "${REGISTRY_USER}" ]]
            ;;
        push-*)
            # Nothing to push in internet mode, and nothing to push when a prebuilt
            # ZotBundle already carries the images.
            if [[ "${REGISTRY_MODE}" == "internet" || "${USE_ZOT_BUNDLE}" == "true" ]]; then
                return 1
            fi
            component_selected "${name#push-}"
            ;;
        install-metalb)     [[ "${INSTALL_METALLB}" == "true" ]] ;;
        install-gateway)    [[ "${INSTALL_GATEWAY}" == "true" ]] ;;
        install-keycloak)   [[ "${INSTALL_KEYCLOAK}" == "true" ]] ;;
        install-mayastore)  [[ "${INSTALL_MAYASTOR}" == "true" ]] ;;
        install-lvmlocalpv) [[ "${INSTALL_LVMLOCALPV}" == "true" ]] ;;
        apps-bundle)
            if [[ -n "${APPS_CONFIGS_PATH}" ]]; then
                return 0
            fi
            [[ -n "${APPS_BUNDLE_PATH}" ]] ;;
        *) return 0 ;;
    esac
}

# The answers a step consumes. When any of them change, this step and everything after it
# is re-run. Uses _CORE_BUNDLE_PATH_INPUT, never the resolved CORE_BUNDLE_PATH, which is a
# fresh mktemp path on every extraction and would invalidate the whole pipeline each time.
step_sig() {
    case "$1" in
        resolve-bundle)
            printf '%s' "${_CORE_BUNDLE_PATH_INPUT}" ;;
        validate-bundle|preflight)
            printf '%s|%s|%s|%s|%s' "${_CORE_BUNDLE_PATH_INPUT}" "${REGISTRY_MODE}" \
                "${INSTALL_METALLB}${INSTALL_GATEWAY}${INSTALL_KEYCLOAK}" "${STORAGE_BACKEND}" \
                "${USE_ZOT_BUNDLE}" ;;
        init-workspace)
            printf 'const' ;;
        zot-seed)
            printf '%s|%s|%s' "${REGISTRY_HOST}" "${ZOT_BUNDLE_PATH}" "${INSTALL_ZOT}" ;;
        registry-trust)
            printf '%s|%s|%s|%s' "${REGISTRY_MODE}" "${REGISTRY_HOST}" \
                "${REGISTRY_CA_FILE}" "${REGISTRY_INSECURE}" ;;
        registry-login)
            printf '%s|%s|%s' "${REGISTRY_MODE}" "${REGISTRY_HOST}" "${REGISTRY_USER}" ;;
        stage-components)
            printf '%s|%s|%s|%s|%s|%s|%s|%s' "${REGISTRY_MODE}" "${REGISTRY_HOST}" \
                "${_CORE_BUNDLE_PATH_INPUT}" "${STORAGE_BACKEND}" "${PLATFORM_HOSTNAME}" \
                "${API_HOSTNAME}" "${GATEWAY_SCHEME}" "${INSTALL_KEYCLOAK}" ;;
        push-*)
            printf '%s|%s|%s' "${REGISTRY_MODE}" "${REGISTRY_HOST}" "${_CORE_BUNDLE_PATH_INPUT}" ;;
        install-metalb)
            printf '%s|%s|%s|%s|%s' "${REGISTRY_HOST}" "${METALLB_IP_MODE}" \
                "${METALLB_IP_RANGE}" "${METALLB_IP_LIST}" "${METALLB_INTERFACE}" ;;
        install-gateway)
            printf '%s|%s|%s|%s|%s|%s|%s' "${REGISTRY_HOST}" "${GATEWAY_HOSTNAME}" \
                "${ENABLE_GATEWAY_TLS}" "${GATEWAY_TLS_SECRET_NAME}" "${GATEWAY_TLS_CERT_FILE}" \
                "${GATEWAY_TLS_KEY_FILE}" "${GATEWAY_TLS_CA_BUNDLE_FILE}" ;;
        install-keycloak)
            printf '%s|%s|%s|%s' "${REGISTRY_HOST}" "${KEYCLOAK_HOSTNAME}" \
                "${GATEWAY_SCHEME}" "${PLATFORM_HOSTNAME}" ;;
        install-mayastore)
            printf '%s|%s|%s|%s|%s' "${REGISTRY_HOST}" "${MAYASTOR_NODE}" \
                "${MAYASTOR_DISK_URI}" "${MAYASTOR_ALLOW_HOST_TUNING}" "${MAYASTOR_HUGEPAGES_2MI}" ;;
        install-lvmlocalpv)
            printf '%s|%s' "${REGISTRY_HOST}" "${LVM_VG_NAME}" ;;
        backend-pvc-size)
            printf '%s|%s' "${STORAGE_BACKEND}" "${BACKEND_PVC_SIZE}" ;;
        install-weaverai)
            printf '%s|%s|%s|%s|%s|%s|%s' "${REGISTRY_HOST}" "${PLATFORM_HOSTNAME}" \
                "${API_HOSTNAME}" "${GATEWAY_SCHEME}" "${INSTALL_KEYCLOAK}" \
                "${KEYCLOAK_HOSTNAME}" "${CLUSTER_NAME}" ;;
        health-check)
            printf '%s|%s' "${STORAGE_BACKEND}" "${PLATFORM_NAMESPACE}" ;;
        apps-bundle)
            if [[ -n "${APPS_CONFIGS_PATH}" ]]; then
                printf '%s|%s|%s' "${APPS_CONFIGS_PATH}" "${APPS_BUNDLE_PATH}" "${REGISTRY_HOST}"
            else
                printf '%s|%s' "${APPS_BUNDLE_PATH}" "${REGISTRY_HOST}"
            fi ;;
        *)
            printf 'const' ;;
    esac
    return 0
}

step_label() {
    case "$1" in
        resolve-bundle)     echo "Resolve the CoreBundle" ;;
        validate-bundle)    echo "Validate bundle contents" ;;
        preflight)          echo "Preflight checks" ;;
        init-workspace)     echo "Create the staging workspace" ;;
        zot-seed)           echo "Install and seed the Zot registry" ;;
        registry-trust)     echo "Configure registry trust (docker/containerd/system CA)" ;;
        registry-login)     echo "Log in to the registry" ;;
        stage-components)   echo "Stage component manifests" ;;
        push-*)             echo "Push ${1#push-} images" ;;
        install-metalb)     echo "Install MetalLB" ;;
        install-gateway)    echo "Install Gateway-Fabric" ;;
        install-keycloak)   echo "Install Keycloak" ;;
        install-mayastore)  echo "Install Mayastor" ;;
        install-lvmlocalpv) echo "Install LVM-LocalPV" ;;
        backend-pvc-size)   echo "Choose the backend PVC size" ;;
        install-weaverai)   echo "Install the WeaverAI platform" ;;
        health-check)       echo "Wait for the platform to become healthy" ;;
        apps-bundle)        echo "Install the Apps Bundle" ;;
        *)                  echo "$1" ;;
    esac
}

step_call() {
    case "$1" in
        resolve-bundle)     do_resolve_bundle ;;
        validate-bundle)    validate_bundle_structure ;;
        preflight)          preflight_checks ;;
        init-workspace)     do_init_workspace ;;
        zot-seed)           do_zot_seed ;;
        registry-trust)     do_registry_trust ;;
        registry-login)     do_registry_login ;;
        stage-components)   do_stage_components ;;
        push-*)             push_images_for_component "${1#push-}" ;;
        install-metalb)     run_component_install "metalb" ;;
        install-gateway)    run_component_install "gateway" ;;
        install-keycloak)   run_component_install "keycloak" ;;
        install-mayastore)  run_component_install "mayastore" ;;
        install-lvmlocalpv) run_component_install "lvmlocalpv" ;;
        backend-pvc-size)   do_backend_pvc_size ;;
        install-weaverai)   run_component_install "weaverai" ;;
        health-check)       validate_platform_health ;;
        apps-bundle)        run_apps_bundle_installer_if_configured ;;
        *) log_error "Unknown step: $1"; return 1 ;;
    esac
}

exec_index() {
    local want="$1" k=0
    while (( k < ${#EXEC_STEPS[@]} )); do
        if [[ "${EXEC_STEPS[$k]}" == "${want}" ]]; then
            echo "${k}"
            return 0
        fi
        k=$(( k + 1 ))
    done
    echo ""
    return 0
}

next_pending_index() {
    local k=0
    while (( k < ${#EXEC_STEPS[@]} )); do
        if [[ "${EXEC_STATUS[$k]}" == "pending" ]]; then
            echo "${k}"
            return 0
        fi
        k=$(( k + 1 ))
    done
    echo ""
    return 0
}

note_installed() {
    local name="$1" component
    case "${name}" in
        install-*) component="${name#install-}" ;;
        *) return 0 ;;
    esac
    local c
    for c in "${INSTALLED_COMPONENTS[@]:-}"; do
        [[ "${c}" == "${component}" ]] && return 0
    done
    INSTALLED_COMPONENTS[${#INSTALLED_COMPONENTS[@]}]="${component}"
    return 0
}

warn_downstream_of() {
    case "$1" in
        push-*|stage-components|registry-trust|registry-login|zot-seed)
            log_warn "Images or registry setup were skipped — later installs may fail with ImagePullBackOff."
            ;;
        install-mayastore|install-lvmlocalpv)
            log_warn "Storage was skipped — the backend PVC may never bind."
            ;;
        install-gateway)
            log_warn "Gateway was skipped — HTTPRoutes will not be served."
            ;;
        install-weaverai)
            log_warn "The platform itself was skipped — nothing will be running."
            ;;
    esac
    return 0
}

# A component that is installed but no longer selected is reported, never removed.
# Silently deleting a storage layer because an answer changed would be far worse.
warn_orphaned_components() {
    local c
    ORPHAN_NOTES=()
    for c in "${INSTALLED_COMPONENTS[@]:-}"; do
        [[ -n "${c}" ]] || continue
        if ! component_selected "${c}"; then
            ORPHAN_NOTES[${#ORPHAN_NOTES[@]}]="helm uninstall ${c} -n ${PLATFORM_NAMESPACE}"
            log_warn "'${c}' was installed earlier in this run but is no longer selected."
            log_warn "  It is NOT removed automatically. To remove it: helm uninstall ${c} -n ${PLATFORM_NAMESPACE}"
        fi
    done
    return 0
}

_on_sigint() {
    STEP_INTERRUPTED=1
    echo >&2
    log_warn "Interrupted (Ctrl-C)."
}

recovery_menu() {
    local name="$1" rc="$2" ans
    MENU_CHOICE=""
    while [[ -z "${MENU_CHOICE}" ]]; do
        {
            echo
            echo -e "${RED}──────────────────────────────────────────────────────${NC}"
            echo -e "${RED} STEP FAILED: ${name} (exit ${rc})${NC}"
            echo -e "${RED}──────────────────────────────────────────────────────${NC}"
            echo "  [r] retry this step                    (default)"
            echo "  [s] skip it and continue"
            echo "  [w] go back to the questions, then resume here"
            echo "  [l] show more of this step's output"
            echo "  [v] view the whole install log"
            echo "  [a] abort"
            echo "Log: ${TRANSCRIPT}"
        } >&2
        ask "Choice [r/s/w/l/v/a]: "
        ans="$(printf '%s' "${REPLY_VALUE}" | tr '[:upper:]' '[:lower:]')"
        # "b" is read as back by ask(); here that means the same as going to the wizard.
        if [[ "${WIZ_SIGNAL}" == "back" ]]; then
            MENU_CHOICE="wizard"
            break
        fi
        case "${ans}" in
            ""|r) MENU_CHOICE="retry" ;;
            s)
                if [[ "${name}" == "install-weaverai" ]]; then
                    log_warn "Skipping '${name}' leaves no platform installed at all."
                    ask "Type 'yes' to skip it anyway: "
                    if [[ "$(printf '%s' "${REPLY_VALUE}" | tr '[:upper:]' '[:lower:]')" == "yes" ]]; then
                        MENU_CHOICE="skip"
                    else
                        log_info "Not skipping."
                    fi
                else
                    MENU_CHOICE="skip"
                fi
                ;;
            w) MENU_CHOICE="wizard" ;;
            a) MENU_CHOICE="abort" ;;
            l) show_step_tail "${CURRENT_BEGIN_MARK}" 200 ;;
            v) view_transcript ;;
            *) log_error "Please choose r, s, w, l, v or a." ;;
        esac
    done
    return 0
}

# Find the earliest step whose inputs changed (or whose applicability flipped) and reset it
# and everything after it. Resume is then just "run the first pending step", which also
# covers the case where invalidation reaches further back than the step that failed.
invalidate_after_wizard() {
    local n="${#EXEC_STEPS[@]}" i=0 first="" name sig
    while (( i < n )); do
        name="${EXEC_STEPS[$i]}"
        case "${EXEC_STATUS[$i]}" in
            done|skipped)
                sig="$(step_sig "${name}")"
                if [[ "${sig}" != "${EXEC_SIG[$i]}" ]]; then
                    first="${i}"
                elif ! step_applies "${name}"; then
                    first="${i}"
                fi
                ;;
            "n/a")
                if step_applies "${name}"; then
                    first="${i}"
                fi
                ;;
        esac
        if [[ -n "${first}" ]]; then
            break
        fi
        i=$(( i + 1 ))
    done

    if [[ -z "${first}" ]]; then
        log_info "None of the completed steps are affected by the changes — continuing where we left off."
        return 0
    fi

    log_warn "Answers changed. Re-running from '${EXEC_STEPS[$first]}':"
    i="${first}"
    while (( i < n )); do
        if [[ "${EXEC_STATUS[$i]}" != "pending" ]]; then
            log_warn "  - ${EXEC_STEPS[$i]}"
        fi
        EXEC_STATUS[${i}]="pending"
        i=$(( i + 1 ))
    done
    warn_orphaned_components
    return 0
}

run_exec_pipeline() {
    local n i name rc attempt begin end kind restart_wizard step_no
    n="${#EXEC_STEPS[@]}"
    trap _on_sigint INT

    while : ; do
        i="$(next_pending_index)"
        [[ -n "${i}" ]] || break
        name="${EXEC_STEPS[$i]}"

        if ! step_applies "${name}"; then
            EXEC_STATUS[${i}]="n/a"
            EXEC_SIG[${i}]="$(step_sig "${name}")"
            continue
        fi

        attempt=1
        restart_wizard=false
        while : ; do
            begin="=== STEP BEGIN ${name} (attempt ${attempt}) ==="
            end="=== STEP END ${name} (attempt ${attempt}) ==="
            CURRENT_BEGIN_MARK="${begin}"
            step_no=$(( i + 1 ))
            echo
            echo "${begin}"
            log_banner "[${step_no}/${n}] $(step_label "${name}")"
            STEP_INTERRUPTED=0
            rc=0
            kind="$(step_kind "${name}")"

            # Run the step. This must stay inlined — no wrapper function and no `||`.
            # Verified on bash 3.2 and 5.3: `wrapper || rc=$?` suppresses errexit inside the
            # subshell (the step keeps running past a failed command and reports rc=0), and a
            # `set -e` inside a wrapper leaks out globally and re-arms errexit before the
            # caller can read rc. Only this shape is correct.
            if [[ "${kind}" == "inline" ]]; then
                # Inline steps mutate globals, so no subshell. errexit is OFF inside them;
                # they check every command themselves and never call `die`.
                set +e
                step_call "${name}"
                rc=$?
                set -e
            else
                set +e
                ( set -e; step_call "${name}" )
                rc=$?
                set -e
            fi
            echo "${end} rc=${rc}"

            if (( rc == 0 )) && (( STEP_INTERRUPTED == 0 )); then
                EXEC_STATUS[${i}]="done"
                EXEC_SIG[${i}]="$(step_sig "${name}")"
                note_installed "${name}"
                log_success "${name} completed."
                break
            fi

            if (( STEP_INTERRUPTED == 1 )); then
                log_error "Step '${name}' was interrupted."
            else
                log_error "Step '${name}' failed with exit code ${rc}."
            fi
            transcript_barrier "${end}"
            show_step_tail "${begin}" 30
            recovery_menu "${name}" "${rc}"
            case "${MENU_CHOICE}" in
                retry)
                    attempt=$(( attempt + 1 ))
                    continue
                    ;;
                skip)
                    EXEC_STATUS[${i}]="skipped"
                    EXEC_SIG[${i}]="$(step_sig "${name}")"
                    SKIPPED_STEPS[${#SKIPPED_STEPS[@]}]="${name}"
                    log_warn "Step '${name}' skipped by operator."
                    warn_downstream_of "${name}"
                    break
                    ;;
                wizard)
                    run_wizard
                    print_summary
                    save_answers "${ANSWERS_FILE}"
                    invalidate_after_wizard
                    restart_wizard=true
                    break
                    ;;
                abort)
                    finish_report "aborted"
                    exit 1
                    ;;
            esac
        done

        if [[ "${restart_wizard}" == "true" ]]; then
            continue
        fi
    done

    trap - INT
    return 0
}

finish_report() {
    local outcome="$1" i=0 s
    if [[ "${outcome}" == "completed" ]]; then
        log_banner "WeaverAI installation completed"
    else
        log_banner "WeaverAI installation ${outcome}"
    fi

    echo "Steps:"
    while (( i < ${#EXEC_STEPS[@]} )); do
        printf '  %-20s %s\n' "${EXEC_STEPS[$i]}" "${EXEC_STATUS[$i]}"
        i=$(( i + 1 ))
    done

    if [[ "${#SKIPPED_STEPS[@]:-0}" -gt 0 ]]; then
        echo
        log_warn "DEGRADED — these steps were skipped:"
        for s in "${SKIPPED_STEPS[@]:-}"; do
            [[ -n "${s}" ]] && log_warn "  - ${s}"
        done
    fi

    if [[ "${#ORPHAN_NOTES[@]:-0}" -gt 0 ]]; then
        echo
        log_warn "Components left installed but no longer selected. Remove them manually if you want them gone:"
        for s in "${ORPHAN_NOTES[@]:-}"; do
            [[ -n "${s}" ]] && log_warn "  ${s}"
        done
    fi

    echo
    echo "Install log:  ${TRANSCRIPT}"
    echo "Answer file:  ${ANSWERS_FILE}"
    if [[ "${outcome}" == "completed" && "${VALIDATE_ONLY}" == "false" ]]; then
        echo "Platform URL: ${GATEWAY_SCHEME}://$(normalize_hostname "${PLATFORM_HOSTNAME}")"
    fi
    echo "(the log contains colour codes — read it with 'less -R')"
    return 0
}

# ---------------------------------------------------------------------------
# Step implementations
# ---------------------------------------------------------------------------

# INLINE step: mutates CORE_BUNDLE_PATH / CORE_BUNDLE_WORK_DIR, so no subshell and no `die`.
do_resolve_bundle() {
    local input="${_CORE_BUNDLE_PATH_INPUT}" entry candidate

    if [[ -z "${input}" ]]; then
        log_error "No CoreBundle path was provided."
        return 1
    fi

    # A retry must not leak the previous extraction.
    if [[ -n "${CORE_BUNDLE_WORK_DIR}" && -d "${CORE_BUNDLE_WORK_DIR}" ]]; then
        rm -rf "${CORE_BUNDLE_WORK_DIR}"
        CORE_BUNDLE_WORK_DIR=""
    fi

    if [[ -d "${input}" ]]; then
        CORE_BUNDLE_PATH="${input}"
        log_info "Using CoreBundle directory: ${CORE_BUNDLE_PATH}"
        return 0
    fi
    if [[ ! -f "${input}" ]]; then
        log_error "Core bundle path not found: ${input}"
        return 1
    fi
    case "${input}" in
        *.tar.gz|*.tgz) ;;
        *)
            log_error "Core bundle must be a directory or a .tar.gz/.tgz archive: ${input}"
            return 1
            ;;
    esac
    command -v tar >/dev/null 2>&1 || { log_error "Missing required command: tar"; return 1; }

    CORE_BUNDLE_WORK_DIR="$(mktemp -d -t weaverai-corebundle-XXXXXX)" \
        || { log_error "Could not create a temporary directory"; return 1; }
    log_info "Extracting ${input}"
    tar -xzf "${input}" -C "${CORE_BUNDLE_WORK_DIR}" \
        || { log_error "Failed to extract ${input}"; return 1; }

    if [[ -d "${CORE_BUNDLE_WORK_DIR}/CoreBundle" ]]; then
        CORE_BUNDLE_PATH="${CORE_BUNDLE_WORK_DIR}/CoreBundle"
        log_info "CoreBundle extracted to ${CORE_BUNDLE_PATH}"
        return 0
    fi
    shopt -s nullglob
    for entry in "${CORE_BUNDLE_WORK_DIR}"/*; do
        [[ -d "${entry}" ]] || continue
        candidate="${entry}"
        if [[ -d "${candidate}/weaverai" ]]; then
            CORE_BUNDLE_PATH="${candidate}"
            shopt -u nullglob
            log_info "CoreBundle extracted to ${CORE_BUNDLE_PATH}"
            return 0
        fi
    done
    shopt -u nullglob
    log_error "Could not locate component folders after extracting: ${input}"
    return 1
}

# INLINE step: sets WORK_DIR.
do_init_workspace() {
    if [[ -n "${WORK_DIR}" && -d "${WORK_DIR}" ]]; then
        log_info "Staging workspace already present: ${WORK_DIR}"
        return 0
    fi
    WORK_DIR="$(mktemp -d -t weaverai-minimal-XXXXXX)" \
        || { log_error "Could not create the staging workspace"; return 1; }
    log_info "Staging workspace: ${WORK_DIR}"
    return 0
}

do_stage_components() {
    local component
    while IFS= read -r component; do
        [[ -n "${component}" ]] || continue
        log_info "Staging ${component}"
        rewrite_images_for_component "${component}"
    done < <(selected_components)
    render_weaverai_httproute
    render_weaverai_values
    log_success "Components staged under ${WORK_DIR}"
    return 0
}

_zot_extract_bundle() {
    # Extracts the ZotBundle and echoes the directory holding images/ + manifest.txt.
    # Lives under WORK_DIR because this runs inside a subshell step: a mktemp path assigned
    # to a global here would be invisible to the parent's cleanup and leak on every retry.
    # Nothing may be logged to stdout — the caller captures it via command substitution.
    local dest="${WORK_DIR}/zotbundle" root="" entry
    if [[ -d "${ZOT_BUNDLE_PATH}" ]]; then
        # An already-extracted bundle directory.
        rm -rf "${dest}"
        mkdir -p "$(dirname "${dest}")"
        cp -a "${ZOT_BUNDLE_PATH}" "${dest}" || die "Failed to copy ZotBundle: ${ZOT_BUNDLE_PATH}"
        if [[ -d "${dest}/images" ]]; then
            root="${dest}"
        else
            shopt -s nullglob
            for entry in "${dest}"/*; do
                if [[ -d "${entry}/images" ]]; then
                    root="${entry}"
                    break
                fi
            done
            shopt -u nullglob
        fi
        [[ -n "${root}" ]] || die "ZotBundle does not contain an images/ directory: ${ZOT_BUNDLE_PATH}"
        echo "${root}"
        return 0
    fi
    rm -rf "${dest}"
    mkdir -p "${dest}" || die "Could not create ${dest}"
    tar -xzf "${ZOT_BUNDLE_PATH}" -C "${dest}" \
        || die "Failed to extract ZotBundle: ${ZOT_BUNDLE_PATH}"
    if [[ -d "${dest}/images" ]]; then
        root="${dest}"
    else
        shopt -s nullglob
        for entry in "${dest}"/*; do
            if [[ -d "${entry}/images" ]]; then
                root="${entry}"
                break
            fi
        done
        shopt -u nullglob
    fi
    [[ -n "${root}" ]] || die "ZotBundle does not contain an images/ directory: ${ZOT_BUNDLE_PATH}"
    echo "${root}"
}

_zot_verify_manifest() {
    local root="$1" manifest="${1}/manifest.txt"
    if [[ ! -f "${manifest}" ]]; then
        log_warn "ZotBundle has no manifest.txt — cannot verify the seeded images."
        return 0
    fi
    local ref repo tag missing=0 checked=0
    while IFS= read -r ref; do
        [[ -n "${ref}" ]] || continue
        case "${ref}" in \#*) continue ;; esac
        repo="${ref%:*}"
        tag="${ref##*:}"
        checked=$(( checked + 1 ))
        local -a _verify_args=(--silent --show-error --insecure --fail --max-time 10)
        [[ -n "${REGISTRY_USER}" && -n "${REGISTRY_PASSWORD}" ]] && \
            _verify_args+=(-u "${REGISTRY_USER}:${REGISTRY_PASSWORD}")
        if ! curl "${_verify_args[@]}" \
                "https://${REGISTRY_HOST}/v2/${repo}/manifests/${tag}" >/dev/null 2>&1; then
            log_error "  missing from the registry: ${repo}:${tag}"
            missing=$(( missing + 1 ))
        fi
    done < "${manifest}"
    if (( missing > 0 )); then
        die "${missing} of ${checked} seeded images are not served by ${REGISTRY_HOST}"
    fi
    log_success "All ${checked} bundled images are served by ${REGISTRY_HOST}"
    return 0
}

do_zot_seed() {
    # Re-runs of install.sh never carry REGISTRY_PASSWORD forward (never saved to the answer
    # file), so pick up the real credential from disk if a previous run already generated one.
    resolve_zot_admin_credentials

    # Seed env starts with REGISTRY_HOST so the array is never empty — "${arr[@]:-}" on an
    # empty array yields one empty argument, and `env ""` is an error.
    local zot_script bundle_root="" seed_env=()
    seed_env[${#seed_env[@]}]="REGISTRY_HOST=${REGISTRY_HOST}"
    seed_env[${#seed_env[@]}]="ZOT_ADMIN_USER=${REGISTRY_USER}"
    seed_env[${#seed_env[@]}]="ZOT_ADMIN_PASSWORD=${REGISTRY_PASSWORD}"

    if is_registry_trusted "${REGISTRY_HOST}" && systemctl is-active --quiet zot.service 2>/dev/null; then
        log_success "Zot is already installed, trusted and serving at ${REGISTRY_HOST}."
        if [[ "${USE_ZOT_BUNDLE}" == "true" ]]; then
            bundle_root="$(_zot_extract_bundle)"
            _zot_verify_manifest "${bundle_root}"
        fi
        return 0
    fi

    if is_registry_healthy "${REGISTRY_HOST}" && ! is_registry_trusted "${REGISTRY_HOST}"; then
        # The registry is up but this host does not trust its CA. That is a trust problem,
        # so do NOT reinstall Zot (which would mint a brand new CA and invalidate every
        # client that already trusts the current one).
        log_warn "${REGISTRY_HOST} is reachable but not trusted by this host's CA store."
        log_warn "Leaving Zot alone; the registry-trust step will re-apply the CA."
        return 0
    fi

    zot_script="${CORE_BUNDLE_PATH}/registry/install-zot.sh"
    [[ -f "${zot_script}" ]] || zot_script="${SCRIPT_DIR}/registry/install-zot.sh"
    [[ -f "${zot_script}" ]] || zot_script="${SCRIPT_DIR}/core/registry/install-zot.sh"
    require_file "${zot_script}"

    if [[ "${USE_ZOT_BUNDLE}" == "true" ]]; then
        bundle_root="$(_zot_extract_bundle)"
        log_info "Seeding Zot from ${ZOT_BUNDLE_PATH} (no docker push needed)"
        seed_env[${#seed_env[@]}]="ZOT_IMAGES_SEED_DIR=${bundle_root}/images"
        local bundled_binary
        bundled_binary="$(ls -1 "${bundle_root}"/zot-linux-* 2>/dev/null | head -1 || true)"
        if [[ -n "${bundled_binary}" ]]; then
            seed_env[${#seed_env[@]}]="ZOT_BINARY=${bundled_binary}"
        fi
    fi

    log_info "Running the Zot installer: ${zot_script}"
    if [[ $EUID -eq 0 ]]; then
        env "${seed_env[@]}" bash "${zot_script}"
    elif command -v sudo >/dev/null 2>&1; then
        sudo env "${seed_env[@]}" bash "${zot_script}"
    else
        die "Installing Zot needs root privileges or sudo"
    fi

    is_registry_healthy "${REGISTRY_HOST}" || die "Zot is still not reachable at ${REGISTRY_HOST}"

    if [[ "${USE_ZOT_BUNDLE}" == "true" ]]; then
        _zot_verify_manifest "${bundle_root}"
    fi
    return 0
}

do_registry_trust() {
    local ca_source="" ca_dest=""

    if [[ "${REGISTRY_MODE}" == "zot" ]]; then
        resolve_zot_admin_credentials
        # install-zot.sh already anchored its CA; point containerd at the same file.
        ca_dest="$(weaverai_ca_anchor_path)"
        if [[ -f "${ca_dest}" ]]; then
            configure_containerd_registry_ca "${REGISTRY_HOST}" "${ca_dest}"
        else
            log_warn "CA not found at ${ca_dest}; skipping containerd setup. (The Zot installer usually creates it.)"
        fi
        return 0
    fi

    # YourRegistry: optional customer-supplied CA.
    ca_source="${REGISTRY_CA_FILE}"
    if [[ -z "${ca_source}" ]]; then
        log_info "No registry CA supplied — nothing to install."
        return 0
    fi
    require_file "${ca_source}"

    if [[ $EUID -ne 0 ]]; then
        log_warn "Not running as root: copy the CA manually, e.g."
        log_warn "  sudo mkdir -p /etc/docker/certs.d/${REGISTRY_HOST} && sudo cp ${ca_source} /etc/docker/certs.d/${REGISTRY_HOST}/ca.crt"
        return 0
    fi

    mkdir -p "/etc/docker/certs.d/${REGISTRY_HOST}"
    cp -a "${ca_source}" "/etc/docker/certs.d/${REGISTRY_HOST}/ca.crt"
    log_success "Installed the registry CA for docker at /etc/docker/certs.d/${REGISTRY_HOST}/ca.crt"

    ca_dest="$(weaverai_install_system_ca "${ca_source}")" \
        || log_warn "System trust update failed; containerd hosts.toml will still reference ${ca_dest}."
    configure_containerd_registry_ca "${REGISTRY_HOST}" "${ca_dest}"
    return 0
}

do_registry_login() {
    if [[ -z "${REGISTRY_USER}" ]]; then
        log_info "No registry username supplied — skipping docker login."
        return 0
    fi
    if [[ -z "${REGISTRY_PASSWORD}" ]]; then
        die "No registry password captured for ${REGISTRY_USER}. Re-run and enter it at the prompt."
    fi
    # Build the full argv so the array is never empty: "${arr[@]:-}" on an empty array
    # expands to one EMPTY argument, which docker would read as the registry name.
    local args=()
    if [[ "${REGISTRY_INSECURE}" == "true" ]]; then
        args[${#args[@]}]="--tls-verify=false"
    fi
    args[${#args[@]}]="${REGISTRY_HOST}"
    args[${#args[@]}]="-u"
    args[${#args[@]}]="${REGISTRY_USER}"
    args[${#args[@]}]="--password-stdin"
    printf '%s' "${REGISTRY_PASSWORD}" | docker login "${args[@]}"
    log_success "Logged in to ${REGISTRY_HOST}"
    return 0
}

# INLINE step: sets BACKEND_PVC_SIZE and prompts. Kept here rather than in the wizard
# because its suggested default comes from live Mayastor capacity, which does not exist
# until install-mayastore has run.
do_backend_pvc_size() {
    local values_file="${WORK_DIR}/weaverai/values.yaml"
    if [[ ! -f "${values_file}" ]]; then
        log_warn "No staged weaverai/values.yaml — skipping PVC sizing."
        return 0
    fi

    local suggested_size="10Gi"
    if [[ "${INSTALL_MAYASTOR}" == "true" ]]; then
        local free_gib suggested_gib
        free_gib="$(detect_mayastor_pool_free_gib)"
        if [[ "${free_gib}" =~ ^[0-9]+$ ]] && (( free_gib > 0 )); then
            suggested_gib=$(( free_gib * 70 / 100 ))
            (( suggested_gib >= 1 )) || suggested_gib=1
            (( suggested_gib <= 50 )) || suggested_gib=50
            suggested_size="${suggested_gib}Gi"
            log_info "Online Mayastor pool free capacity is about ${free_gib}Gi (suggesting ${suggested_size})."
        else
            log_warn "Could not determine Mayastor free capacity; defaulting to ${suggested_size}."
        fi
    fi

    # No back navigation here: this is mid-install, not part of the wizard.
    local previous="${BACKEND_PVC_SIZE}"
    prompt_default "Backend persistence PVC size for WeaverAI (e.g. 2Gi, 10Gi)" "${suggested_size}" BACKEND_PVC_SIZE
    if [[ "${WIZ_SIGNAL}" == "back" ]]; then
        WIZ_SIGNAL=""
        BACKEND_PVC_SIZE="${previous}"
        [[ -n "${BACKEND_PVC_SIZE}" ]] || BACKEND_PVC_SIZE="${suggested_size}"
        log_info "Going back is not available mid-install; using ${BACKEND_PVC_SIZE}."
    fi
    if [[ "${BACKEND_PVC_SIZE}" =~ ^[0-9]+$ ]]; then
        BACKEND_PVC_SIZE="${BACKEND_PVC_SIZE}Gi"
        log_info "PVC size normalised to ${BACKEND_PVC_SIZE}"
    fi
    if [[ ! "${BACKEND_PVC_SIZE}" =~ ^[0-9]+(Ki|Mi|Gi|Ti)$ ]]; then
        log_error "'${BACKEND_PVC_SIZE}' is not a Kubernetes quantity (e.g. 10Gi)."
        return 1
    fi

    local backend_size_esc
    backend_size_esc="$(escape_sed_replacement "${BACKEND_PVC_SIZE}")"
    # Only the persistence block's size:, not every size: key in the file.
    sed -i "/^[[:space:]]*persistence:/,/^[^[:space:]]/ s#^\\([[:space:]]*size:[[:space:]]*\\).*#\\1${backend_size_esc}#" \
        "${values_file}"
    if ! grep -q "size:[[:space:]]*${BACKEND_PVC_SIZE}" "${values_file}"; then
        # Fall back to the original broader rewrite if the persistence block was not found.
        sed -i "s#^\\([[:space:]]*size:[[:space:]]*\\).*#\\1${backend_size_esc}#g" "${values_file}"
    fi
    log_info "WeaverAI backend PVC size set to ${BACKEND_PVC_SIZE}"
    return 0
}

# ---------------------------------------------------------------------------

main() {
    parse_args "$@"
    resolve_state_dir
    init_transcript

    ANSWERS_FILE="${STATE_DIR}/install-answers.env"
    # Prefer the answer file next to the script when one is already there: the air-gap
    # orchestrator pre-seeds that path before invoking us.
    if [[ -f "${LEGACY_ANSWERS_FILE}" ]]; then
        load_answers_file "${LEGACY_ANSWERS_FILE}"
    elif [[ -f "${ANSWERS_FILE}" ]]; then
        load_answers_file "${ANSWERS_FILE}"
    fi

    exec_steps_init

    local action="wizard"
    while [[ "${action}" == "wizard" ]]; do
        run_wizard
        print_summary
        save_answers "${ANSWERS_FILE}"
        if [[ "${VALIDATE_ONLY}" == "true" ]]; then
            action="start"
            break
        fi
        action="$(confirm_start)"
    done
    if [[ "${action}" == "abort" ]]; then
        finish_report "aborted"
        exit 1
    fi

    run_exec_pipeline

    if [[ "${VALIDATE_ONLY}" == "true" ]]; then
        finish_report "validated (nothing was installed)"
        return 0
    fi
    finish_report "completed"
    return 0
}

main "$@"
