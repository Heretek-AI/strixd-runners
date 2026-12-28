#!/usr/bin/env bash
# Build the llama.cpp Runner for AMD Strix Halo (gfx1151) from pinned,
# checksum-verified upstream archives (issue #245):
#   * OCI image  ghcr.io/heretek-ai/strixd-runner-llama-cpp:<tag>
#                from runners/llama-cpp/Dockerfile (ubuntu:24.04 base,
#                no ROCm base image layer)
#   * .deb/.rpm  via nfpm (package strixd-runner-llama-cpp, installed
#                under /opt/strixd/runners/llama-cpp/bin plus attribution
#                under .../share/licenses/llama-cpp)
#
# Pins live in runners/llama-cpp/release.json and are verified by
# fetch_release.py before unpacking:
#   * rocm-gfx1151: lemonade-sdk/llamacpp-rocm b1420 gfx1151 zip
#                   (flat layout, bundles its own ROCm runtime)
#   * vulkan:       ggml-org/llama.cpp b13731 Ubuntu Vulkan tar.gz
# Both archives carry llama.cpp 3c13a6e30951f860e91391cc898ed1407daa3c73
# (build 13731). The gfx1151 archive is self-contained and does not
# depend on strixd-rocm-nightly-gfx1151; see docs/NOTES.md.
#
# Environment: CONFIGURATION (rocm-gfx1151|vulkan), RUNNER_VERSION,
# BASE_IMAGE, IMAGE, IMAGE_TAG, CONTAINER_ENGINE, NFPM_BIN, NFPM_CONFIG,
# OUTPUT_DIR, LLAMA_BIN_DIR, PUSH=1.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DOCKERFILE_DIR="$SCRIPT_DIR"
NFPM_CONFIG="${NFPM_CONFIG:-$SCRIPT_DIR/nfpm.yaml}"
OUTPUT_DIR="${OUTPUT_DIR:-$REPO_ROOT/dist}"
IMAGE="${IMAGE:-ghcr.io/heretek-ai/strixd-runner-llama-cpp}"
NFPM_BIN="${NFPM_BIN:-nfpm}"
CONFIGURATION="${CONFIGURATION:-rocm-gfx1151}"
BASE_IMAGE="${BASE_IMAGE:-ubuntu:24.04}"
LLAMA_BIN_DIR="${LLAMA_BIN_DIR:-}"
IMAGE_TAG="${IMAGE_TAG:-}"
RUNNER_VERSION="${RUNNER_VERSION:-}"
runner_version_explicit=false
[[ -n "$RUNNER_VERSION" ]] && runner_version_explicit=true
push=false
skip_oci=false
skip_packages=false
[[ "${PUSH:-0}" = "1" ]] && push=true

usage() {
  cat <<'EOF'
Usage: build.sh [options]

Builds the llama.cpp Runner OCI image and .deb/.rpm packages (via nfpm)
for rocm-gfx1151 (pinned lemonade-sdk/llamacpp-rocm gfx1151 archive,
bundled ROCm runtime) or vulkan (pinned ggml-org/llama.cpp Ubuntu Vulkan
archive). fetch_release.py downloads and verifies the pinned archives
inside the Docker build; --skip-oci packages a supplied flat bin tree
after the same layout check and smoke tests.

Options:
  --configuration <name>  rocm-gfx1151 or vulkan (default: rocm-gfx1151)
  --runner-version <v>    Runner version (see version rules below)
  --bin-dir <dir>         prebuilt flat bin tree holding llama-server,
                          llama-cli, LICENSE and bundled libraries
                          (--skip-oci packaging path)
  --output-dir <dir>      Package output directory (default: dist/);
                          packages land in <dir>/<configuration>/
  --image <ref>           OCI repository (default: ghcr.io/heretek-ai/strixd-runner-llama-cpp)
  --tag <tag>             OCI tag (default: <sanitized-version>-<configuration>)
  --push                  Push the OCI tag to the registry (requires prior login)
  --skip-oci              Skip the OCI build; smoke-check and package the
                          tree from --bin-dir / LLAMA_BIN_DIR instead
  --skip-packages         Skip .deb/.rpm packaging (OCI build only)
  -h, --help              Show this help

The pinned archive is the source of truth: there is no --upstream-ref,
ROCm resolver, or source compile path. Update release.json, PROVENANCE.md
and tests together to move to a newer upstream release.

Version rules: RUNNER_VERSION wins as-is; otherwise 0.1.0. A leading v is
stripped before a digit; characters outside [A-Za-z0-9.+~-] map to '-';
the result must start with a digit and contain no '..', whitespace, '/' or
'\'. OCI tags map '+'/'~' and other invalid characters to '-' (max 128).
EOF
}

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '%s\n' "$*"; }

# Push with bounded retries: GHCR intermittently returns "unknown blob"
# mid-push; a failed push must not discard the built image.
push_image() {
  local attempt=1
  while true; do
    if "$ENGINE" push "$1"; then
      return 0
    fi
    if [[ "$attempt" -ge 3 ]]; then
      die "push failed after 3 attempts: $1"
    fi
    log "push attempt $attempt failed for $1; retrying in $((attempt * 10))s ..."
    sleep $((attempt * 10))
    attempt=$((attempt + 1))
  done
}

need() { [[ "$#" -ge 2 ]] || { echo "ERROR: $1 needs a value" >&2; exit 2; }; }
while [[ "$#" -gt 0 ]]; do
  case "$1" in
  --configuration) need "$1" "$@"; CONFIGURATION="$2"; shift 2 ;;
  --configuration=*) CONFIGURATION="${1#*=}"; shift ;;
  --runner-version) need "$1" "$@"; RUNNER_VERSION="$2"; runner_version_explicit=true; shift 2 ;;
  --runner-version=*) RUNNER_VERSION="${1#*=}"; runner_version_explicit=true; shift ;;
  --bin-dir) need "$1" "$@"; LLAMA_BIN_DIR="$2"; shift 2 ;;
  --bin-dir=*) LLAMA_BIN_DIR="${1#*=}"; shift ;;
  --output-dir) need "$1" "$@"; OUTPUT_DIR="$2"; shift 2 ;;
  --output-dir=*) OUTPUT_DIR="${1#*=}"; shift ;;
  --image) need "$1" "$@"; IMAGE="$2"; shift 2 ;;
  --image=*) IMAGE="${1#*=}"; shift ;;
  --tag) need "$1" "$@"; IMAGE_TAG="$2"; shift 2 ;;
  --tag=*) IMAGE_TAG="${1#*=}"; shift ;;
  --push) push=true; shift ;;
  --skip-oci) skip_oci=true; shift ;;
  --skip-packages) skip_packages=true; shift ;;
  -h | --help) usage; exit 0 ;;
  *) echo "ERROR: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

command -v python3 >/dev/null 2>&1 || die "python3 is required but not found in PATH"
[[ -f "$NFPM_CONFIG" ]] || die "nfpm config not found: $NFPM_CONFIG"
[[ -f "$DOCKERFILE_DIR/Dockerfile" ]] || die "Dockerfile not found in: $DOCKERFILE_DIR"
for required_file in release.json fetch_release.py render_nfpm.py PROVENANCE.md smoke.sh; do
  [[ -f "$DOCKERFILE_DIR/$required_file" ]] || die "$required_file not found in: $DOCKERFILE_DIR"
done
[[ -f "$REPO_ROOT/THIRD_PARTY_NOTICES.md" ]] || die "THIRD_PARTY_NOTICES.md not found in: $REPO_ROOT"
[[ -d "$REPO_ROOT/licenses" ]] || die "licenses directory not found in: $REPO_ROOT"
if [[ "$skip_oci" = true ]] && [[ "$skip_packages" = true ]]; then
  die "--skip-oci and --skip-packages together leave nothing to do"
fi
if [[ "$push" = true ]] && [[ "$skip_oci" = true ]]; then
  die "--push requires the OCI build (remove --skip-oci)"
fi

case "$CONFIGURATION" in
rocm-gfx1151 | vulkan) ;;
rocm-gfx1150) die "unsupported configuration: rocm-gfx1150 (pinned archive only provides gfx1151; supported: rocm-gfx1151, vulkan)" ;;
*) die "unknown configuration: $CONFIGURATION (expected rocm-gfx1151 or vulkan)" ;;
esac
[[ -n "$BASE_IMAGE" ]] || die "BASE_IMAGE must not be empty"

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

if [[ "$runner_version_explicit" = true ]]; then
  version_candidate="$RUNNER_VERSION"
else
  version_candidate="0.1.0"
fi
RUNNER_VERSION="$(sanitize_runner_version "$version_candidate")"

if [[ -z "$IMAGE_TAG" ]]; then
  bare_tag="$(printf '%s' "$RUNNER_VERSION" | sed -E 's/[^A-Za-z0-9._-]+/-/g')"
  IMAGE_TAG="$(printf '%s-%s' "$bare_tag" "$CONFIGURATION")"
fi
if [[ "$skip_oci" = false ]]; then
  [[ "$IMAGE_TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$ ]] || die "invalid OCI IMAGE_TAG: $IMAGE_TAG"
fi

log "Configuration:  $CONFIGURATION"
log "Runner version: $RUNNER_VERSION"
log "OCI image:      $IMAGE:$IMAGE_TAG"

workdir="$(mktemp -d)"
container_id=""
ENGINE=""
cleanup() {
  if [[ -n "$container_id" ]] && [[ -n "$ENGINE" ]]; then
    "$ENGINE" rm -f "$container_id" >/dev/null 2>&1 || true
  fi
  rm -rf "$workdir"
}
trap cleanup EXIT
mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"

staging_root="$workdir/llama-cpp"
bin_stage="$staging_root/bin"
share_stage="$staging_root/share"

if [[ "$skip_oci" = false ]]; then
  if [[ -n "${CONTAINER_ENGINE:-}" ]]; then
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
  log "Base image:     $BASE_IMAGE"
  build_args=(
    --build-arg "CONFIGURATION=$CONFIGURATION"
    --build-arg "BASE_IMAGE=$BASE_IMAGE"
    --build-arg "RUNNER_VERSION=$RUNNER_VERSION"
  )
  log "Building OCI image with $ENGINE ..."
  # Context is the repo root so THIRD_PARTY_NOTICES.md/licenses/ land in the image.
  "$ENGINE" build -f "$DOCKERFILE_DIR/Dockerfile" "${build_args[@]}" \
    -t "$IMAGE:$IMAGE_TAG" "$REPO_ROOT"
  log "Smoke-checking $IMAGE:$IMAGE_TAG in a container ..."
  "$ENGINE" run --rm --entrypoint bash \
    -v "$DOCKERFILE_DIR/smoke.sh:/tmp/llama-cpp-smoke.sh:ro" \
    "$IMAGE:$IMAGE_TAG" /tmp/llama-cpp-smoke.sh
  if [[ "$push" = true ]]; then
    log "Pushing $IMAGE:$IMAGE_TAG ..."
    push_image "$IMAGE:$IMAGE_TAG"
  fi
  if [[ "$skip_packages" = false ]]; then
    mkdir -p "$bin_stage" "$share_stage"
    container_id="$("$ENGINE" create "$IMAGE:$IMAGE_TAG")"
    log "Copying /opt/strixd/runners/llama-cpp/{bin,share}/ out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/runners/llama-cpp/bin/." "$bin_stage/"
    "$ENGINE" cp "$container_id:/opt/strixd/runners/llama-cpp/share/." "$share_stage/"
    "$ENGINE" rm -f "$container_id" >/dev/null
    container_id=""
    [[ -x "$bin_stage/llama-server" ]] || die "staged llama-server is missing or not executable: $bin_stage/llama-server"
  fi
else
  [[ -n "$LLAMA_BIN_DIR" ]] || die "--skip-oci requires --bin-dir or LLAMA_BIN_DIR (a flat bin dir holding llama-server)"
  [[ -d "$LLAMA_BIN_DIR" ]] || die "LLAMA_BIN_DIR is not a directory: $LLAMA_BIN_DIR"
  bin_stage="$(cd -- "$LLAMA_BIN_DIR" && pwd)"
  python3 "$DOCKERFILE_DIR/fetch_release.py" \
    --configuration "$CONFIGURATION" \
    --release "$DOCKERFILE_DIR/release.json" \
    --check-tree "$bin_stage"
  log "Packaging supplied bin dir: $bin_stage"
  if [[ "$skip_packages" = false ]]; then
    mkdir -p "$share_stage/licenses/llama-cpp/licenses"
    cp "$DOCKERFILE_DIR/PROVENANCE.md" "$share_stage/licenses/llama-cpp/PROVENANCE.md"
    cp "$REPO_ROOT/THIRD_PARTY_NOTICES.md" "$share_stage/licenses/llama-cpp/THIRD_PARTY_NOTICES.md"
    cp "$REPO_ROOT/licenses/llama.cpp-MIT.txt" \
      "$REPO_ROOT/licenses/llamacpp-rocm-MIT.txt" \
      "$share_stage/licenses/llama-cpp/licenses/"
  fi
  bash "$DOCKERFILE_DIR/smoke.sh" \
    --bin-dir "$bin_stage" \
    --attribution-dir "$share_stage/licenses/llama-cpp"
fi

if [[ "$skip_packages" = false ]]; then
  command -v "$NFPM_BIN" >/dev/null 2>&1 || die "nfpm not found (NFPM_BIN=$NFPM_BIN); install nfpm to package"
  rendered_config="$workdir/nfpm.yaml"
  python3 "$DOCKERFILE_DIR/render_nfpm.py" \
    --version "$RUNNER_VERSION" \
    --bin-dir "$bin_stage" \
    --share-dir "$share_stage" \
    --configuration "$CONFIGURATION" <"$NFPM_CONFIG" >"$rendered_config"
  pkg_stage="$workdir/packages"
  mkdir -p "$pkg_stage"
  # Both configurations share the nfpm package name/version; namespace
  # outputs per configuration so conventional filenames cannot collide.
  dest_dir="$OUTPUT_DIR/$CONFIGURATION"
  mkdir -p "$dest_dir"
  produced_pkgs=()
  for packager in deb rpm; do
    log "Packaging .${packager} via nfpm ..."
    pkg_dir="$pkg_stage/$packager"
    mkdir -p "$pkg_dir"
    "$NFPM_BIN" package -f "$rendered_config" -p "$packager" -t "$pkg_dir/"
    pkg_file="$(find "$pkg_dir" -maxdepth 1 -type f -name "*.${packager}" -print -quit)"
    [[ -n "$pkg_file" ]] || die "no .${packager} produced by nfpm"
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
