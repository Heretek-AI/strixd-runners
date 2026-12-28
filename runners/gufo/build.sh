#!/usr/bin/env bash
# Build the gufo Runner for AMD Strix Halo (gfx1151):
#   * OCI image  ghcr.io/heretek-ai/strixd-runner-gufo:<tag>
#                from runners/gufo/Dockerfile, layering on the
#                strixd-rocm-nightly-gfx1151 base (rocm-gfx1151 only)
#   * .deb/.rpm  via nfpm (package name strixd-runner-gufo,
#                installed under /opt/strixd/runners/gufo/bin)
# The packages depend on strixd-rocm-nightly-gfx1151 (the HIP Engine
# gufo runs against the ROCm nightly base).
# Upstream has no Vulkan path (verified in docs/NOTES.md, R4).
# Configurations: rocm-gfx1151 (default) and rocm-gfx1151-npu (W4-03,
# U-1 a2): the SAME image/packages — the configuration name is the
# selection identity for the explicit-only NPU runner entry
# (supports.accel floor in runners.json), never a different build.
# --configuration vulkan is rejected rather than packaging a
# fabricated Vulkan build.
# See docs/NOTES.md for the verified upstream CMake flags and the
# nfpm env-expansion gotcha that is why an effective nfpm config is
# rendered before packaging.
#
# Environment:
#   CONFIGURATION        rocm-gfx1151 (default) or rocm-gfx1151-npu
#                        (same build; NPU selection identity, W4-03)
#   UPSTREAM_REF         gufo branch/tag to build (default: HEAD)
#   RUNNER_VERSION       Runner version override (see --help for rules)
#   ROCM_ARCH            target arch for the resolver (default: gfx1151)
#   ROCM_VERSION         ROCm version for the base image tag override
#   ROCM_IMAGE           full ROCm base image override
#   RESOLVE_ROCM_SCRIPT  resolver path (default: <repo>/scripts/resolve-rocm-nightly.sh)
#   BASE_IMAGE           OCI base image override
#   IMAGE                OCI repository (default: ghcr.io/heretek-ai/strixd-runner-gufo)
#   IMAGE_TAG            OCI tag (default: <sanitized-version>-rocm-gfx1151)
#   CONTAINER_ENGINE     docker or podman (default: auto-detect)
#   NFPM_BIN             nfpm binary (default: nfpm)
#   NFPM_CONFIG          nfpm template (default: runners/gufo/nfpm.yaml)
#   OUTPUT_DIR           package output dir (default: <repo>/dist)
#   GUFO_BIN_DIR         prebuilt tree root to package (--skip-oci only)
#   XRT_DIR                optional override: prebuilt XRT CMake config
#                          dir (OCI builds only; default: the pinned
#                          XRT prefix baked into the image)
#   XRT_PREFIX             optional override: prebuilt XRT prefix (OCI
#                          builds only; used when XRT_DIR is empty)
#   PUSH=1               push the OCI tag (same as --push)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DOCKERFILE_DIR="$SCRIPT_DIR"
NFPM_CONFIG="${NFPM_CONFIG:-$SCRIPT_DIR/nfpm.yaml}"
RESOLVE_ROCM_SCRIPT="${RESOLVE_ROCM_SCRIPT:-$REPO_ROOT/scripts/resolve-rocm-nightly.sh}"
OUTPUT_DIR="${OUTPUT_DIR:-$REPO_ROOT/dist}"
IMAGE="${IMAGE:-ghcr.io/heretek-ai/strixd-runner-gufo}"
NFPM_BIN="${NFPM_BIN:-nfpm}"
CONFIGURATION="${CONFIGURATION:-rocm-gfx1151}"
UPSTREAM_REF="${UPSTREAM_REF:-}"
ROCM_ARCH="${ROCM_ARCH:-gfx1151}"
ROCM_VERSION="${ROCM_VERSION:-}"
PIN_ROCM_VERSION="${PIN_ROCM_VERSION-__DEFAULT__}"
_pin_explicit=false
[ "$PIN_ROCM_VERSION" != "__DEFAULT__" ] && _pin_explicit=true
UPSTREAM_REPO="${UPSTREAM_REPO:-gufo-org/gufo}"
UPSTREAM_COMMIT="${UPSTREAM_COMMIT:-}"
ROCM_IMAGE="${ROCM_IMAGE:-}"
BASE_IMAGE="${BASE_IMAGE:-}"
GUFO_BIN_DIR="${GUFO_BIN_DIR:-}"
XRT_DIR="${XRT_DIR:-}"
XRT_PREFIX="${XRT_PREFIX:-}"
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

Builds the gufo Runner OCI image and .deb/.rpm packages (via nfpm)
for the rocm-gfx1151 configuration (HIP, layered on the
ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151 base). After an OCI build
the image is smoke-checked in a container (ELF + ldd + gufo --help +
gufo --version) and /opt/strixd/runners/gufo/bin/ plus
/opt/strixd/runners/gufo/lib/gufo/ and the bundled private runtime
libraries in /opt/strixd/runners/gufo/lib/runtime/ plus the pinned XRT
prefix in /opt/xilinx/xrt/ are copied out for packaging. The packaged
tree holds gufo plus the runtime modules it dlopen's on first NPU/model
use (lib/gufo/libgufo_npu_xrt.so for XRT, libloom_text_embed.so for
Loom) and the exact non-system shared-library closure (ICU/libwebp/
libopus etc.) from the build image: upstream has no Vulkan path, so
there is no vulkan configuration.

Options:
  --configuration <name>  rocm-gfx1151 (default) or rocm-gfx1151-npu
                          (identical build; the -npu name is the
                          explicit-only NPU selection identity).
                          vulkan is rejected: upstream has no Vulkan build
  --upstream-ref <ref>    gufo branch/tag to build (default: HEAD)
  --runner-version <v>    Runner version (see version rules below)
  --rocm-version <v>      ROCm version selecting the base image tag
                          (OCI builds only)
  --rocm-image <ref>      full ROCm base image (OCI builds only)
  --bin-dir <dir>         prebuilt tree root holding bin/gufo,
                          lib/gufo/*.so, lib/runtime/*.so* and
                          xrt/{lib,share} (--skip-oci packaging path)
  --output-dir <dir>      Package output directory (default: dist/);
                          packages land in <dir>/rocm-gfx1151/
  --image <ref>           OCI repository (default: ghcr.io/heretek-ai/strixd-runner-gufo)
  --tag <tag>             OCI tag (default: <sanitized-version>-rocm-gfx1151)
  --push                  Push the OCI tag to the registry (requires prior login)
  --skip-oci              Skip the OCI build; smoke-check and package the
                          tree from --bin-dir / GUFO_BIN_DIR instead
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

The OCI image bakes the pinned XRT + amdxdna plugin prefix (built from
checksum-verified source in runners/gufo/Dockerfile stage 1); XRT_DIR
and XRT_PREFIX are optional overrides for a custom prebuilt prefix.

Environment: CONFIGURATION, UPSTREAM_REF, RUNNER_VERSION, ROCM_ARCH,
ROCM_VERSION, ROCM_IMAGE, RESOLVE_ROCM_SCRIPT, BASE_IMAGE, IMAGE,
IMAGE_TAG, CONTAINER_ENGINE, NFPM_BIN, NFPM_CONFIG, OUTPUT_DIR,
GUFO_BIN_DIR, PIN_ROCM_VERSION, UPSTREAM_REPO, UPSTREAM_COMMIT, XRT_DIR,
XRT_PREFIX,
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
    GUFO_BIN_DIR="$2"
    shift 2
    ;;
  --bin-dir=*)
    GUFO_BIN_DIR="${1#--bin-dir=}"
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
rocm-gfx1151 | rocm-gfx1151-npu) ;;
vulkan) die "unknown configuration: vulkan (gufo has no Vulkan build upstream; supported: rocm-gfx1151, rocm-gfx1151-npu)" ;;
*) die "unknown configuration: $CONFIGURATION (expected rocm-gfx1151 or rocm-gfx1151-npu)" ;;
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
  IMAGE_TAG="$(printf '%s-%s' "$bare_tag" "$CONFIGURATION")"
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
# gufo supports `gufo --help` and `gufo --version` (both exit 0 in the
# Rust dispatcher before any model/GPU work; verified R4). The
# dlopen'd runtime modules get the ELF/ldd checks only.
check_elf_only() {
  # ELF presence only (no ldd): for dlopen'd modules whose libraries
  # (e.g. XRT coreutil) are provided by the running system, not this
  # build host.
  local bin="$1" file_out
  [ -f "$bin" ] || die "module is missing: $bin"
  command -v file >/dev/null 2>&1 || die "file is required but not found in PATH"
  file_out="$(file "$bin")"
  case "$file_out" in
  *ELF*) log "ELF check: $file_out" ;;
  *) die "not an ELF module: $bin ($file_out)" ;;
  esac
}

check_elf_ldd() {
  local bin="$1" lib_path="${2:-}" file_out ldd_out label
  label="$(basename -- "$bin")"
  [ -x "$bin" ] || die "$label is not executable: $bin"
  file_out="$(file "$bin")"
  case "$file_out" in
  *ELF*) log "ELF check: $file_out" ;;
  *) die "not an ELF executable: $bin ($file_out)" ;;
  esac
  if [[ -n "$lib_path" ]]; then
    ldd_out="$(LD_LIBRARY_PATH="$lib_path" timeout 30 ldd "$bin" 2>&1)" && _ldd_ok=true || _ldd_ok=false
  else
    ldd_out="$(timeout 30 ldd "$bin" 2>&1)" && _ldd_ok=true || _ldd_ok=false
  fi
  if [[ "$_ldd_ok" = true ]]; then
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
  local dir="$1" stage_root lib_path help_out version_out
  command -v file >/dev/null 2>&1 || die "file is required but not found in PATH"
  command -v ldd >/dev/null 2>&1 || die "ldd is required but not found in PATH"
  command -v timeout >/dev/null 2>&1 || die "timeout is required but not found in PATH"
  [ -e "$dir/gufo" ] || die "gufo binary is required next to the tree: $dir/gufo"
  stage_root="$(cd -- "$dir/.." && pwd)"
  [[ -d "$stage_root/lib/runtime" ]] || die "bundled runtime library directory is required: $stage_root/lib/runtime"
  [[ -e "$stage_root/xrt/lib/libxrt_coreutil.so.2" ]] || die "XRT payload libxrt_coreutil.so.2 is required for configuration $CONFIGURATION: $stage_root/xrt/lib/libxrt_coreutil.so.2"
  [[ -e "$stage_root/xrt/lib/libxrt_driver_xdna.so.2" ]] || die "XRT payload libxrt_driver_xdna.so.2 is required for configuration $CONFIGURATION: $stage_root/xrt/lib/libxrt_driver_xdna.so.2"
  lib_path="$stage_root/lib/runtime:$stage_root/lib/gufo:$stage_root/xrt/lib:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64"
  check_elf_ldd "$dir/gufo" "$lib_path"
  if ! help_out="$(LD_LIBRARY_PATH="$lib_path" timeout 30 "$dir/gufo" --help 2>&1)"; then
    die "gufo --help failed: $dir/gufo ($help_out)"
  fi
  log "gufo --help output:"
  printf '%s\n' "$help_out"
  if ! version_out="$(LD_LIBRARY_PATH="$lib_path" timeout 30 "$dir/gufo" --version 2>&1)"; then
    die "gufo --version failed: $dir/gufo ($version_out)"
  fi
  log "gufo --version output:"
  printf '%s\n' "$version_out"
  if ! python3 "$DOCKERFILE_DIR/runtime_libs.py" check --root "$stage_root"; then
    die "gufo runtime shared-library validation failed for $stage_root"
  fi
  # gufo dlopen's its runtime modules on first NPU/model use
  # (lib/gufo/libgufo_npu_xrt.so for XRT, libloom_text_embed.so for
  # Loom; src/platform/npu/probe.cpp, CMakeLists.txt install rules):
  # both ship in the packaged tree next to gufo and are required,
  # checked ELF-only here (the OCI smoke check resolves them against
  # the baked /opt/xilinx/xrt prefix).
  [[ -e "$stage_root/lib/gufo/libgufo_npu_xrt.so" ]] || die "libgufo_npu_xrt.so sibling module is required next to gufo: $stage_root/lib/gufo/libgufo_npu_xrt.so"
  check_elf_only "$stage_root/lib/gufo/libgufo_npu_xrt.so"
  [[ -e "$stage_root/lib/gufo/libloom_text_embed.so" ]] || die "libloom_text_embed.so sibling module is required next to gufo: $stage_root/lib/gufo/libloom_text_embed.so"
  check_elf_only "$stage_root/lib/gufo/libloom_text_embed.so"
}

# --- OCI build (and staging the bin tree for packaging) ---
# Per-run staging dir avoids races when two invocations overlap.
staging_root="$workdir/gufo"
staging_bin="$staging_root/bin"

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
    --build-arg "XRT_DIR=$XRT_DIR"
    --build-arg "XRT_PREFIX=$XRT_PREFIX"
  )

  log "Building OCI image with $ENGINE ..."
  "$ENGINE" build "${build_args[@]}" \
    -t "$IMAGE:$IMAGE_TAG" \
    "$DOCKERFILE_DIR"

  log "Smoke-checking $IMAGE:$IMAGE_TAG in a container ..."
  "$ENGINE" run --rm --entrypoint sh "$IMAGE:$IMAGE_TAG" -c \
    'file /opt/strixd/runners/gufo/bin/gufo | grep -q ELF && { ldd /opt/strixd/runners/gufo/bin/gufo 2>&1 || ldd /opt/strixd/runners/gufo/bin/gufo 2>&1 | grep -q "not a dynamic executable"; } && ! ldd /opt/strixd/runners/gufo/bin/gufo 2>&1 | grep -q "not found" && file /opt/strixd/runners/gufo/lib/gufo/libgufo_npu_xrt.so | grep -q ELF && file /opt/strixd/runners/gufo/lib/gufo/libloom_text_embed.so | grep -q ELF && find /opt/strixd/runners/gufo/lib/runtime -maxdepth 1 -type f -name "*.so*" | grep -q . && test -f /opt/xilinx/xrt/share/cmake/XRT/xrt-config.cmake && test -f /opt/xilinx/xrt/lib/libxrt_coreutil.so.2 && test -e /opt/xilinx/xrt/lib/libxrt_driver_xdna.so.2 && ! ldd /opt/strixd/runners/gufo/lib/gufo/libgufo_npu_xrt.so 2>&1 | grep -q "not found" && ! ldd /opt/xilinx/xrt/lib/libxrt_driver_xdna.so.2 2>&1 | grep -q "not found" && timeout 30 /opt/strixd/runners/gufo/bin/gufo --help && timeout 30 /opt/strixd/runners/gufo/bin/gufo --version'

  if [ "$push" = true ]; then
    log "Pushing $IMAGE:$IMAGE_TAG ..."
    push_image "$IMAGE:$IMAGE_TAG"
  fi

  if [ "$skip_packages" = false ]; then
    mkdir -p "$staging_bin" "$staging_root/lib/gufo" "$staging_root/lib/runtime" "$staging_root/xrt"
    container_id="$("$ENGINE" create "$IMAGE:$IMAGE_TAG")"
    log "Copying /opt/strixd/runners/gufo/bin/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/gufo/bin/." "$staging_bin/"
    log "Copying /opt/strixd/runners/gufo/lib/gufo/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/gufo/lib/gufo/." "$staging_root/lib/gufo/"
    log "Copying /opt/strixd/runners/gufo/lib/runtime/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/gufo/lib/runtime/." "$staging_root/lib/runtime/"
    log "Copying /opt/xilinx/xrt/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/xilinx/xrt/." "$staging_root/xrt/"
    "$ENGINE" rm -f "$container_id" >/dev/null
    container_id=""
    [[ -x "$staging_bin/gufo" ]] || die "staged gufo is missing or not executable: $staging_bin/gufo"
    [[ -e "$staging_root/lib/gufo/libgufo_npu_xrt.so" ]] || die "staged libgufo_npu_xrt.so is missing: $staging_root/lib/gufo/libgufo_npu_xrt.so"
    [[ -e "$staging_root/lib/gufo/libloom_text_embed.so" ]] || die "staged libloom_text_embed.so is missing: $staging_root/lib/gufo/libloom_text_embed.so"
    [[ -n "$(find "$staging_root/lib/runtime" -maxdepth 1 -type f -name '*.so*' -print -quit)" ]] || die "staged bundled runtime libraries are missing: $staging_root/lib/runtime"
    [[ -e "$staging_root/xrt/lib/libxrt_coreutil.so.2" ]] || die "staged XRT libxrt_coreutil.so.2 is missing: $staging_root/xrt/lib/libxrt_coreutil.so.2"
    [[ -e "$staging_root/xrt/lib/libxrt_driver_xdna.so.2" ]] || die "staged XRT libxrt_driver_xdna.so.2 is missing: $staging_root/xrt/lib/libxrt_driver_xdna.so.2"
  fi
else
  # No OCI build: smoke-check and package a supplied prebuilt bin tree.
  [[ -n "$GUFO_BIN_DIR" ]] || die "--skip-oci requires --bin-dir or GUFO_BIN_DIR (the engine root: bin/gufo, lib/gufo/*.so, lib/runtime/*.so* and xrt/)"
  [ -d "$GUFO_BIN_DIR" ] || die "GUFO_BIN_DIR is not a directory: $GUFO_BIN_DIR"
  staging_root="$(cd -- "$GUFO_BIN_DIR" && pwd)"
  staging_bin="$staging_root/bin"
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
  python3 - "$NFPM_CONFIG" "$rendered_config" "$RUNNER_VERSION" "$staging_bin" "$PIN_ROCM_VERSION" "$DOCKERFILE_DIR" <<'PY'
import json
import pathlib
import re
import sys

src_path, out_path, version, staging, pin_rocm_version, script_dir = sys.argv[1:7]
configuration = "rocm-gfx1151"
text = pathlib.Path(src_path).read_text()
text = text.replace("${RUNNER_VERSION:-0.1.0}", version)
text = text.replace("${RUNNER_VERSION}", version)
text = text.replace("$RUNNER_VERSION", version)
quoted_staging = json.dumps(staging.rstrip("/") + "/")
quoted_staging_plain = json.dumps(staging.rstrip("/"))
_staging_root = staging.rstrip("/")
if _staging_root.endswith("/bin"):
    _staging_root = _staging_root[:-4]
quoted_lib = json.dumps(_staging_root + "/lib/gufo/")
quoted_lib_plain = json.dumps(_staging_root + "/lib/gufo")
quoted_runtime = json.dumps(_staging_root + "/lib/runtime/")
quoted_runtime_plain = json.dumps(_staging_root + "/lib/runtime")
text, n1 = re.subn(r"""(?:"\./build/gufo/bin/"|'\./build/gufo/bin/'|\./build/gufo/bin/)""", lambda _m: quoted_staging, text)
text, n2 = re.subn(r"""(?:"\./build/gufo/bin"|'\./build/gufo/bin'|\./build/gufo/bin)""", lambda _m: quoted_staging_plain, text)
text, n3 = re.subn(r"""(?:"\./build/gufo/lib/gufo/"|'\./build/gufo/lib/gufo/'|\./build/gufo/lib/gufo/)""", lambda _m: quoted_lib, text)
text, n4 = re.subn(r"""(?:"\./build/gufo/lib/gufo"|'\./build/gufo/lib/gufo'|\./build/gufo/lib/gufo)(?=$|\s|,)""", lambda _m: quoted_lib_plain, text)
text, n5 = re.subn(r"""(?:"\./build/gufo/lib/runtime/"|'\./build/gufo/lib/runtime/'|\./build/gufo/lib/runtime/)""", lambda _m: quoted_runtime, text)
text, n6 = re.subn(r"""(?:"\./build/gufo/lib/runtime"|'\./build/gufo/lib/runtime'|\./build/gufo/lib/runtime)(?=$|\s|,)""", lambda _m: quoted_runtime_plain, text)
quoted_xrt = json.dumps(_staging_root + "/xrt/")
quoted_xrt_plain = json.dumps(_staging_root + "/xrt")
text, n8 = re.subn(r"""(?:"\./build/gufo/xrt/"|'\./build/gufo/xrt/'|\./build/gufo/xrt/)""", lambda _m: quoted_xrt, text)
text, n9 = re.subn(r"""(?:"\./build/gufo/xrt"|'\./build/gufo/xrt'|\./build/gufo/xrt)(?=$|\s|,)""", lambda _m: quoted_xrt_plain, text)
if n1 + n2 == 0 or n3 + n4 == 0 or n5 + n6 == 0 or n8 + n9 == 0:
    sys.stderr.write("ERROR: staging path placeholder ./build/gufo/bin, ./build/gufo/lib/gufo, ./build/gufo/lib/runtime or ./build/gufo/xrt not found in nfpm config\n")
    sys.exit(1)
text, n7 = re.subn(
    r"""(?:"\./runners/gufo/([^"]+)"|'\./runners/gufo/([^']+)'|\./runners/gufo/([^\s]+))""",
    lambda m: json.dumps(
        script_dir.rstrip("/") + "/" + next(g for g in m.groups() if g)
    ),
    text,
)
if n7 == 0:
    sys.stderr.write("ERROR: runner config path placeholder ./runners/gufo/ not found in nfpm config\n")
    sys.exit(1)
# Per-packager deps (verified with nfpm 2.49.2: overrides.depends
# replaces the base depends list): build each packager's list from the
# template's base depends and any existing overrides.depends, then add
# the required runtime deps. Declared for gufo (verified in
# docs/NOTES.md, R4): libgomp1/libgomp (gufo_core links
# OpenMP::OpenMP_CXX when find_package(OpenMP) finds it,
# CMakeLists.txt:527-554) and ffmpeg (gufo execs ffmpeg/ffprobe at
# runtime). ICU/libwebp/libopus and their non-system closure are
# bundled from the Ubuntu 24.04 build image into lib/runtime instead
# of versioned distro package dependencies (Ubuntu 26.04 ships ICU 78;
# the binary links ICU 74). XRT is NOT declared as a package
# dependency: the main binary does not link it (the NPU module dlopen's
# it on first NPU use) and no distribution package exists. The HIP
# runtime libraries come from the ROCm nightly base package, pulled in
# by the base depends entry. An existing overrides mapping is merged in
# place (unrelated packager settings preserved, no duplicate top-level
# keys); one is created only when absent.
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
# gufo execs ffmpeg/ffprobe at runtime (src/platform/os/process_posix.cpp,
# process.hpp GUFO_FFPROBE_EXECUTABLE): declare them for both packagers
# (deb package ffmpeg; rpm package ffmpeg likewise).
_required = {"deb": [_pin_deb, "libgomp1", "ffmpeg"], "rpm": [_pin_rpm, "libgomp", "ffmpeg"]}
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
    if configuration == "vulkan":
        _combined = [d for d in _combined if not _is_rocm_dep(d)]
    _final[_p] = _dedupe(_combined)
if configuration == "rocm-gfx1151":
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
if "./build/gufo/lib/gufo" in text:
    sys.stderr.write("ERROR: unrendered staging lib path placeholder in nfpm config\n")
    sys.exit(1)
if "./build/gufo/lib/runtime" in text:
    sys.stderr.write("ERROR: unrendered staging runtime path placeholder in nfpm config\n")
    sys.exit(1)
if "./build/gufo/xrt" in text:
    sys.stderr.write("ERROR: unrendered staging XRT path placeholder in nfpm config\n")
    sys.exit(1)
if "./build/gufo/bin" in text:
    sys.stderr.write("ERROR: unrendered staging path placeholder in nfpm config\n")
    sys.exit(1)
if "./runners/gufo/" in text:
    sys.stderr.write("ERROR: unrendered runner config path placeholder in nfpm config\n")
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
    produced_pkgs+=("$dest")
  done

  log "Packages:"
  for pkg in "${produced_pkgs[@]}"; do
    log "  $pkg"
  done
fi

log "Done."
