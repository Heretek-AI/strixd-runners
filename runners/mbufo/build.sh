#!/usr/bin/env bash
# Build the opt-in MBufo Runner for AMD Strix Halo (gfx1151):
#   * OCI image  ghcr.io/heretek-ai/strixd-runner-mbufo:<tag>
#                from runners/mbufo/Dockerfile, layering on the
#                strixd-rocm-nightly-gfx1151 base (rocm-gfx1151 only)
#   * .deb/.rpm  via nfpm (package name strixd-runner-mbufo,
#                installed under /opt/strixd/runners/mbufo/)
# The packages depend on strixd-rocm-nightly-gfx1151 (the HIP Engine
# mbufo runs against the ROCm nightly base).
#
# MBufo is an MIT-licensed gufo fork (upstream: dardeaw/MBufo). Fork
# release automation and the Strix Halo functional CI are disabled on
# the fork, and fork tags are re-cut by its self-update script, so this
# Runner builds only from the pinned 40-hex commit recorded in
# runners/mbufo/PROVENANCE.md (other refs/commits are rejected) and applies the
# security patch in patches/disable-admin.patch plus the GCC 13
# libstdc++ compatibility patch in patches/gcc13-cmath.patch.
#
# NPU support is intentionally NOT built here: upstream MBufo needs
# the non-repo FastFlow SDK (libhrx.so.0 + headers) and external
# .xclbin kernel assets that are not in the repository. This Runner is
# the GPU-only rocm-gfx1151 configuration.
#
# Environment:
#   CONFIGURATION        rocm-gfx1151 (default; the only configuration)
#   UPSTREAM_REF         full 40-hex commit (alias for UPSTREAM_COMMIT;
#                        tags/branches are rejected because fork tags move)
#   UPSTREAM_COMMIT      full 40-hex commit to build (default: pinned)
#   RUNNER_VERSION       Runner version override (see --help for rules)
#   ROCM_ARCH            target arch for the resolver (default: gfx1151)
#   ROCM_VERSION         ROCm version for the base image tag override
#   ROCM_IMAGE           full ROCm base image override
#   RESOLVE_ROCM_SCRIPT  resolver path (default: <repo>/scripts/resolve-rocm-nightly.sh)
#   BASE_IMAGE           OCI base image override
#   IMAGE                OCI repository (default: ghcr.io/heretek-ai/strixd-runner-mbufo)
#   IMAGE_TAG            OCI tag (default: <sanitized-version>-rocm-gfx1151)
#   CONTAINER_ENGINE     docker or podman (default: auto-detect)
#   BUILD_JOBS           parallel compile jobs passed to the OCI build (default: 2)
#   NFPM_BIN             nfpm binary (default: nfpm)
#   NFPM_CONFIG          nfpm template (default: runners/mbufo/nfpm.yaml)
#   OUTPUT_DIR           package output dir (default: <repo>/dist)
#   MBUFO_BIN_DIR        prebuilt tree root holding bin/mbufo and share/
#                        (--skip-oci only)
#   PUSH=1               push the OCI tag (same as --push)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DOCKERFILE_DIR="$SCRIPT_DIR"
NFPM_CONFIG="${NFPM_CONFIG:-$SCRIPT_DIR/nfpm.yaml}"
RESOLVE_ROCM_SCRIPT="${RESOLVE_ROCM_SCRIPT:-$REPO_ROOT/scripts/resolve-rocm-nightly.sh}"
OUTPUT_DIR="${OUTPUT_DIR:-$REPO_ROOT/dist}"
IMAGE="${IMAGE:-ghcr.io/heretek-ai/strixd-runner-mbufo}"
NFPM_BIN="${NFPM_BIN:-nfpm}"
CONFIGURATION="${CONFIGURATION:-rocm-gfx1151}"
PINNED_UPSTREAM_COMMIT="235c2736e5a3eb2a1a9e14245f09733e7db81d3b"
UPSTREAM_REPO="dardeaw/MBufo"
UPSTREAM_REF="${UPSTREAM_REF:-}"
UPSTREAM_COMMIT="${UPSTREAM_COMMIT:-}"
ROCM_ARCH="${ROCM_ARCH:-gfx1151}"
ROCM_VERSION="${ROCM_VERSION:-}"
PIN_ROCM_VERSION="${PIN_ROCM_VERSION-__DEFAULT__}"
_pin_explicit=false
[ "$PIN_ROCM_VERSION" != "__DEFAULT__" ] && _pin_explicit=true
ROCM_IMAGE="${ROCM_IMAGE:-}"
BASE_IMAGE="${BASE_IMAGE:-}"
MBUFO_BIN_DIR="${MBUFO_BIN_DIR:-}"
IMAGE_TAG="${IMAGE_TAG:-}"
RUNNER_VERSION="${RUNNER_VERSION:-}"
BUILD_JOBS="${BUILD_JOBS:-2}"
runner_version_explicit=false
[ -n "$RUNNER_VERSION" ] && runner_version_explicit=true

push=false
skip_oci=false
skip_packages=false
[ "${PUSH:-0}" = "1" ] && push=true

usage() {
  cat <<'EOF'
Usage: build.sh [options]

Builds the MBufo Runner OCI image and .deb/.rpm packages (via nfpm)
for the GPU-only rocm-gfx1151 configuration (HIP, layered on the
ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151 base). After an OCI build
the image is smoke-checked in a container (ELF + ldd + --help +
--version + license files + verify_admin_disabled.py) and
/opt/strixd/runners/mbufo/ is copied out for packaging. The packaged
tree holds bin/mbufo (+ mbufo-server alias), model_mapping.json and the
upstream MIT/third-party notice files under share/licenses/mbufo/.

MBufo is an MIT-licensed fork of gufo. This Runner builds only from the
pinned 40-hex upstream commit
235c2736e5a3eb2a1a9e14245f09733e7db81d3b (other refs/commits are
rejected) and applies patches/disable-admin.patch with
-DMBUFO_DISABLE_ADMIN=ON, which compiles out every /admin* route, the
browser admin UI (GET /) and /admin/update/apply self-update surface.
The packaged tree never includes scripts/mbufo_self_update.sh (anywhere
in the staged tree). NPU is not packaged (no
FastFlow SDK libhrx.so.0 or .xclbin assets in the repository).

Options:
  --configuration <name>  rocm-gfx1151 (the only supported configuration;
                          NPU is intentionally not packaged)
  --upstream-ref <sha>    Full 40-hex commit to build; must equal the pinned
                          commit (tags/branches are rejected)
  --upstream-commit <sha> Full 40-hex commit to build; must equal the pinned
                          commit (provenance gate)
  --runner-version <v>    Runner version (see version rules below)
  --rocm-version <v>      ROCm version selecting the base image tag
                          (OCI builds only)
  --rocm-image <ref>      full ROCm base image (OCI builds only)
  --bin-dir <dir>         prebuilt tree root holding bin/mbufo and
                          share/ (--skip-oci packaging path)
  --output-dir <dir>      Package output directory (default: dist/);
                          packages land in <dir>/rocm-gfx1151/
  --image <ref>           OCI repository (default: ghcr.io/heretek-ai/strixd-runner-mbufo)
  --tag <tag>             OCI tag (default: <sanitized-version>-rocm-gfx1151)
  --push                  Push the OCI tag to the registry (requires prior login)
  --skip-oci              Skip the OCI build; smoke-check and package the
                          tree from --bin-dir / MBUFO_BIN_DIR instead
  --skip-packages         Skip .deb/.rpm packaging (OCI build only)
  --pin-rocm-version <v>  ROCm version pinned in package dependencies
                          (default: resolved ROCM_VERSION; empty disables)
  -h, --help              Show this help

Version rules: RUNNER_VERSION (env or --runner-version) wins as-is;
an optional leading v before a digit is stripped, characters outside
[A-Za-z0-9.+~-] are mapped to '-', and the result must start with a
digit and contain no '..', whitespace, '/' or '\', else it is rejected.
Without RUNNER_VERSION the version defaults to 0.1.0 (the upstream
commit pin is 40-hex, not a version tag). OCI tags additionally map
'+'/'~' and other invalid characters to '-' (max 128 chars).

Environment: CONFIGURATION, UPSTREAM_REF, UPSTREAM_COMMIT, RUNNER_VERSION,
ROCM_ARCH, ROCM_VERSION, ROCM_IMAGE, RESOLVE_ROCM_SCRIPT, BASE_IMAGE,
IMAGE, IMAGE_TAG, CONTAINER_ENGINE, BUILD_JOBS, NFPM_BIN, NFPM_CONFIG,
OUTPUT_DIR, MBUFO_BIN_DIR, PIN_ROCM_VERSION, PUSH=1.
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
  --configuration)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --configuration needs a value" >&2; exit 2
    }
    CONFIGURATION="$2"
    shift 2
    ;;
  --configuration=*)
    CONFIGURATION="${1#--configuration=}"
    shift
    ;;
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
    MBUFO_BIN_DIR="$2"
    shift 2
    ;;
  --bin-dir=*)
    MBUFO_BIN_DIR="${1#--bin-dir=}"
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
[ -f "$DOCKERFILE_DIR/verify_admin_disabled.py" ] || die "verify_admin_disabled.py not found in: $DOCKERFILE_DIR"
if [ "$skip_oci" = true ] && [ "$skip_packages" = true ]; then
  die "--skip-oci and --skip-packages together leave nothing to do"
fi
if [ "$push" = true ] && [ "$skip_oci" = true ]; then
  die "--push requires the OCI build (remove --skip-oci)"
fi

case "$CONFIGURATION" in
rocm-gfx1151) ;;
*) die "unknown configuration: $CONFIGURATION (expected rocm-gfx1151; NPU is not packaged: no FastFlow SDK libhrx.so.0 or .xclbin assets in repo)" ;;
esac

# --- Provenance: exact 40-hex upstream commit only ---
# Fork tags (mbufo-v*) are routinely re-cut by upstream's self-update
# script and fork release/functional CI is disabled, so neither branch
# names nor tags identify immutable source. Default to the audited pin.
if [ -n "$UPSTREAM_REF" ]; then
  [[ "$UPSTREAM_REF" =~ ^[0-9a-f]{40}$ ]] || die "invalid UPSTREAM_REF: $UPSTREAM_REF (MBufo builds require a full 40-hex commit; fork tags are mutable)"
  if [ -n "$UPSTREAM_COMMIT" ] && [ "$UPSTREAM_COMMIT" != "$UPSTREAM_REF" ]; then
    die "UPSTREAM_COMMIT ($UPSTREAM_COMMIT) does not match UPSTREAM_REF ($UPSTREAM_REF)"
  fi
  UPSTREAM_COMMIT="$UPSTREAM_REF"
fi
if [ -z "$UPSTREAM_COMMIT" ]; then
  UPSTREAM_COMMIT="$PINNED_UPSTREAM_COMMIT"
fi
[[ "$UPSTREAM_COMMIT" =~ ^[0-9a-f]{40}$ ]] || die "invalid UPSTREAM_COMMIT: $UPSTREAM_COMMIT (expected 40 lowercase hex chars)"
if [ "$UPSTREAM_COMMIT" != "$PINNED_UPSTREAM_COMMIT" ]; then
  die "UPSTREAM_COMMIT ($UPSTREAM_COMMIT) is not the pinned MBufo commit $PINNED_UPSTREAM_COMMIT; update PROVENANCE.md, Dockerfile, build.sh and tests together when moving the pin"
fi

# --- Runner version sanitization ---
# Explicit RUNNER_VERSION (env or flag) wins; otherwise default to
# 0.1.0 (the nfpm template default). The upstream ref is always a
# 40-hex commit, never a version tag. A leading v is stripped only when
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
log "Upstream repo:  $UPSTREAM_REPO"
log "Upstream commit: $UPSTREAM_COMMIT"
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

# Verify the runner is self-contained: binary, license/NOTICE tree and
# the extra strixd provenance notice must be present before packaging.
check_tree_files() {
  local root="$1"
  [ -x "$root/bin/mbufo" ] || die "mbufo binary missing or not executable: $root/bin/mbufo"
  local required
  for required in \
    share/licenses/mbufo/LICENSE \
    share/licenses/mbufo/NOTICE \
    share/licenses/mbufo/THIRD_PARTY_NOTICES.md \
    share/licenses/mbufo/PROVENANCE.md; do
    [ -f "$root/$required" ] || die "required attribution file missing: $root/$required"
  done
  [ -d "$root/share/licenses/mbufo/third-party" ] || die "required third-party license directory missing: $root/share/licenses/mbufo/third-party"
  grep -q "$PINNED_UPSTREAM_COMMIT" "$root/share/licenses/mbufo/PROVENANCE.md" || die "PROVENANCE.md does not record the pinned commit $PINNED_UPSTREAM_COMMIT"
  if [ -n "$(find "$root" -name 'mbufo_self_update.sh' -print -quit)" ]; then
    die "self-update script must never be packaged in the MBufo Runner"
  fi
}

# --- Local smoke check (tree + ELF + ldd + --help/--version + admin gate) ---
smoke_check_local() {
  local root="$1" bin file_out ldd_out version_out lib_path
  bin="$root/bin/mbufo"
  check_tree_files "$root"
  command -v file >/dev/null 2>&1 || die "file is required but not found in PATH"
  command -v ldd >/dev/null 2>&1 || die "ldd is required but not found in PATH"
  command -v timeout >/dev/null 2>&1 || die "timeout is required but not found in PATH"
  file_out="$(file "$bin")"
  case "$file_out" in
  *ELF*) log "ELF check: $file_out" ;;
  *) die "not an ELF executable: $bin ($file_out)" ;;
  esac
  lib_path="$root/bin:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  if ldd_out="$(LD_LIBRARY_PATH="$lib_path" timeout 30 ldd "$bin" 2>&1)"; then
    log "ldd output:"
    printf '%s\n' "$ldd_out"
    case "$ldd_out" in
    *"not found"*) die "ldd reports missing libraries for $bin" ;;
    *) ;;
    esac
  else
    case "$ldd_out" in
    *"not a dynamic executable"*) log "ldd: $ldd_out" ;;
    *) die "ldd failed for $bin: $ldd_out" ;;
    esac
  fi
  if ! LD_LIBRARY_PATH="$lib_path" timeout 30 "$bin" --help >/dev/null 2>&1; then
    die "mbufo --help failed: $bin"
  fi
  if ! version_out="$(LD_LIBRARY_PATH="$lib_path" timeout 30 "$bin" --version 2>&1)"; then
    die "mbufo --version failed: $bin ($version_out)"
  fi
  log "mbufo --version: $version_out"
  case "$version_out" in
  *"$UPSTREAM_COMMIT"*) ;;
  *) die "mbufo --version does not report pinned commit $UPSTREAM_COMMIT: $version_out" ;;
  esac
  (
    cd -- "$root"
    LD_LIBRARY_PATH="$lib_path" python3 "$DOCKERFILE_DIR/verify_admin_disabled.py" \
      --startup-timeout 30
  )
}

# --- OCI build (and staging the runner tree for packaging) ---
stage_root="$workdir/mbufo"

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

  build_args=(
    --build-arg "BASE_IMAGE=$resolved_base_image"
    --build-arg "UPSTREAM_COMMIT=$UPSTREAM_COMMIT"
    --build-arg "RUNNER_VERSION=$RUNNER_VERSION"
    --build-arg "BUILD_JOBS=$BUILD_JOBS"
  )

  log "Building OCI image with $ENGINE ..."
  "$ENGINE" build "${build_args[@]}" \
    -t "$IMAGE:$IMAGE_TAG" \
    "$DOCKERFILE_DIR"

  log "Smoke-checking $IMAGE:$IMAGE_TAG in a container ..."
  "$ENGINE" run --rm --entrypoint sh \
    -v "$DOCKERFILE_DIR/verify_admin_disabled.py:/tmp/verify_admin_disabled.py:ro" \
    "$IMAGE:$IMAGE_TAG" -c \
    'file /opt/strixd/runners/mbufo/bin/mbufo | grep -q ELF && { ldd /opt/strixd/runners/mbufo/bin/mbufo 2>&1 || ldd /opt/strixd/runners/mbufo/bin/mbufo 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/mbufo/bin/mbufo 2>&1 | grep -q "not found" && timeout 30 /opt/strixd/runners/mbufo/bin/mbufo --help >/dev/null && timeout 30 /opt/strixd/runners/mbufo/bin/mbufo --version && test -f /opt/strixd/runners/mbufo/share/licenses/mbufo/LICENSE && test -f /opt/strixd/runners/mbufo/share/licenses/mbufo/NOTICE && test -f /opt/strixd/runners/mbufo/share/licenses/mbufo/THIRD_PARTY_NOTICES.md && test -f /opt/strixd/runners/mbufo/share/licenses/mbufo/PROVENANCE.md && test -d /opt/strixd/runners/mbufo/share/licenses/mbufo/third-party && cd /opt/strixd/runners/mbufo && python3 /tmp/verify_admin_disabled.py --startup-timeout 30'

  if [ "$push" = true ]; then
    log "Pushing $IMAGE:$IMAGE_TAG ..."
    push_image "$IMAGE:$IMAGE_TAG"
  fi

  if [ "$skip_packages" = false ]; then
    mkdir -p "$stage_root"
    container_id="$("$ENGINE" create "$IMAGE:$IMAGE_TAG")"
    log "Copying /opt/strixd/runners/mbufo/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/mbufo/." "$stage_root/"
    "$ENGINE" rm -f "$container_id" >/dev/null
    container_id=""
    check_tree_files "$stage_root"
  fi
else
  # No OCI build: smoke-check and package a supplied prebuilt tree.
  [ -n "$MBUFO_BIN_DIR" ] || die "--skip-oci requires --bin-dir or MBUFO_BIN_DIR (a runner tree containing bin/mbufo and share/)"
  [ -d "$MBUFO_BIN_DIR" ] || die "MBUFO_BIN_DIR is not a directory: $MBUFO_BIN_DIR"
  stage_root="$(cd -- "$MBUFO_BIN_DIR" && pwd)"
  log "Packaging supplied runner tree: $stage_root"
  smoke_check_local "$stage_root"
fi

# --- .deb/.rpm via nfpm ---
if [ "$skip_packages" = false ]; then
  command -v "$NFPM_BIN" >/dev/null 2>&1 || die "nfpm not found (NFPM_BIN=$NFPM_BIN); install nfpm to package"

  rendered_config="$workdir/nfpm.yaml"
  python3 "$DOCKERFILE_DIR/render_nfpm.py" \
    --version "$RUNNER_VERSION" \
    --stage-root "$stage_root" \
    --rocm-pin "$PIN_ROCM_VERSION" \
    < "$NFPM_CONFIG" > "$rendered_config"

  pkg_stage="$workdir/packages"
  mkdir -p "$pkg_stage"
  # Namespace outputs per configuration so a shared output directory
  # cannot collide with another Runner's packages there.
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
    size="$(stat -c '%s' "$dest")"
    if [ "$size" -ge 2147483648 ]; then
      die "package exceeds the 2 GiB release asset cap: $dest ($size bytes)"
    fi
    produced_pkgs+=("$dest")
  done

  log "Packages:"
  for pkg in "${produced_pkgs[@]}"; do
    log "  $pkg"
  done
fi

log "Done."
