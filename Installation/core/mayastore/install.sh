#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
VALIDATE_ONLY="${VALIDATE_ONLY:-false}"
VALUES_FILE="${VALUES_FILE:-${SCRIPT_DIR}/values.yaml}"
DAEMONSET_FILE="${DAEMONSET_FILE:-${SCRIPT_DIR}/DaemonSet.yaml}"
STORAGECLASS_FILE="${STORAGECLASS_FILE:-${SCRIPT_DIR}/StorageClass.yaml}"
CHART_FILE="${CHART_FILE:-}"
MAYASTOR_TARGET_NODE="${MAYASTOR_TARGET_NODE:-}"
MAYASTOR_DISK_URI="${MAYASTOR_DISK_URI:-}"
MAYASTOR_ALLOW_HOST_TUNING="${MAYASTOR_ALLOW_HOST_TUNING:-false}"
MAYASTOR_HUGEPAGES_2MI="${MAYASTOR_HUGEPAGES_2MI:-1024}"
MAYASTOR_POOL_NAME="${MAYASTOR_POOL_NAME:-}"
MAYASTOR_POOL_SIZE_GIB="${MAYASTOR_POOL_SIZE_GIB:-}"
DISKPOOL_CRD_FILE="${DISKPOOL_CRD_FILE:-${SCRIPT_DIR}/DiskPoolCrd.yaml}"
DISKPOOL_RESOURCE=""
DISKPOOL_APIVERSION=""

log() { echo "[Mayastor] $*"; }
die() { echo "[Mayastor][ERROR] $*" >&2; exit 1; }

bool_true() {
    case "${1:-}" in
        true|TRUE|1|yes|YES|y|Y) return 0 ;;
        *) return 1 ;;
    esac
}

prompt_select_option() {
    local prompt="$1"
    local var_name="$2"
    shift 2
    local options=("$@")
    local idx=1
    local choice=""

    [[ "${#options[@]}" -gt 0 ]] || die "prompt_select_option called with no options"
    echo "${prompt}"
    for choice in "${options[@]}"; do
        echo "  ${idx}) ${choice}"
        idx=$((idx + 1))
    done

    while true; do
        read -r -p "Select option [1-${#options[@]}]: " choice
        if [[ "${choice}" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#options[@]} )); then
            printf -v "${var_name}" '%s' "${options[$((choice - 1))]}"
            return
        fi
        echo "[Mayastor][ERROR] Invalid selection." >&2
    done
}

prompt_yes_no() {
    local prompt="$1"
    local default="$2"
    local var_name="$3"
    local value=""
    local display="[y/N]"

    if [[ "${default}" == "y" ]]; then
        display="[Y/n]"
    fi

    read -r -p "${prompt} ${display}: " value
    value="$(echo "${value}" | tr '[:upper:]' '[:lower:]')"
    if [[ -z "${value}" ]]; then
        value="${default}"
    fi

    if [[ "${value}" == "y" || "${value}" == "yes" ]]; then
        printf -v "${var_name}" '%s' "true"
    else
        printf -v "${var_name}" '%s' "false"
    fi
}

quantity_to_mib() {
    local qty="$1"
    if [[ -z "${qty}" ]]; then
        echo 0
        return
    fi
    case "${qty}" in
        *Gi) echo $(( ${qty%Gi} * 1024 )) ;;
        *Mi) echo "${qty%Mi}" ;;
        *Ki) echo $(( ${qty%Ki} / 1024 )) ;;
        *) echo "${qty}" ;;
    esac
}

get_node_hugepages_mib() {
    local node="$1"
    local qty
    qty="$(kubectl get node "${node}" -o jsonpath='{.status.capacity.hugepages-2Mi}' 2>/dev/null || true)"
    quantity_to_mib "${qty:-0}"
}

wait_for_node_ready() {
    local node="$1"
    local timeout_s="${2:-180}"
    local waited=0

    while (( waited < timeout_s )); do
        if [[ "$(kubectl get node "${node}" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')" == *"True"* ]]; then
            return
        fi
        sleep 5
        waited=$((waited + 5))
    done

    die "Node ${node} did not return to Ready state within ${timeout_s}s"
}

wait_for_pod_running() {
    local namespace="$1"
    local pod="$2"
    local timeout_s="${3:-180}"
    local waited=0
    local phase=""

    while (( waited < timeout_s )); do
        phase="$(kubectl get pod -n "${namespace}" "${pod}" -o jsonpath='{.status.phase}' 2>/dev/null || true)"
        if [[ "${phase}" == "Running" ]]; then
            return
        fi
        sleep 5
        waited=$((waited + 5))
    done

    die "Pod ${namespace}/${pod} did not reach Running state within ${timeout_s}s"
}

loader_pod_for_node() {
    local node="$1"
    kubectl get pods -n "${NAMESPACE}" -l app=nvme-tcp-module-loader --field-selector "spec.nodeName=${node}" \
        -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' 2>/dev/null | head -n1
}

wait_for_loader_pod_on_node() {
    local node="$1"
    local waited=0
    local pod=""

    while (( waited < 300 )); do
        pod="$(loader_pod_for_node "${node}")"
        if [[ -n "${pod}" ]]; then
            log "nvme-tcp-module-loader pod on ${node}: ${pod}"
            return
        fi
        sleep 2
        waited=$((waited + 2))
    done
    kubectl get pods -n "${NAMESPACE}" -l app=nvme-tcp-module-loader -o wide || true
    die "nvme-tcp-module-loader did not schedule on node ${node} within 300s (required for host disk discovery)"
}

host_exec_on_node() {
    local node="$1"
    local cmd="$2"
    local pod
    pod="$(loader_pod_for_node "${node}")"
    [[ -n "${pod}" ]] || die "Could not find nvme-tcp-module-loader pod on node ${node}"
    wait_for_pod_running "${NAMESPACE}" "${pod}" 180
    kubectl exec -n "${NAMESPACE}" "${pod}" -- nsenter -t 1 -m -u -i -n -p -- bash -lc "${cmd}"
}

detect_diskpool_resource() {
    local detected=""
    detected="$(kubectl api-resources --api-group=openebs.io -o name 2>/dev/null | awk '/diskpool/ {print; exit}')"
    if [[ -n "${detected}" ]]; then
        DISKPOOL_RESOURCE="${detected}"
        return 0
    fi
    return 1
}

detect_diskpool_apiversion() {
    local preferred=("openebs.io/v1beta3" "openebs.io/v1beta2" "openebs.io/v1beta1" "openebs.io/v1alpha1")
    local ver
    for ver in "${preferred[@]}"; do
        if kubectl api-versions 2>/dev/null | awk -v target="${ver}" '$0==target{found=1} END{exit !found}'; then
            DISKPOOL_APIVERSION="${ver}"
            return 0
        fi
    done
    # Fallback to the first openebs.io API version the cluster serves.
    ver="$(kubectl api-versions 2>/dev/null | awk '/^openebs\.io\//{print; exit}')"
    if [[ -n "${ver}" ]]; then
        DISKPOOL_APIVERSION="${ver}"
        return 0
    fi
    return 1
}

wait_for_diskpool_api() {
    local timeout_s="${1:-180}"
    local waited=0
    while (( waited < timeout_s )); do
        if detect_diskpool_resource && detect_diskpool_apiversion; then
            return 0
        fi
        sleep 5
        waited=$((waited + 5))
    done
    return 1
}

ensure_diskpool_api() {
    if wait_for_diskpool_api 60; then
        return
    fi

    if [[ -f "${DISKPOOL_CRD_FILE}" ]]; then
        log "DiskPool API missing; applying bundled CRD from ${DISKPOOL_CRD_FILE}"
        kubectl apply -f "${DISKPOOL_CRD_FILE}" >/dev/null
        if wait_for_diskpool_api 120; then
            return
        fi
    fi

    die "DiskPool API is unavailable (resource kind DiskPool in group openebs.io not served). Ensure Mayastor CRDs are present or provide ${DISKPOOL_CRD_FILE}."
}

determine_target_node() {
    if [[ -n "${MAYASTOR_TARGET_NODE}" ]]; then
        kubectl get node "${MAYASTOR_TARGET_NODE}" >/dev/null 2>&1 || die "Configured MAYASTOR_TARGET_NODE not found: ${MAYASTOR_TARGET_NODE}"
        return
    fi

    local nodes=()
    local node
    while IFS= read -r node; do
        [[ -n "${node}" ]] || continue
        nodes+=("${node}")
    done < <(kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}')

    [[ "${#nodes[@]}" -gt 0 ]] || die "No Kubernetes nodes available for Mayastor"
    if [[ "${#nodes[@]}" -eq 1 ]]; then
        MAYASTOR_TARGET_NODE="${nodes[0]}"
        log "Auto-selected Mayastor node: ${MAYASTOR_TARGET_NODE}"
    else
        prompt_select_option "Select target node for Mayastor io-engine and DiskPool:" MAYASTOR_TARGET_NODE "${nodes[@]}"
    fi
}

ensure_node_label() {
    local node="$1"
    local current
    current="$(kubectl get node "${node}" -o jsonpath='{.metadata.labels.openebs\.io/engine}' 2>/dev/null || true)"
    if [[ "${current}" != "mayastor" ]]; then
        log "Applying node label openebs.io/engine=mayastor on ${node}"
        kubectl label node "${node}" openebs.io/engine=mayastor --overwrite >/dev/null
    fi
}

ensure_hugepages() {
    local node="$1"
    local required_mib=$(( MAYASTOR_HUGEPAGES_2MI * 2 ))
    local current_mib
    current_mib="$(get_node_hugepages_mib "${node}")"
    if (( current_mib >= required_mib )); then
        log "HugePages already sufficient on ${node} (${current_mib}Mi)"
        return
    fi

    if ! bool_true "${MAYASTOR_ALLOW_HOST_TUNING}"; then
        die "HugePages insufficient on ${node} (${current_mib}Mi < ${required_mib}Mi) and host auto-config disabled. Re-run with host auto-config enabled."
    fi

    log "Configuring HugePages on ${node} (target $((MAYASTOR_HUGEPAGES_2MI * 2))Mi, ${MAYASTOR_HUGEPAGES_2MI} x 2Mi pages)"
    host_exec_on_node "${node}" "set -euo pipefail; echo 'vm.nr_hugepages=${MAYASTOR_HUGEPAGES_2MI}' > /etc/sysctl.d/99-mayastor-hugepages.conf; sysctl --system >/dev/null; sysctl -w vm.nr_hugepages=${MAYASTOR_HUGEPAGES_2MI} >/dev/null"
    host_exec_on_node "${node}" "systemctl restart kubelet"
    wait_for_node_ready "${node}" 180

    local waited=0
    while (( waited < 180 )); do
        current_mib="$(get_node_hugepages_mib "${node}")"
        if (( current_mib >= required_mib )); then
            log "HugePages ready on ${node} (${current_mib}Mi)"
            return
        fi
        sleep 5
        waited=$((waited + 5))
    done

    die "HugePages still insufficient on ${node} after auto-config (${current_mib}Mi < ${required_mib}Mi)"
}

validate_disk_uri() {
    local uri="$1"
    case "${uri}" in
        aio:///dev/disk/by-id/*|aio:///dev/disk/by-path/*) return 0 ;;
    esac
    if [[ "${uri}" =~ ^aio:///dev/(sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|nbd[0-9]+)$ ]]; then
        return 0
    fi
    return 1
}

wipe_disk_uri_on_node() {
    local node="$1"
    local uri="$2"
    local disk_path

    validate_disk_uri "${uri}" || die "Cannot wipe invalid disk URI: ${uri}"
    disk_path="${uri#aio://}"
    [[ -n "${disk_path}" ]] || die "Could not derive disk path from URI: ${uri}"

    log "Wiping disk signatures on ${uri} at node ${node}"
    host_exec_on_node "${node}" "set -euo pipefail; dev_real=\"\$(readlink -f \"${disk_path}\" 2>/dev/null || true)\"; [[ -n \"\$dev_real\" ]] || dev_real=\"${disk_path}\"; wipefs -a \"\$dev_real\"; if command -v sgdisk >/dev/null 2>&1; then sgdisk --zap-all \"\$dev_real\" || true; fi"
}

discover_disk_candidates() {
    local node="$1"
    host_exec_on_node "${node}" '
set -euo pipefail
shopt -s nullglob
root_src="$(findmnt -n -o SOURCE / || true)"
root_parent=""
if [[ -n "${root_src}" ]]; then
  root_parent="$(lsblk -no PKNAME "${root_src}" 2>/dev/null || true)"
  if [[ -z "${root_parent}" ]]; then
    root_parent="$(lsblk -no PKNAME "/dev/$(basename "${root_src}")" 2>/dev/null || true)"
  fi
fi

for dev in $(lsblk -dn -o NAME,TYPE,RO | awk '"'"'$2=="disk" && $3=="0"{print $1}'"'"'); do
  [[ -b "/dev/${dev}" ]] || continue
  dev_real="$(readlink -f "/dev/${dev}" 2>/dev/null || echo "/dev/${dev}")"

  [[ "${dev}" == "${root_parent}" ]] && continue

  if lsblk -nr -o MOUNTPOINT "${dev_real}" | awk '"'"'NF{found=1} END{exit !found}'"'"'; then
    continue
  fi

  if blkid -p "${dev_real}" >/dev/null 2>&1; then
    continue
  fi

  size="$(lsblk -dn -o SIZE "${dev_real}")"
  persistent=""
  for link in /dev/disk/by-id/*; do
    [[ -e "${link}" ]] || continue
    case "${link}" in
      *-part*) continue ;;
    esac
    if [[ "$(readlink -f "${link}")" == "${dev_real}" ]]; then
      persistent="${link}"
      break
    fi
  done
  if [[ -z "${persistent}" ]]; then
    for link in /dev/disk/by-path/*; do
      [[ -e "${link}" ]] || continue
      if [[ "$(readlink -f "${link}")" == "${dev_real}" ]]; then
        persistent="${link}"
        break
      fi
    done
  fi
  if [[ -z "${persistent}" ]]; then
    persistent="${dev_real}"
  fi

  echo "aio://${persistent}|${dev}|${size}"
done
'
}

# Same as discover_disk_candidates but includes disks that still have blkid signatures (e.g. leftover GPT).
# Fourth field: empty or "blkid_signature".
discover_disk_candidates_broad() {
    local node="$1"
    host_exec_on_node "${node}" '
set -euo pipefail
shopt -s nullglob
root_src="$(findmnt -n -o SOURCE / || true)"
root_parent=""
if [[ -n "${root_src}" ]]; then
  root_parent="$(lsblk -no PKNAME "${root_src}" 2>/dev/null || true)"
  if [[ -z "${root_parent}" ]]; then
    root_parent="$(lsblk -no PKNAME "/dev/$(basename "${root_src}")" 2>/dev/null || true)"
  fi
fi

for dev in $(lsblk -dn -o NAME,TYPE,RO | awk '"'"'$2=="disk" && $3=="0"{print $1}'"'"'); do
  [[ -b "/dev/${dev}" ]] || continue
  dev_real="$(readlink -f "/dev/${dev}" 2>/dev/null || echo "/dev/${dev}")"

  [[ "${dev}" == "${root_parent}" ]] && continue

  if lsblk -nr -o MOUNTPOINT "${dev_real}" | awk '"'"'NF{found=1} END{exit !found}'"'"'; then
    continue
  fi

  sig=""
  if blkid -p "${dev_real}" >/dev/null 2>&1; then
    sig="blkid_signature"
  fi

  size="$(lsblk -dn -o SIZE "${dev_real}")"
  persistent=""
  for link in /dev/disk/by-id/*; do
    [[ -e "${link}" ]] || continue
    case "${link}" in
      *-part*) continue ;;
    esac
    if [[ "$(readlink -f "${link}")" == "${dev_real}" ]]; then
      persistent="${link}"
      break
    fi
  done
  if [[ -z "${persistent}" ]]; then
    for link in /dev/disk/by-path/*; do
      [[ -e "${link}" ]] || continue
      if [[ "$(readlink -f "${link}")" == "${dev_real}" ]]; then
        persistent="${link}"
        break
      fi
    done
  fi
  if [[ -z "${persistent}" ]]; then
    persistent="${dev_real}"
  fi

  echo "aio://${persistent}|${dev}|${size}|${sig}"
done
'
}

select_disk_uri() {
    local node="$1"
    if [[ -n "${MAYASTOR_DISK_URI}" ]]; then
        validate_disk_uri "${MAYASTOR_DISK_URI}" || die "Invalid MAYASTOR_DISK_URI. Use aio:///dev/disk/by-id/..., aio:///dev/disk/by-path/..., or aio:///dev/sdX / aio:///dev/nvme..."
        return
    fi

    local strict=()
    local line
    while IFS= read -r line; do
        [[ -n "${line}" ]] || continue
        strict+=("${line}")
    done < <(discover_disk_candidates "${node}")

    local use_menu="false"
    local accept=""

    if [[ "${#strict[@]}" -eq 1 ]]; then
        local u d sz
        IFS='|' read -r u d sz <<< "${strict[0]}"
        prompt_yes_no "Use auto-detected disk ${u} (kernel name ${d}, ${sz}) for Mayastor DiskPool?" "y" accept
        if bool_true "${accept}"; then
            MAYASTOR_DISK_URI="${u}"
            log "Selected disk for Mayastor pool: ${MAYASTOR_DISK_URI}"
            return
        fi
        use_menu="true"
    elif [[ "${#strict[@]}" -gt 1 ]]; then
        use_menu="true"
    else
        log "Strict auto-discovery found no disk (unused whole disk with no blkid signature). Listing broader candidates (may include disks with leftover signatures)."
        use_menu="true"
    fi

    local options=()
    local labels=()
    local -a disk_menu=()
    local uri dev size sig label

    if bool_true "${use_menu}"; then
        disk_menu=()
        if [[ "${#strict[@]}" -gt 0 && "${#strict[@]}" -ne 1 ]]; then
            disk_menu=("${strict[@]}")
        elif [[ "${#strict[@]}" -eq 1 ]]; then
            # User declined single auto pick; show full list including blkid-signature disks.
            while IFS= read -r line; do
                [[ -n "${line}" ]] || continue
                disk_menu+=("${line}")
            done < <(discover_disk_candidates_broad "${node}")
        else
            while IFS= read -r line; do
                [[ -n "${line}" ]] || continue
                disk_menu+=("${line}")
            done < <(discover_disk_candidates_broad "${node}")
        fi

        [[ "${#disk_menu[@]}" -gt 0 ]] || die "No usable block devices on ${node} for Mayastor. Add a dedicated disk or set MAYASTOR_DISK_URI."

        for line in "${disk_menu[@]}"; do
            IFS='|' read -r uri dev size sig <<< "${line}"
            label="${uri} (${dev}, ${size})"
            [[ -n "${sig}" ]] && label="${label} [${sig} - wipe may be required]"
            labels+=("${label}")
            options+=("${uri}|${dev}|${size}|${sig}")
        done

        labels+=("Enter aio:// disk URI manually")
        options+=("MANUAL_ENTRY")

        local picked_label=""
        prompt_select_option "Select disk for Mayastor DiskPool:" picked_label "${labels[@]}"

        if [[ "${picked_label}" == "Enter aio:// disk URI manually" ]]; then
            local manual=""
            while true; do
                read -r -p "Mayastor disk aio URI (e.g. aio:///dev/disk/by-id/... or aio:///dev/sdb): " manual
                manual="$(echo "${manual}" | tr -d "\r" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
                [[ -n "${manual}" ]] || continue
                if validate_disk_uri "${manual}"; then
                    MAYASTOR_DISK_URI="${manual}"
                    break
                fi
                echo "[Mayastor][ERROR] Invalid aio URI format." >&2
            done
        else
            local idx picked_opt
            picked_opt=""
            for idx in "${!labels[@]}"; do
                if [[ "${labels[${idx}]}" == "${picked_label}" ]]; then
                    picked_opt="${options[${idx}]}"
                    break
                fi
            done
            [[ -n "${picked_opt}" && "${picked_opt}" != "MANUAL_ENTRY" ]] || die "Internal error: disk selection mismatch"
            MAYASTOR_DISK_URI="${picked_opt%%|*}"
        fi
        log "Selected disk for Mayastor pool: ${MAYASTOR_DISK_URI}"
    fi
}

configure_diskpool_size_strategy() {
    local use_full_disk=true
    local value=""
    prompt_yes_no "Use full selected disk for Mayastor pool? (recommended)" "y" use_full_disk
    if bool_true "${use_full_disk}"; then
        MAYASTOR_POOL_SIZE_GIB=""
        return
    fi

    while true; do
        read -r -p "Desired Mayastor pool size in Gi (integer): " value
        if [[ "${value}" =~ ^[0-9]+$ ]] && (( value > 0 )); then
            MAYASTOR_POOL_SIZE_GIB="${value}"
            break
        fi
        echo "[Mayastor][ERROR] Enter a positive integer number of Gi." >&2
    done

    log_warn "Current DiskPool API does not support inline size caps in this installer path."
    log_warn "To enforce exact pool size, create a partition of ${MAYASTOR_POOL_SIZE_GIB}Gi and provide its /dev/disk/by-id URI."
    prompt_yes_no "Continue using the full selected disk anyway?" "y" _continue_full_disk
    if ! bool_true "${_continue_full_disk}"; then
        die "Installation canceled. Provide a partition URI via MAYASTOR_DISK_URI for custom-sized pool."
    fi
}

wait_for_diskpool_online() {
    local pool_name="$1"
    local waited=0
    local state status
    while (( waited < 240 )); do
        state="$(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${pool_name}" -o jsonpath='{.status.cr_state}' 2>/dev/null || true)"
        status="$(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${pool_name}" -o jsonpath='{.status.pool_status}' 2>/dev/null || true)"
        if [[ "${state}" == "Created" && "${status}" == "Online" ]]; then
            return
        fi
        sleep 5
        waited=$((waited + 5))
    done
    kubectl describe "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${pool_name}" || true
    die "DiskPool ${pool_name} did not become Online"
}

ensure_diskpool() {
    ensure_diskpool_api

    local existing
    existing="$(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" -o jsonpath='{range .items[*]}{.metadata.name}{"|"}{.spec.node}{"|"}{.status.cr_state}{"|"}{.status.pool_status}{"\n"}{end}' | awk -F'|' -v node="${MAYASTOR_TARGET_NODE}" '$2==node && $3=="Created" && $4=="Online"{print $1; exit}')"
    if [[ -n "${existing}" ]]; then
        log "Reusing existing online DiskPool on ${MAYASTOR_TARGET_NODE}: ${existing}"
        return
    fi

    if [[ -z "${MAYASTOR_POOL_NAME}" ]]; then
        MAYASTOR_POOL_NAME="pool-${MAYASTOR_TARGET_NODE//[^a-zA-Z0-9-]/-}"
    fi

    if kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${MAYASTOR_POOL_NAME}" >/dev/null 2>&1; then
        local state status recover_choice existing_disk_uri wipe_choice
        state="$(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${MAYASTOR_POOL_NAME}" -o jsonpath='{.status.cr_state}' 2>/dev/null || true)"
        status="$(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${MAYASTOR_POOL_NAME}" -o jsonpath='{.status.pool_status}' 2>/dev/null || true)"
        if [[ "${state}" == "Created" && "${status}" == "Online" ]]; then
            log "DiskPool ${MAYASTOR_POOL_NAME} already online"
            return
        fi

        log "DiskPool ${MAYASTOR_POOL_NAME} exists but is not healthy (state=${state}, status=${status})"
        prompt_yes_no "Recover ${MAYASTOR_POOL_NAME} now by deleting and recreating it?" "n" recover_choice
        if ! bool_true "${recover_choice}"; then
            die "DiskPool ${MAYASTOR_POOL_NAME} is unhealthy. Recovery was declined."
        fi

        existing_disk_uri="$(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${MAYASTOR_POOL_NAME}" -o jsonpath='{.spec.disks[0]}' 2>/dev/null || true)"
        if [[ -z "${MAYASTOR_DISK_URI}" && -n "${existing_disk_uri}" ]]; then
            MAYASTOR_DISK_URI="${existing_disk_uri}"
            log "Reusing disk URI from existing DiskPool: ${MAYASTOR_DISK_URI}"
        fi

        if [[ -z "${MAYASTOR_DISK_URI}" ]]; then
            select_disk_uri "${MAYASTOR_TARGET_NODE}"
        fi
        validate_disk_uri "${MAYASTOR_DISK_URI}" || die "Disk URI must be aio:///dev/disk/by-id/..., aio:///dev/disk/by-path/..., or aio:///dev/<whole-disk> (e.g. aio:///dev/sdb)"

        log "Removing DiskPool ${MAYASTOR_POOL_NAME} (release Mayastor and finish terminating state, if any)..."
        kubectl delete "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" "${MAYASTOR_POOL_NAME}" --wait=true --ignore-not-found=true >/dev/null

        prompt_yes_no "Wipe signatures/partition table on ${MAYASTOR_DISK_URI} before recreate? (destructive)" "n" wipe_choice
        if bool_true "${wipe_choice}"; then
            wipe_disk_uri_on_node "${MAYASTOR_TARGET_NODE}" "${MAYASTOR_DISK_URI}"
        fi

        log "Recreating DiskPool ${MAYASTOR_POOL_NAME}..."
    fi

    if [[ -z "${MAYASTOR_DISK_URI}" ]]; then
        select_disk_uri "${MAYASTOR_TARGET_NODE}"
    fi
    validate_disk_uri "${MAYASTOR_DISK_URI}" || die "Disk URI must be aio:///dev/disk/by-id/..., aio:///dev/disk/by-path/..., or aio:///dev/<whole-disk> (e.g. aio:///dev/sdb)"

    log "Creating DiskPool ${MAYASTOR_POOL_NAME} on ${MAYASTOR_TARGET_NODE} using ${MAYASTOR_DISK_URI}"
    cat <<EOF | kubectl apply -f -
apiVersion: ${DISKPOOL_APIVERSION}
kind: DiskPool
metadata:
  name: ${MAYASTOR_POOL_NAME}
  namespace: ${NAMESPACE}
spec:
  node: ${MAYASTOR_TARGET_NODE}
  disks:
    - ${MAYASTOR_DISK_URI}
EOF

    wait_for_diskpool_online "${MAYASTOR_POOL_NAME}"
    log "DiskPool ${MAYASTOR_POOL_NAME} is online"
}

verify_diskpool_ready_for_node() {
    local node="$1"
    local pool_count=0
    local line
    while IFS= read -r line; do
        [[ -n "${line}" ]] || continue
        IFS='|' read -r name spec_node state status <<< "${line}"
        [[ "${spec_node}" == "${node}" ]] || continue
        if [[ "${state}" == "Created" && "${status}" == "Online" ]]; then
            pool_count=$((pool_count + 1))
        fi
    done < <(kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" -o jsonpath='{range .items[*]}{.metadata.name}{"|"}{.spec.node}{"|"}{.status.cr_state}{"|"}{.status.pool_status}{"\n"}{end}')

    if (( pool_count == 0 )); then
        kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" -o wide || true
        die "No online DiskPool found for node ${node}. Check selected disk URI (${MAYASTOR_DISK_URI}) and disk readiness."
    fi
}

ensure_io_engine_ready() {
    local waited=0
    local desired ready
    while (( waited < 300 )); do
        desired="$(kubectl get daemonset mayastor-io-engine -n "${NAMESPACE}" -o jsonpath='{.status.desiredNumberScheduled}' 2>/dev/null || echo 0)"
        ready="$(kubectl get daemonset mayastor-io-engine -n "${NAMESPACE}" -o jsonpath='{.status.numberReady}' 2>/dev/null || echo 0)"
        if [[ "${desired}" =~ ^[0-9]+$ && "${ready}" =~ ^[0-9]+$ ]] && (( desired > 0 )) && (( ready >= desired )); then
            return
        fi
        sleep 5
        waited=$((waited + 5))
    done
    kubectl get daemonset mayastor-io-engine -n "${NAMESPACE}" -o wide || true
    kubectl get pods -n "${NAMESPACE}" -l app=io-engine -o wide || true
    die "mayastor-io-engine daemonset did not reach ready state"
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
[[ -f "${DAEMONSET_FILE}" ]] || die "Missing DaemonSet file: ${DAEMONSET_FILE}"
[[ -f "${STORAGECLASS_FILE}" ]] || die "Missing StorageClass file: ${STORAGECLASS_FILE}"

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    log "Validation successful."
    exit 0
fi

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v helm >/dev/null 2>&1 || die "helm is required"

kubectl get ns "${NAMESPACE}" >/dev/null 2>&1 || kubectl create ns "${NAMESPACE}"
determine_target_node
kubectl apply -f "${DAEMONSET_FILE}" -n "${NAMESPACE}"
wait_for_loader_pod_on_node "${MAYASTOR_TARGET_NODE}"
select_disk_uri "${MAYASTOR_TARGET_NODE}"
configure_diskpool_size_strategy

ensure_node_label "${MAYASTOR_TARGET_NODE}"
ensure_hugepages "${MAYASTOR_TARGET_NODE}"

helm upgrade --install mayastor "${CHART_FILE}" \
  -f "${VALUES_FILE}" \
  -n "${NAMESPACE}" \
  --create-namespace \
  --wait \
  --timeout 15m

kubectl apply -f "${STORAGECLASS_FILE}"

kubectl rollout status deployment/mayastor-agent-core -n "${NAMESPACE}" --timeout=300s || true
kubectl rollout status statefulset/mayastor-etcd -n "${NAMESPACE}" --timeout=300s || true
ensure_io_engine_ready
ensure_diskpool
verify_diskpool_ready_for_node "${MAYASTOR_TARGET_NODE}"

kubectl get "${DISKPOOL_RESOURCE}" -n "${NAMESPACE}" -o wide
log "Installation complete."
