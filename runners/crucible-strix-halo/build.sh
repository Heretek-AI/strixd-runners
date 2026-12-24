#!/usr/bin/env bash
# Build the crucible-strix-halo Runner for AMD Strix Halo (gfx1151):
#   * OCI image  ghcr.io/heretek-ai/strixd-runner-crucible-strix-halo:<tag>
#                from runners/crucible-strix-halo/Dockerfile, layering on the
#                strixd-rocm-nightly-gfx1151 base (rocm-gfx1151 only)
#   * .deb/.rpm  via nfpm (package name strixd-runner-crucible-strix-halo,
#                installed under /opt/strixd/runners/crucible-strix-halo/bin
#                plus its dlopen'd plugins under lib/crucible/)
# The packages depend on strixd-rocm-nightly-gfx1151 (the HIP Engine
# plugins run against the ROCm nightly base).
# See docs/NOTES.md for the verified upstream CMake/Rust flags and the
# nfpm env-expansion gotcha that is why an effective nfpm config is
# rendered before packaging.
#
# Environment:
#   UPSTREAM_REF         crucible-strix-halo branch/tag to build (default: HEAD)
#   RUNNER_VERSION       Runner version override (see --help for rules)
#   ROCM_ARCH            target arch for the resolver (default: gfx1151)
#   ROCM_VERSION         ROCm version for the base image tag override
#   ROCM_IMAGE           full ROCm base image override
#   RESOLVE_ROCM_SCRIPT  resolver path (default: <repo>/scripts/resolve-rocm-nightly.sh)
#   BASE_IMAGE           OCI base image override
#   IMAGE                OCI repository (default: ghcr.io/heretek-ai/strixd-runner-crucible-strix-halo)
#   IMAGE_TAG            OCI tag (default: <sanitized-version>-rocm-gfx1151)
#   CONTAINER_ENGINE     docker or podman (default: auto-detect)
#   NFPM_BIN             nfpm binary (default: nfpm)
#   NFPM_CONFIG          nfpm template (default: runners/crucible-strix-halo/nfpm.yaml)
#   OUTPUT_DIR           package output dir (default: <repo>/dist)
#   CRUCIBLE_BIN_DIR     prebuilt tree root to package (--skip-oci only)
#   PUSH=1               push the OCI tag (same as --push)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DOCKERFILE_DIR="$SCRIPT_DIR"
NFPM_CONFIG="${NFPM_CONFIG:-$SCRIPT_DIR/nfpm.yaml}"
RESOLVE_ROCM_SCRIPT="${RESOLVE_ROCM_SCRIPT:-$REPO_ROOT/scripts/resolve-rocm-nightly.sh}"
OUTPUT_DIR="${OUTPUT_DIR:-$REPO_ROOT/dist}"
IMAGE="${IMAGE:-ghcr.io/heretek-ai/strixd-runner-crucible-strix-halo}"
NFPM_BIN="${NFPM_BIN:-nfpm}"
CONFIGURATION="rocm-gfx1151"
UPSTREAM_REF="${UPSTREAM_REF:-}"
ROCM_ARCH="${ROCM_ARCH:-gfx1151}"
ROCM_VERSION="${ROCM_VERSION:-}"
PIN_ROCM_VERSION="${PIN_ROCM_VERSION-__DEFAULT__}"
_pin_explicit=false
[ "$PIN_ROCM_VERSION" != "__DEFAULT__" ] && _pin_explicit=true
UPSTREAM_REPO="${UPSTREAM_REPO:-jaedync/crucible-strix-halo}"
UPSTREAM_COMMIT="${UPSTREAM_COMMIT:-}"
ROCM_IMAGE="${ROCM_IMAGE:-}"
BASE_IMAGE="${BASE_IMAGE:-}"
CRUCIBLE_BIN_DIR="${CRUCIBLE_BIN_DIR:-}"
IMAGE_TAG="${IMAGE_TAG:-}"
RUNNER_VERSION="${RUNNER_VERSION:-}"
runner_version_explicit=false
[ -n "$RUNNER_VERSION" ] && runner_version_explicit=true

push=false
skip_oci=false
skip_packages=false
[ "${PUSH:-0}" = "1" ] && push=true

usage() {
  cat <<'EOF'
Usage: build.sh [options]

Builds the crucible-strix-halo Runner OCI image and .deb/.rpm packages
(via nfpm) for the rocm-gfx1151 configuration (HIP, layered on the
ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151 base). After an OCI build
the image is smoke-checked in a container (ELF + ldd + crucible --help
+ crucible --version) and /opt/strixd/runners/crucible-strix-halo/bin/
plus /opt/strixd/runners/crucible-strix-halo/lib/crucible/ are copied out
for packaging. The packaged tree holds the crucible binary (the Rust
server front-end) plus the six HIP Engine plugins it dlopen's at
runtime (lib/crucible/libcrucible_{qwen4,flashnext,glm5next,inkling2,
deepseekv41,nemochonk}.so).

Options:
  --upstream-ref <ref>    crucible-strix-halo branch/tag to build (default: HEAD)
  --runner-version <v>    Runner version (see version rules below)
  --rocm-version <v>      ROCm version selecting the base image tag
                          (OCI builds only)
  --rocm-image <ref>      full ROCm base image (OCI builds only)
  --bin-dir <dir>         prebuilt tree root holding bin/crucible plus
                          lib/crucible/*.so (--skip-oci packaging path)
  --output-dir <dir>      Package output directory (default: dist/);
                          packages land in <dir>/rocm-gfx1151/
  --image <ref>           OCI repository (default: ghcr.io/heretek-ai/strixd-runner-crucible-strix-halo)
  --tag <tag>             OCI tag (default: <sanitized-version>-rocm-gfx1151)
  --push                  Push the OCI tag to the registry (requires prior login)
  --skip-oci              Skip the OCI build; smoke-check and package the
                          tree from --bin-dir / CRUCIBLE_BIN_DIR instead
  --skip-packages         Skip .deb/.rpm packaging (OCI build only)
  --upstream-commit <sha> Full 40-hex commit to build (default: resolve
                          UPSTREAM_REF via the GitHub API; API-only ref)
  --pin-rocm-version <v>  ROCm version pinned in package dependencies
                          (default: resolved ROCM_VERSION; empty disables)
  -h, --help              Show this help

Version rules: RUNNER_VERSION (env or --runner-version) wins as-is. If
only UPSTREAM_REF is set and it looks like a version/tag (optional
leading v followed by a digit), the version derives from the ref with
the leading v stripped. Otherwise the version defaults to 0.1.0. A
leading v is also stripped when followed by a digit. Characters
outside [A-Za-z0-9.+~-] are mapped to '-'; the result must start with a
digit and contain no '..', whitespace, '/' or '\', else it is rejected.
OCI tags additionally map '+'/'~' and other invalid characters to '-'
(max 128 chars).

Environment: UPSTREAM_REF, RUNNER_VERSION, ROCM_ARCH,
ROCM_VERSION, ROCM_IMAGE, RESOLVE_ROCM_SCRIPT, BASE_IMAGE, IMAGE,
IMAGE_TAG, CONTAINER_ENGINE, NFPM_BIN, NFPM_CONFIG, OUTPUT_DIR,
CRUCIBLE_BIN_DIR, PIN_ROCM_VERSION, UPSTREAM_REPO, UPSTREAM_COMMIT,
GITHUB_API_BASE, PUSH=1.
EOF
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}
log() { printf '%s\n' "$*"; }
# Push with bounded retries: GHCR intermittently returns
# "unknown blob" mid-push (nightly 51538760187, crucible leg,
# after a ~65 min compile); a failed push must not discard the
# built image. 3 attempts, 10s/20s backoff.
push_image() {
  local attempt=1
  while true; do
    if "$ENGINE" push "$1"; then
      return 0
    fi
    if [ "$attempt" -ge 3 ]; then
      die "push failed after 3 attempts: $1"
    fi
    log "push attempt $attempt failed for $1; retrying in $((attempt * 10))s ..."
    sleep $((attempt * 10))
    attempt=$((attempt + 1))
  done
}


while [ "$#" -gt 0 ]; do
  case "$1" in
  --upstream-ref)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --upstream-ref needs a value" >&2; exit 2
    }
    UPSTREAM_REF="$2"
    shift 2
    ;;
  --upstream-ref=*)
    UPSTREAM_REF="${1#--upstream-ref=}"
    shift
    ;;
  --runner-version)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --runner-version needs a value" >&2; exit 2
    }
    RUNNER_VERSION="$2"
    runner_version_explicit=true
    shift 2
    ;;
  --runner-version=*)
    RUNNER_VERSION="${1#--runner-version=}"
    runner_version_explicit=true
    shift
    ;;
  --rocm-version)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --rocm-version needs a value" >&2; exit 2
    }
    ROCM_VERSION="$2"
    shift 2
    ;;
  --rocm-version=*)
    ROCM_VERSION="${1#--rocm-version=}"
    shift
    ;;
  --rocm-image)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --rocm-image needs a value" >&2; exit 2
    }
    ROCM_IMAGE="$2"
    shift 2
    ;;
  --rocm-image=*)
    ROCM_IMAGE="${1#--rocm-image=}"
    shift
    ;;
  --bin-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --bin-dir needs a value" >&2; exit 2
    }
    CRUCIBLE_BIN_DIR="$2"
    shift 2
    ;;
  --bin-dir=*)
    CRUCIBLE_BIN_DIR="${1#--bin-dir=}"
    shift
    ;;
  --upstream-commit)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --upstream-commit needs a value" >&2; exit 2
    }
    UPSTREAM_COMMIT="$2"
    shift 2
    ;;
  --upstream-commit=*)
    UPSTREAM_COMMIT="${1#--upstream-commit=}"
    shift
    ;;
  --pin-rocm-version)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --pin-rocm-version needs a value" >&2; exit 2
    }
    PIN_ROCM_VERSION="$2"
    _pin_explicit=true
    shift 2
    ;;
  --pin-rocm-version=*)
    PIN_ROCM_VERSION="${1#--pin-rocm-version=}"
    _pin_explicit=true
    shift
    ;;
  --output-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --output-dir needs a value" >&2; exit 2
    }
    OUTPUT_DIR="$2"
    shift 2
    ;;
  --output-dir=*)
    OUTPUT_DIR="${1#--output-dir=}"
    shift
    ;;
  --image)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --image needs a value" >&2; exit 2
    }
    IMAGE="$2"
    shift 2
    ;;
  --image=*)
    IMAGE="${1#--image=}"
    shift
    ;;
  --tag)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --tag needs a value" >&2; exit 2
    }
    IMAGE_TAG="$2"
    shift 2
    ;;
  --tag=*)
    IMAGE_TAG="${1#--tag=}"
    shift
    ;;
  --push)
    push=true
    shift
    ;;
  --skip-oci)
    skip_oci=true
    shift
    ;;
  --skip-packages)
    skip_packages=true
    shift
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    echo "ERROR: unknown argument: $1" >&2
    usage >&2
    exit 2
    ;;
  esac
done

command -v jq >/dev/null 2>&1 || die "jq is required but not found in PATH"
command -v python3 >/dev/null 2>&1 || die "python3 is required but not found in PATH"
[ -f "$NFPM_CONFIG" ] || die "nfpm config not found: $NFPM_CONFIG"
[ -f "$DOCKERFILE_DIR/Dockerfile" ] || die "Dockerfile not found in: $DOCKERFILE_DIR"
if [ "$skip_oci" = true ] && [ "$skip_packages" = true ]; then
  die "--skip-oci and --skip-packages together leave nothing to do"
fi
if [ "$push" = true ] && [ "$skip_oci" = true ]; then
  die "--push requires the OCI build (remove --skip-oci)"
fi

case "$CONFIGURATION" in
rocm-gfx1151) ;;
*) die "unknown configuration: $CONFIGURATION (expected rocm-gfx1151)" ;;
esac

if [ -n "$UPSTREAM_REF" ]; then
  [[ "$UPSTREAM_REF" =~ ^[A-Za-z0-9][A-Za-z0-9._/+~-]*$ ]] || die "invalid UPSTREAM_REF: $UPSTREAM_REF"
  case "$UPSTREAM_REF" in
  *..*) die "invalid UPSTREAM_REF: $UPSTREAM_REF" ;;
  *) ;;
  esac
fi

# --- Runner version derivation + sanitization ---
# Explicit RUNNER_VERSION (env or flag) wins as-is. Otherwise a
# version-like UPSTREAM_REF (optional leading v + digit) derives the
# version with the leading v stripped. Otherwise default to 0.1.0
# (the nfpm template default). A leading v is stripped only when
# followed by a digit; characters outside [A-Za-z0-9.+~-] map to '-';
# the result must start with a digit and contain no '..'.
sanitize_runner_version() {
  local raw="$1" candidate="$1" sanitized
  if [[ "$raw" =~ [[:space:]/\\] ]]; then
    die "invalid RUNNER_VERSION: $raw"
  fi
  if [[ "$candidate" =~ ^v[0-9] ]]; then
    candidate="${candidate#v}"
  fi
  sanitized="$(printf '%s' "$candidate" | sed -E 's/[^A-Za-z0-9.+~-]+/-/g')"
  [[ "$sanitized" =~ ^[0-9][A-Za-z0-9.+~-]*$ ]] || die "invalid RUNNER_VERSION: $raw (sanitized: $sanitized)"
  case "$sanitized" in
  *..*) die "invalid RUNNER_VERSION: $raw (sanitized: $sanitized)" ;;
  *) ;;
  esac
  printf '%s' "$sanitized"
}

if [ "$runner_version_explicit" = true ]; then
  version_candidate="$RUNNER_VERSION"
elif [[ "$UPSTREAM_REF" =~ ^v?[0-9] ]]; then
  version_candidate="$UPSTREAM_REF"
else
  version_candidate="0.1.0"
fi
RUNNER_VERSION="$(sanitize_runner_version "$version_candidate")"

if [ -n "$ROCM_VERSION" ]; then
  [[ "$ROCM_VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._+~-]*$ ]] || die "invalid ROCM_VERSION: $ROCM_VERSION"
  case "$ROCM_VERSION" in
  *..* | *"-tests-"*) die "invalid ROCM_VERSION: $ROCM_VERSION" ;;
  *) ;;
  esac
fi

# --- ROCm pin version (package dependency constraint) ---
# The native packages pin the ROCm nightly they were built against
# (deb: (>= v); rpm: >= v). Default: the resolved ROCM_VERSION
# (env/flag, else via the resolver -- see packaging below). An
# explicit --pin-rocm-version= (empty) disables the pin.
if [ "$_pin_explicit" = false ]; then
  PIN_ROCM_VERSION="$ROCM_VERSION"
fi
if [ -n "$PIN_ROCM_VERSION" ]; then
  [[ "$PIN_ROCM_VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._+~-]*$ ]] || die "invalid PIN_ROCM_VERSION: $PIN_ROCM_VERSION"
  case "$PIN_ROCM_VERSION" in
  *..* | *"-tests-"*) die "invalid PIN_ROCM_VERSION: $PIN_ROCM_VERSION" ;;
  *) ;;
  esac
fi

# --- Upstream commit (Docker layer cache input) ---
# Resolved in the OCI path below (API-only ref; timeout-wrapped,
# exit status preserved). Validated here when explicitly given.
if [ -n "$UPSTREAM_COMMIT" ]; then
  [[ "$UPSTREAM_COMMIT" =~ ^[0-9a-f]{40}$ ]] || die "invalid UPSTREAM_COMMIT: $UPSTREAM_COMMIT (expected 40 lowercase hex chars)"
fi

# --- OCI tag ---
if [ -z "$IMAGE_TAG" ]; then
  # OCI tags allow only [A-Za-z0-9_][A-Za-z0-9._-]{0,127}; map +/~ to -.
  # The default tag carries the configuration suffix so builds never
  # share a tag with another Engine's Runner of the same version.
  bare_tag="$(printf '%s' "$RUNNER_VERSION" | sed -E 's/[^A-Za-z0-9._-]+/-/g')"
  IMAGE_TAG="$(printf '%s-rocm-gfx1151' "$bare_tag")"
fi
if [ "$skip_oci" = false ]; then
  [[ "$IMAGE_TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$ ]] || die "invalid OCI IMAGE_TAG: $IMAGE_TAG"
fi

log "Configuration:  $CONFIGURATION"
log "Runner version: $RUNNER_VERSION"
log "Upstream ref:   ${UPSTREAM_REF:-<default branch HEAD>}"
log "OCI image:      $IMAGE:$IMAGE_TAG"

workdir="$(mktemp -d)"
container_id=""
ENGINE=""
cleanup() {
  if [ -n "$container_id" ] && [ -n "$ENGINE" ]; then
    "$ENGINE" rm -f "$container_id" >/dev/null 2>&1 || true
  fi
  rm -rf "$workdir"
}
trap cleanup EXIT

# Absolute output dir (nfpm wants an existing directory for -t).
mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"

# --- Local smoke checks (ELF + ldd [+ exec]) for a host binary ---
# crucible supports `crucible --help` and `crucible --version` (both
# print and exit 0 in the Rust dispatcher before any model/GPU work;
# verified R5). The HIP Engine plugins it dlopen's at runtime
# (lib/crucible/libcrucible_*.so, found via <exe_dir>/../lib/crucible/)
# get the same ELF/ldd checks (no exec: a plugin is a shared library,
# not a runnable front-end).
CRUCIBLE_PLUGINS=(
  libcrucible_qwen4.so
  libcrucible_flashnext.so
  libcrucible_glm5next.so
  libcrucible_inkling2.so
  libcrucible_deepseekv41.so
  libcrucible_nemochonk.so
)

check_elf_ldd() {
  local bin="$1" file_out ldd_out label
  label="$(basename -- "$bin")"
  [ -x "$bin" ] || die "$label is not executable: $bin"
  file_out="$(file "$bin")"
  case "$file_out" in
  *ELF*) log "ELF check: $file_out" ;;
  *) die "not an ELF executable: $bin ($file_out)" ;;
  esac
  if ldd_out="$(timeout 30 ldd "$bin" 2>&1)"; then
    case "$ldd_out" in
    *"not found"*) die "ldd reports missing libraries for $bin" ;;
    *)
      log "ldd output ($label):"
      printf '%s\n' "$ldd_out"
      ;;
    esac
  else
    case "$ldd_out" in
    *"not a dynamic executable"*) log "ldd: $ldd_out" ;;
    *) die "ldd failed for $bin: $ldd_out" ;;
    esac
  fi
}

smoke_check_local() {
  local dir="$1" help_out version_out plugin plugin_path
  command -v file >/dev/null 2>&1 || die "file is required but not found in PATH"
  command -v ldd >/dev/null 2>&1 || die "ldd is required but not found in PATH"
  command -v timeout >/dev/null 2>&1 || die "timeout is required but not found in PATH"
  [ -e "$dir/crucible" ] || die "crucible binary is required next to the tree: $dir/crucible"
  check_elf_ldd "$dir/crucible"
  if ! help_out="$(timeout 30 "$dir/crucible" --help 2>&1)"; then
    die "crucible --help failed: $dir/crucible ($help_out)"
  fi
  log "crucible --help output:"
  printf '%s\n' "$help_out"
  if ! version_out="$(timeout 30 "$dir/crucible" --version 2>&1)"; then
    die "crucible --version failed: $dir/crucible ($version_out)"
  fi
  log "crucible --version output:"
  printf '%s\n' "$version_out"
  # crucible dlopen's its per-family HIP Engine plugins at serving
  # time (plugin_link.rs find_plugin: <exe_dir>/../lib/crucible/
  # first), so every shipped plugin is part of the required input
  # tree (matching the OCI path's staged-tree check): each must
  # exist and pass the same ELF/ldd checks (no exec flag run).
  for plugin in "${CRUCIBLE_PLUGINS[@]}"; do
    plugin_path="$dir/../lib/crucible/$plugin"
    [ -e "$plugin_path" ] || die "$plugin sibling module is required next to crucible (the binary dlopen's lib/crucible/$plugin): $plugin_path"
    check_elf_ldd "$plugin_path"
  done
}

# --- OCI build (and staging the bin tree for packaging) ---
# Per-run staging dir avoids races when two invocations overlap.
staging_bin="$workdir/crucible-strix-halo/bin"

if [ "$skip_oci" = false ]; then
  if [ -n "${CONTAINER_ENGINE:-}" ]; then
    ENGINE="$CONTAINER_ENGINE"
  elif command -v docker >/dev/null 2>&1; then
    ENGINE=docker
  elif command -v podman >/dev/null 2>&1; then
    ENGINE=podman
  else
    die "no container engine found (need docker or podman, or set CONTAINER_ENGINE)"
  fi
  command -v "$ENGINE" >/dev/null 2>&1 || die "container engine not found: $ENGINE"
  "$ENGINE" info >/dev/null 2>&1 || die "container engine is not running: $ENGINE"

  # Resolve the base image fully in build.sh (the Dockerfile takes one
  # BASE_IMAGE): rocm-gfx1151 layers on the ROCm nightly base.
  if [ -n "$ROCM_IMAGE" ]; then
    resolved_base_image="$ROCM_IMAGE"
  elif [ -n "$BASE_IMAGE" ]; then
    resolved_base_image="$BASE_IMAGE"
  else
    if [ -z "$ROCM_VERSION" ]; then
      command -v timeout >/dev/null 2>&1 || die "timeout is required but not found in PATH"
      [ -x "$RESOLVE_ROCM_SCRIPT" ] || die "resolver not executable: $RESOLVE_ROCM_SCRIPT"
      if ! rocm_json="$(timeout 120 "$RESOLVE_ROCM_SCRIPT" "$ROCM_ARCH")"; then
        die "ROCm nightly resolver failed: $RESOLVE_ROCM_SCRIPT $ROCM_ARCH"
      fi
      if ! ROCM_VERSION="$(printf '%s' "$rocm_json" | jq -r '.version // empty')"; then
        die "could not parse ROCm version from resolver output"
      fi
      [ -n "$ROCM_VERSION" ] || die "could not determine ROCM_VERSION from resolver output"
      [[ "$ROCM_VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._+~-]*$ ]] || die "invalid ROCM_VERSION: $ROCM_VERSION"
      case "$ROCM_VERSION" in
      *..* | *"-tests-"*) die "invalid ROCM_VERSION: $ROCM_VERSION" ;;
      *) ;;
      esac
    fi
    # OCI tags allow only [A-Za-z0-9_][A-Za-z0-9._-]{0,127}; map +/~ to -.
    rocm_tag="$(printf '%s' "$ROCM_VERSION" | sed -E 's/[^A-Za-z0-9._-]+/-/g' | cut -c1-128)"
    resolved_base_image="ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:$rocm_tag"
  fi
  log "Base image:     $resolved_base_image"

  # Pin version follows the resolved ROCm version when defaulted.
  if [ "$_pin_explicit" = false ]; then
    PIN_ROCM_VERSION="$ROCM_VERSION"
  fi
  if [ -n "$PIN_ROCM_VERSION" ]; then
    log "ROCm pin:       $PIN_ROCM_VERSION"
  else
    log "ROCm pin:       <disabled>"
  fi

  # Resolve the upstream commit (cache input for the clone layer).
  # API-only ref: resolves UPSTREAM_REF or the default-branch HEAD;
  # empty ref = HEAD. The resolved SHA is passed as a build arg so
  # Docker invalidates the source layer exactly when it changes.
  if [ "$skip_packages" = false ] || [ "$skip_oci" = false ]; then
    command -v curl >/dev/null 2>&1 || die "curl is required to resolve UPSTREAM_COMMIT"
    command -v timeout >/dev/null 2>&1 || die "timeout is required but not found in PATH"
    api_base="$(printf '%s' "${GITHUB_API_BASE:-https://api.github.com}" | sed 's:/*$::')"
    resolve_ref="${UPSTREAM_REF:-HEAD}"
    api_url="$api_base/repos/$UPSTREAM_REPO/commits/$resolve_ref"
    log "Resolving upstream commit: $UPSTREAM_REPO@$resolve_ref"
    # Optional bearer auth: unauthenticated calls share the
    # caller IP's rate budget and 403 under CI parallelism
    # (observed on the 2026-12-23 nightly). CI passes GH_TOKEN.
    # The header goes through a curl config file on fd 3 (never
    # argv, where /proc cmdline would expose the token locally).
    auth_args=()
    api_token="${GITHUB_TOKEN:-${GH_TOKEN:-}}"
    if [ -n "$api_token" ]; then
      auth_args=(--config /dev/fd/3)
      exec 3<<<"header = \"Authorization: Bearer $api_token\""
    fi
    if ! commit_resp="$(timeout 30 curl --proto '=https' --proto-redir '=https' --max-time 30 -fsSL -H 'Accept: application/vnd.github+json' "${auth_args[@]}" "$api_url")"; then
      die "could not resolve upstream commit for $UPSTREAM_REPO@$resolve_ref ($api_url)"
    fi
    if [ -n "$api_token" ]; then
      exec 3<&-
    fi
    resolved_commit="$(printf '%s' "$commit_resp" | jq -r '.sha // empty')"
    [ -n "$resolved_commit" ] || die "could not parse upstream commit SHA from API response"
    [[ "$resolved_commit" =~ ^[0-9a-f]{40}$ ]] || die "invalid upstream commit SHA: $resolved_commit"
    if [ -n "$UPSTREAM_COMMIT" ] && [ "$UPSTREAM_COMMIT" != "$resolved_commit" ]; then
      die "UPSTREAM_COMMIT ($UPSTREAM_COMMIT) does not match resolved $UPSTREAM_REPO@$resolve_ref ($resolved_commit)"
    fi
    UPSTREAM_COMMIT="$resolved_commit"
    log "Upstream commit: $UPSTREAM_COMMIT"
  fi

  build_args=(
    --build-arg "BASE_IMAGE=$resolved_base_image"
    --build-arg "UPSTREAM_REF=$UPSTREAM_REF"
    --build-arg "RUNNER_VERSION=$RUNNER_VERSION"
    --build-arg "UPSTREAM_COMMIT=$UPSTREAM_COMMIT"
  )

  log "Building OCI image with $ENGINE ..."
  "$ENGINE" build "${build_args[@]}" \
    -t "$IMAGE:$IMAGE_TAG" \
    "$DOCKERFILE_DIR"

  log "Smoke-checking $IMAGE:$IMAGE_TAG in a container ..."
  "$ENGINE" run --rm --entrypoint sh "$IMAGE:$IMAGE_TAG" -c \
    'file /opt/strixd/runners/crucible-strix-halo/bin/crucible | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/bin/crucible 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/bin/crucible 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/bin/crucible 2>&1 | grep -q "not found" && file /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_qwen4.so | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_qwen4.so 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_qwen4.so 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_qwen4.so 2>&1 | grep -q "not found" && file /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_flashnext.so | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_flashnext.so 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_flashnext.so 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_flashnext.so 2>&1 | grep -q "not found" && file /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_glm5next.so | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_glm5next.so 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_glm5next.so 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_glm5next.so 2>&1 | grep -q "not found" && file /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_inkling2.so | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_inkling2.so 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_inkling2.so 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_inkling2.so 2>&1 | grep -q "not found" && file /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_deepseekv41.so | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_deepseekv41.so 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_deepseekv41.so 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_deepseekv41.so 2>&1 | grep -q "not found" && file /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_nemochonk.so | grep -q ELF && { ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_nemochonk.so 2>&1 || ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_nemochonk.so 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_nemochonk.so 2>&1 | grep -q "not found" && timeout 30 /opt/strixd/runners/crucible-strix-halo/bin/crucible --help >/dev/null && timeout 30 /opt/strixd/runners/crucible-strix-halo/bin/crucible --version >/dev/null'

  if [ "$push" = true ]; then
    log "Pushing $IMAGE:$IMAGE_TAG ..."
    push_image "$IMAGE:$IMAGE_TAG"
  fi

  if [ "$skip_packages" = false ]; then
    mkdir -p "$staging_bin" "$staging_bin/../lib/crucible"
    container_id="$("$ENGINE" create "$IMAGE:$IMAGE_TAG")"
    log "Copying /opt/strixd/runners/crucible-strix-halo/bin/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/crucible-strix-halo/bin/." "$staging_bin/"
    log "Copying /opt/strixd/runners/crucible-strix-halo/lib/crucible/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/crucible-strix-halo/lib/crucible/." "$staging_bin/../lib/crucible/"
    "$ENGINE" rm -f "$container_id" >/dev/null
    container_id=""
    [ -x "$staging_bin/crucible" ] || die "staged crucible is missing or not executable: $staging_bin/crucible"
    for plugin in "${CRUCIBLE_PLUGINS[@]}"; do
      [ -e "$staging_bin/../lib/crucible/$plugin" ] || die "staged $plugin is missing: $staging_bin/../lib/crucible/$plugin"
    done
  fi
else
  # No OCI build: smoke-check and package a supplied prebuilt tree.
  [ -n "$CRUCIBLE_BIN_DIR" ] || die "--skip-oci requires --bin-dir or CRUCIBLE_BIN_DIR (the engine root: bin/crucible plus lib/crucible/*.so)"
  [ -d "$CRUCIBLE_BIN_DIR" ] || die "CRUCIBLE_BIN_DIR is not a directory: $CRUCIBLE_BIN_DIR"
  staging_bin="$(cd -- "$CRUCIBLE_BIN_DIR" && pwd)/bin"
  log "Packaging supplied bin dir: $staging_bin"
  smoke_check_local "$staging_bin"
fi

# --- .deb/.rpm via nfpm ---
if [ "$skip_packages" = false ]; then
  command -v "$NFPM_BIN" >/dev/null 2>&1 || die "nfpm not found (NFPM_BIN=$NFPM_BIN); install nfpm to package"

  rendered_config="$workdir/nfpm.yaml"
  # nfpm does not expand ${VAR:-default} syntax and expands nothing in
  # contents.src/dst (docs/NOTES.md). Render the effective config with
  # the concrete version + YAML-quoted staging path, replacing the
  # whole src scalar. The rocm-gfx1151 Runner must keep the ROCm base
  # dependency.
  python3 - "$NFPM_CONFIG" "$rendered_config" "$RUNNER_VERSION" "$staging_bin" "$PIN_ROCM_VERSION" <<'PY'
import json
import pathlib
import re
import sys

src_path, out_path, version, staging, pin_rocm_version = sys.argv[1:6]
text = pathlib.Path(src_path).read_text()
text = text.replace("${RUNNER_VERSION:-0.1.0}", version)
text = text.replace("${RUNNER_VERSION}", version)
text = text.replace("$RUNNER_VERSION", version)
quoted_staging = json.dumps(staging.rstrip("/") + "/")
quoted_staging_plain = json.dumps(staging.rstrip("/"))
_staging_root = staging.rstrip("/")
if _staging_root.endswith("/bin"):
    _staging_root = _staging_root[:-4]
quoted_lib = json.dumps(_staging_root + "/lib/crucible/")
quoted_lib_plain = json.dumps(_staging_root + "/lib/crucible")
text, n1 = re.subn(r"""(?:"\./build/crucible-strix-halo/bin/"|'\./build/crucible-strix-halo/bin/'|\./build/crucible-strix-halo/bin/)""", lambda _m: quoted_staging, text)
text, n2 = re.subn(r"""(?:"\./build/crucible-strix-halo/bin"|'\./build/crucible-strix-halo/bin'|\./build/crucible-strix-halo/bin)""", lambda _m: quoted_staging_plain, text)
text, n3 = re.subn(r"""(?:"\./build/crucible-strix-halo/lib/crucible/"|'\./build/crucible-strix-halo/lib/crucible/'|\./build/crucible-strix-halo/lib/crucible/)""", lambda _m: quoted_lib, text)
text, n4 = re.subn(r"""(?:"\./build/crucible-strix-halo/lib/crucible"|'\./build/crucible-strix-halo/lib/crucible'|\./build/crucible-strix-halo/lib/crucible)(?=$|\s|,)""", lambda _m: quoted_lib_plain, text)
if n1 + n2 == 0 or n3 + n4 == 0:
    sys.stderr.write("ERROR: staging path placeholder ./build/crucible-strix-halo/bin or ./build/crucible-strix-halo/lib/crucible not found in nfpm config\n")
    sys.exit(1)
# Per-packager deps (verified with nfpm 2.49.2: overrides.depends
# replaces the base depends list): build each packager's list from the
# template's base depends and any existing overrides.depends, then add
# the required runtime deps. No extra runtime deps are declared for
# crucible-strix-halo: upstream links no Vulkan/OpenMP/hipblas/rocblas
# (verified in docs/NOTES.md, R5) and the Rust binary links its image
# codecs statically (CRUCIBLE_STATIC_CODECS=1) -- the HIP runtime
# libraries come from the ROCm nightly base package, pulled in by the
# base depends entry. An
# existing overrides mapping is merged in place (unrelated packager
# settings preserved, no duplicate top-level keys); one is created
# only when absent.
def _strip_props(raw):
    # Drop leading YAML anchor/tag property tokens (&anchor, !tag).
    toks = raw.strip().split()
    k = 0
    while k < len(toks) and (toks[k].startswith("&") or toks[k].startswith("!")):
        k += 1
    return " ".join(toks[k:])


def _indent_of(line):
    return len(line) - len(line.lstrip(" "))


def _top_key_range(lines, name):
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^" + re.escape(name) + r"\s*:($|\s)", ln):
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r"^[A-Za-z0-9_-]+\s*:($|\s)", lines[j]):
            end = j
            break
    return start, end


def _split_flow_items(inner):
    # Split a flow sequence on top-level commas, respecting quotes
    # and bracket depth so quoted constraints with commas survive.
    items, cur, depth, quote = [], [], 0, None
    k = 0
    while k < len(inner):
        ch = inner[k]
        if quote:
            cur.append(ch)
            if ch == quote:
                if quote == "'" and k + 1 < len(inner) and inner[k + 1] == "'":
                    cur.append(inner[k + 1])
                    k += 1
                else:
                    quote = None
            elif ch == "\\" and quote == '"' and k + 1 < len(inner):
                cur.append(inner[k + 1])
                k += 1
        elif ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch in "[(":
            depth += 1
            cur.append(ch)
        elif ch in "])":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            items.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        k += 1
    items.append("".join(cur))
    out = []
    for x in items:
        x = x.strip()
        if not x:
            continue
        if len(x) >= 2 and x[0] in "\"'" and x[-1] == x[0]:
            body = x[1:-1]
            if x[0] == '"':
                body = body.replace('\\"', '"').replace("\\\\", "\\")
            else:
                body = body.replace("''", "'")
            out.append(body)
        else:
            out.append(x)
    return out


def _parse_list(lines, i, item_indent):
    m = re.match(r"^\s*[A-Za-z0-9_-]+\s*:\s*(.*)$", lines[i])
    inline = _strip_props(m.group(1)) if m else ""
    if inline.startswith("[") and inline.endswith("]"):
        inner = inline[1:-1].strip()
        return (_split_flow_items(inner) if inner else []), i + 1
    items = []
    j = i + 1
    pat = re.compile(r"^ *- +(.+?)\s*$")
    while j < len(lines):
        stripped = lines[j].strip()
        if not stripped or stripped.startswith("#"):
            j += 1
            continue
        mm = pat.match(lines[j])
        if not mm:
            # Block list ends at the first non-item content line;
            # j stays on that line (sibling key, dedent, ...) so the
            # caller reconstructs the exact original range.
            break
        val = mm.group(1).strip()
        if " #" in val:
            val = val.split(" #", 1)[0].strip()
        items.append(val.strip("\"'"))
        j += 1
    return items, j


def _render_list(key_indent, key, items, item_indent):
    if not items:
        return [" " * key_indent + key + ": []"]
    return [" " * key_indent + key + ":"] + [
        " " * item_indent + "- " + x for x in items
    ]


def _dedupe(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


_lines = text.splitlines()
_base_rng = _top_key_range(_lines, "depends")
if _base_rng is None:
    _base_deps, _base_at, _base_end = [], None, None
else:
    _base_at = _base_rng[0]
    _base_deps, _base_end = _parse_list(_lines, _base_at, 2)
def _is_rocm_dep(dep):
    # Package identity is the first token: deb form is
    # "name (>= 1.0.0)", rpm form is "name >= 1.0.0".
    parts = dep.strip().split()
    return bool(parts) and parts[0] == "strixd-rocm-nightly-gfx1151"


_effective_base = list(_base_deps)
# Pin the ROCm nightly the Runner was built against (nfpm forms
# verified: deb "name (>= v)", rpm "name >= v"): appended after the
# template deps so an explicitly constrained template entry would
# still be present alongside the pin.
if pin_rocm_version:
    _pin_deb = "strixd-rocm-nightly-gfx1151 (>= " + pin_rocm_version + ")"
    _pin_rpm = "strixd-rocm-nightly-gfx1151 >= " + pin_rocm_version
else:
    _pin_deb = _pin_rpm = "strixd-rocm-nightly-gfx1151"
_required = {"deb": [_pin_deb], "rpm": [_pin_rpm]}
_existing = {"deb": [], "rpm": []}
_ov_rng = _top_key_range(_lines, "overrides")
_ov_indent = None
if _ov_rng is not None:
    _s, _e = _ov_rng
    # Packager keys sit one level under overrides:; the level width
    # varies (2 or 4 spaces in practice), so infer it from the first
    # non-comment child instead of assuming a fixed indent.
    _ov_indent = _indent_of(_lines[_s]) + 2
    for _i in range(_s + 1, _e):
        _stripped = _lines[_i].strip()
        if not _stripped or _stripped.startswith("#"):
            continue
        _ov_indent = _indent_of(_lines[_i])
        break
    for _packager in ("deb", "rpm"):
        _head = None
        for _i in range(_s + 1, _e):
            _stripped = _lines[_i].strip()
            if not _stripped or _stripped.startswith("#"):
                continue
            if _indent_of(_lines[_i]) > _ov_indent:
                continue
            _hm = re.match(r"^([A-Za-z0-9_-]+)\s*:($|\s)", _stripped)
            if _hm and _hm.group(1).lower() == _packager:
                _head = _i
                break
        if _head is None:
            continue
        _sec_end = _e
        for _j in range(_head + 1, _e):
            _stripped = _lines[_j].strip()
            if not _stripped or _stripped.startswith("#"):
                continue
            if _indent_of(_lines[_j]) <= _ov_indent:
                _sec_end = _j
                break
        for _i in range(_head + 1, _sec_end):
            _stripped = _lines[_i].strip()
            if not _stripped or _stripped.startswith("#"):
                continue
            if re.match(r"^depends\s*:($|\s)", _stripped):
                _existing[_packager], _ = _parse_list(_lines, _i, 0)
                break
_final = {}
for _p in ("deb", "rpm"):
    _combined = _effective_base + _existing[_p] + _required[_p]
    _final[_p] = _dedupe(_combined)
if not any(_is_rocm_dep(d) for d in _final["deb"]) and not any(
    _is_rocm_dep(d) for d in _final["rpm"]
):
    sys.stderr.write(
        "ERROR: rocm-gfx1151 config must depend on strixd-rocm-nightly-gfx1151\n"
    )
    sys.exit(1)
if _base_rng is None:
    _lines = _lines + _render_list(0, "depends", _effective_base, 2)
else:
    _lines = (
        _lines[:_base_at]
        + _render_list(0, "depends", _effective_base, 2)
        + _lines[_base_end:]
    )
_ov_rng = _top_key_range(_lines, "overrides")
if _ov_rng is None:
    _block = ["overrides:"]
    for _p in ("deb", "rpm"):
        _block.append("  " + _p + ":")
        _block += _render_list(4, "depends", _final[_p], 6)
    _lines = _lines + _block
else:
    _s, _e = _ov_rng
    _sections = {}
    _i = _s + 1
    while _i < _e:
        _stripped = _lines[_i].strip()
        if not _stripped or _stripped.startswith("#"):
            _i += 1
            continue
        if _indent_of(_lines[_i]) <= _ov_indent:
            _m = re.match(r"^([A-Za-z0-9_-]+)\s*:($|\s)", _stripped)
            if _m:
                _sec_end = _e
                for _j in range(_i + 1, _e):
                    _s2 = _lines[_j].strip()
                    if not _s2 or _s2.startswith("#"):
                        continue
                    if _indent_of(_lines[_j]) <= _ov_indent:
                        _sec_end = _j
                        break
                _nm = _m.group(1)
                if _nm.lower() in ("deb", "rpm"):
                    _nm = _nm.lower()
                if _nm in _sections:
                    sys.stderr.write(
                        "ERROR: duplicate overrides section '" + _nm + "' in nfpm config\n"
                    )
                    sys.exit(1)
                _sections[_nm] = (_i, _sec_end)
                _i = _sec_end
                continue
        _i += 1
    def _flow_header_value(raw):
        # Strip leading YAML anchor/tag properties (&anchor, !tag,
        # !!str) and comments; only a remaining { or [ value is an
        # inline flow mapping/sequence header.
        toks = raw.strip().split()
        k = 0
        while k < len(toks) and (toks[k].startswith("&") or toks[k].startswith("!")):
            k += 1
        rest = " ".join(toks[k:]).strip()
        if rest.startswith("#"):
            return ""
        return rest

    _ov_head_val = re.match(r"^overrides\s*:\s*(.*)$", _lines[_s])
    if _ov_head_val and _flow_header_value(_ov_head_val.group(1))[:1] in ("{", "["):
        sys.stderr.write(
            "ERROR: flow-style overrides mapping in nfpm config is unsupported; use block style\n"
        )
        sys.exit(1)
    for _nm, _rng2 in _sections.items():
        _hv = re.match(r"^[A-Za-z0-9_-]+\s*:\s*(.*)$", _lines[_rng2[0]].strip())
        if _hv and _flow_header_value(_hv.group(1))[:1] in ("{", "["):
            sys.stderr.write(
                "ERROR: flow-style overrides." + _nm + " mapping in nfpm config is unsupported; use block style\n"
            )
            sys.exit(1)
    _new_block = [_lines[_s]]
    for _name in sorted(_sections, key=lambda n: _sections[n][0]):
        _hs, _he = _sections[_name]
        _sec = _lines[_hs:_he]
        if _name in _final:
            _dep_rel = None
            _key_indent = _ov_indent + 2
            for _k in range(1, len(_sec)):
                _s2 = _sec[_k].strip()
                if not _s2 or _s2.startswith("#"):
                    continue
                if re.match(r"^depends\s*:($|\s)", _s2):
                    _dep_rel = _k
                    _key_indent = _indent_of(_sec[_k])
                    break
            if _dep_rel is None:
                _sec = (
                    [_sec[0]]
                    + _render_list(
                        _key_indent, "depends", _final[_name], _key_indent + 2
                    )
                    + _sec[1:]
                )
            else:
                _, _vend = _parse_list(_lines, _hs + _dep_rel, 0)
                _sec = (
                    _sec[:_dep_rel]
                    + _render_list(
                        _key_indent, "depends", _final[_name], _key_indent + 2
                    )
                    + _sec[_vend - _hs :]
                )
        _new_block += _sec
    for _p in ("deb", "rpm"):
        if _p not in _sections:
            _new_block.append("  " + _p + ":")
            _new_block += _render_list(4, "depends", _final[_p], 6)
    _lines = _lines[:_s] + _new_block + _lines[_e:]
text = "\n".join(_lines) + "\n"
if "${RUNNER_VERSION" in text or "$RUNNER_VERSION" in text:
    sys.stderr.write("ERROR: unrendered RUNNER_VERSION placeholder in nfpm config\n")
    sys.exit(1)
if "./build/crucible-strix-halo/lib/crucible" in text:
    sys.stderr.write("ERROR: unrendered staging lib path placeholder in nfpm config\n")
    sys.exit(1)
if "./build/crucible-strix-halo/bin" in text:
    sys.stderr.write("ERROR: unrendered staging path placeholder in nfpm config\n")
    sys.exit(1)
_version_field = re.search(
    r"(?m)^version\s*:\s*\"?([^\s\"]+)\"?", text
)
if not _version_field or _version_field.group(1) != version:
    sys.stderr.write("ERROR: Runner version missing from rendered nfpm config\n")
    sys.exit(1)
pathlib.Path(out_path).write_text(text)
PY

  pkg_stage="$workdir/packages"
  mkdir -p "$pkg_stage"
  # Namespace outputs per configuration so a shared output directory
  # cannot collide with the llama-cpp Runner packages there.
  dest_dir="$OUTPUT_DIR/$CONFIGURATION"
  mkdir -p "$dest_dir"
  produced_pkgs=()
  for packager in deb rpm; do
    log "Packaging .${packager} via nfpm ..."
    pkg_dir="$pkg_stage/$packager"
    mkdir -p "$pkg_dir"
    "$NFPM_BIN" package -f "$rendered_config" -p "$packager" -t "$pkg_dir/"
    pkg_file="$(find "$pkg_dir" -maxdepth 1 -type f -name "*.${packager}" -print -quit)"
    [ -n "$pkg_file" ] || die "no .${packager} produced by nfpm"
    dest="$dest_dir/$(basename "$pkg_file")"
    mv -f "$pkg_file" "$dest"
    produced_pkgs+=("$dest")
  done

  log "Packages:"
  for pkg in "${produced_pkgs[@]}"; do
    log "  $pkg"
  done
fi

log "Done."
