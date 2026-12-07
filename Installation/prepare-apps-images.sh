#!/usr/bin/env bash
set -euo pipefail
# Mirror images for EVERY app catalog component into per-component image.tar (amd64).
#
# The catalog's values.yaml already rewrites images to weaverai-registry.local/<repoPath>:<tag>
# (that is exactly what the pods will request from the bundled Zot registry). So we:
#   1. deployed set  = `helm template <chart> -f values.yaml`  -> the refs pods request (truth).
#   2. registry map  = `helm template <chart>` (chart DEFAULTS, fully-qualified) -> repoPath->host.
#   3. for each deployed ref: strip the bundle-registry prefix to get repoPath:tag, resolve the
#      upstream host from the map (fallback docker.io), skopeo-pull upstream, save tagged as the
#      bundle-registry ref the pod expects.
# Anything not resolvable/pullable -> logged to image-gaps.txt, never silently dropped.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_INSTALL="${SCRIPT_DIR}"
APPS_DIR="${REPO_INSTALL}/apps"
MERGE_PY="${REPO_INSTALL}/merge-docker-archives.py"
# Placeholder token the catalog values.yaml files use for the bundle registry (matched
# when reading refs); REGISTRY is the host the mirrored images are tagged with.
REGISTRY_PLACEHOLDER="weaverai-registry.local"
REGISTRY="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"
GAPS_FILE="${GAPS_FILE:-${REPO_INSTALL}/dist/image-gaps.txt}"
PLATFORM_OS="linux"; PLATFORM_ARCH="amd64"

log()  { echo "[apps-images] $*"; }
die()  { echo "[apps-images][ERROR] $*" >&2; exit 1; }
step() { echo; echo "[apps-images] ===== $* ====="; }

command -v skopeo >/dev/null || die "skopeo required"
command -v helm   >/dev/null || die "helm required"
command -v python3 >/dev/null || die "python3 required"
mkdir -p "$(dirname "${GAPS_FILE}")"; : > "${GAPS_FILE}"

# --- ref parsing helpers -----------------------------------------------------
# echo the registry host of a fully-qualified image ref (docker.io if implicit).
ref_host() {
  local ref="$1"
  local first="${ref%%/*}"
  if [[ "$ref" == */* ]] && [[ "$first" == *.* || "$first" == *:* || "$first" == localhost ]]; then
    echo "$first"
  else
    echo "docker.io"
  fi
}
# echo the repoPath (no host, no tag/digest) of an image ref.
ref_repopath() {
  local ref="$1"
  local first="${ref%%/*}"
  local rest="$ref"
  if [[ "$ref" == */* ]] && [[ "$first" == *.* || "$first" == *:* || "$first" == localhost ]]; then
    rest="${ref#*/}"
  fi
  rest="${rest%@*}"          # strip digest
  echo "${rest%:*}"          # strip tag
}
# echo the tag of an image ref (latest if none).
ref_tag() {
  local ref="${1%@*}"
  local last="${1##*/}"
  if [[ "$last" == *:* ]]; then echo "${ref##*:}"; else echo "latest"; fi
}

template_images() {  # <chart.tgz> [values.yaml] -> resolved image: refs, unique
  local chart="$1" vals="${2:-}"
  [[ -f "$chart" ]] || return 0
  local vflag=(); [[ -n "$vals" && -f "$vals" ]] && vflag=(-f "$vals")
  helm template rel "$chart" "${vflag[@]}" --namespace platform 2>/dev/null \
    | awk '/^[[:space:]]*image:[[:space:]]*/{sub(/^[[:space:]]*image:[[:space:]]*/,"");gsub(/^"|"$/,"");sub(/[[:space:]]+$/,"");if(length)print}' \
    | awk '!seen[$0]++'
}

manifest_images() {  # chartless components: grep image refs from pipeline.yaml/values.yaml
  local dir="$1"
  grep -rhoE '(image|repository):[[:space:]]*[^[:space:]"'"'"']+' \
    "$dir"/pipeline.yaml "$dir"/values.yaml 2>/dev/null \
    | sed -E 's/.*(image|repository):[[:space:]]*//' \
    | tr -d '"'\' \
    | sed -E 's/\\n$//; s/[[:space:]]+$//' \
    | grep -E '[./].*[:/]' | awk '!seen[$0]++' || true
}

raw_registry_refs() {  # <values.yaml> -> already-rewritten ${REGISTRY_PLACEHOLDER}/repo:tag refs, unique
  local vals="$1"      # catches single-line "repo:tag" refs helm template never renders as a
  [[ -f "$vals" ]] || return 0  # container `image:` key (e.g. env-var values, CRD defaults).
  # Requires an inline :tag so we don't half-match a split repository:/tag: pair
  # (those are already covered correctly via template_images).
  grep -ohE "${REGISTRY_PLACEHOLDER//./\\.}/[^\"'[:space:]]+:[^\"'[:space:]/]+" "$vals" 2>/dev/null \
    | awk '!seen[$0]++'
}

mirror_component() {
  local comp_dir="$1"
  local rel="${comp_dir#${APPS_DIR}/}"
  if [[ "${FORCE:-0}" != "1" && -s "${comp_dir}/image.tar" ]]; then
    log "  ${rel}: image.tar exists, skipping (FORCE=1 to re-pull)"; return 0
  fi
  local chart; chart="$(ls "${comp_dir}"/*.tgz 2>/dev/null | head -1 || true)"
  local vals="${comp_dir}/values.yaml"

  # Build repoPath -> upstream host map from chart defaults.
  declare -A HOSTMAP=()
  local d
  if [[ -n "$chart" ]]; then
    while IFS= read -r d; do
      [[ -n "$d" ]] || continue
      HOSTMAP["$(ref_repopath "$d")"]="$(ref_host "$d")"
    done < <(template_images "$chart")
  fi

  # Deployed set = what the pods will actually request.
  local -a deployed=()
  if [[ -n "$chart" ]]; then
    while IFS= read -r d; do [[ -n "$d" ]] && deployed+=("$d"); done < <(template_images "$chart" "$vals")
  else
    while IFS= read -r d; do [[ -n "$d" ]] && deployed+=("$d"); done < <(manifest_images "$comp_dir")
  fi
  while IFS= read -r d; do [[ -n "$d" ]] && deployed+=("$d"); done < <(raw_registry_refs "$vals")
  if [[ "${#deployed[@]}" -eq 0 ]]; then
    echo "GAP ${rel}: no images discovered" >> "${GAPS_FILE}"; log "  ${rel}: no images"; return 0
  fi

  local tmp; tmp="$(mktemp -d)"; local -a tars=(); local n=0 seen=""
  local ref repo tag host upstream dst
  for ref in "${deployed[@]}"; do
    repo="$(ref_repopath "$ref")"; tag="$(ref_tag "$ref")"
    case " $seen " in *" ${repo}:${tag} "*) continue ;; esac
    seen+=" ${repo}:${tag}"
    if [[ "$ref" == ${REGISTRY_PLACEHOLDER}/* ]]; then
      # bundle-registry ref: strip prefix, infer upstream host.
      repo="${ref#${REGISTRY_PLACEHOLDER}/}"; repo="${repo%@*}"; repo="${repo%:*}"
      host="${HOSTMAP[$repo]:-}"
      if [[ -z "$host" ]]; then
        # No exact repoPath match (e.g. a ref only found via raw_registry_refs,
        # never rendered as an `image:` key) — fall back to another image's
        # resolved host under the same registry namespace (org/repo prefix).
        local ns="${repo%%/*}" k
        for k in "${!HOSTMAP[@]}"; do
          if [[ "${k%%/*}" == "$ns" ]]; then host="${HOSTMAP[$k]}"; break; fi
        done
      fi
      host="${host:-docker.io}"
      upstream="${host}/${repo}:${tag}"
      dst="${REGISTRY}/${repo}:${tag}"
    else
      # already an upstream ref (not rewritten) — pull as-is, retag to bundle registry.
      host="$(ref_host "$ref")"; upstream="$ref"
      dst="${REGISTRY}/${repo}:${tag}"
    fi
    log "  ${rel}: ${upstream} -> ${dst}"
    if skopeo copy --override-os "$PLATFORM_OS" --override-arch "$PLATFORM_ARCH" \
        "docker://${upstream}" "docker-archive:${tmp}/${n}.tar:${dst}" 2>>"${GAPS_FILE}.err"; then
      tars+=("${tmp}/${n}.tar"); n=$((n+1))
    else
      echo "GAP ${rel}: pull failed (${upstream}) for pod ref ${dst}" >> "${GAPS_FILE}"
    fi
  done

  if [[ "${#tars[@]}" -eq 0 ]]; then rm -rf "$tmp"; log "  ${rel}: nothing mirrored"; return 0; fi
  if [[ "${#tars[@]}" -eq 1 ]]; then cp "${tars[0]}" "${comp_dir}/image.tar";
  else python3 "$MERGE_PY" "${tars[@]}" "${comp_dir}/image.tar"; fi
  rm -rf "$tmp"; log "  ${rel}: wrote image.tar ($(du -sh "${comp_dir}/image.tar" | cut -f1))"
}

main() {
  local only=("$@")
  local -a comps=()
  if [[ "${#only[@]}" -gt 0 ]]; then
    for r in "${only[@]}"; do comps+=("${APPS_DIR}/${r}"); done
  else
    while IFS= read -r d; do comps+=("$d"); done < <(find "${APPS_DIR}" -mindepth 2 -maxdepth 2 -type d ! -path '*/_shared/*' | sort)
  fi
  local c
  for c in "${comps[@]}"; do step "${c#${APPS_DIR}/}"; mirror_component "$c"; done
  echo; log "Gaps (review before shipping):"; cat "${GAPS_FILE}" || true
}

# Run only when executed directly (sourcing exposes the functions for tests).
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  main "$@"
fi
