#!/usr/bin/env bash
# ca-trust.sh — OS-aware system CA trust. Source me; do not exec.
#
# Debian/Ubuntu: anchors in /usr/local/share/ca-certificates, refresh via update-ca-certificates.
# RHEL/Rocky/Alma/Oracle/Fedora: anchors in /etc/pki/ca-trust/source/anchors, refresh via update-ca-trust.
#
# Exposes:
#   weaverai_ca_anchor_path             -> echoes the canonical CA path for this OS
#   weaverai_install_system_ca <src>    -> installs <src> into the anchor dir, refreshes trust,
#                                          echoes the final anchor path. Never aborts the caller
#                                          (returns non-zero on hard failure but still echoes path).

# Echo the canonical path hosts.toml / docker certs.d should reference on this OS.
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
            # Unknown distro: probe for the tooling, prefer whatever is present.
            if command -v update-ca-trust >/dev/null 2>&1; then
                echo "/etc/pki/ca-trust/source/anchors/weaverai-ca.crt"
            else
                echo "/usr/local/share/ca-certificates/weaverai-ca.crt"
            fi ;;
    esac
}

# Install <src> cert into the OS anchor dir and refresh the system trust store.
# Echoes the final anchor path; returns non-zero only if <src> is missing.
weaverai_install_system_ca() {
    local src="$1"
    local dest
    dest="$(weaverai_ca_anchor_path)"

    if [[ ! -f "${src}" ]]; then
        echo "${dest}"
        return 1
    fi

    mkdir -p "$(dirname "${dest}")"
    cp -a "${src}" "${dest}"

    case "${dest}" in
        /etc/pki/ca-trust/*)
            if command -v update-ca-trust >/dev/null 2>&1; then
                update-ca-trust extract >/dev/null 2>&1 || update-ca-trust >/dev/null 2>&1 || true
            fi ;;
        *)
            if command -v update-ca-certificates >/dev/null 2>&1; then
                update-ca-certificates >/dev/null 2>&1 || true
            fi ;;
    esac

    # SELinux (RHEL): give the anchor its proper label so containerd/openssl can read it.
    command -v restorecon >/dev/null 2>&1 && restorecon "${dest}" >/dev/null 2>&1 || true

    echo "${dest}"
}
