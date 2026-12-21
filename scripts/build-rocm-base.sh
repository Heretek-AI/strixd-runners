#!/usr/bin/env bash
# Build the shared ROCm nightly base for Strix Halo (gfx1151):
#   * OCI image  ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<rocm-version>
#                (also tagged :nightly) from runners/rocm-nightly-gfx1151/Dockerfile
#   * .deb/.rpm  via nfpm from the same ROCm tree (package name
#                strixd-rocm-nightly-gfx1151, installed under
#                /opt/strixd/rocm/<version> with a `current` symlink)
# The ROCm version/URL come from scripts/resolve-rocm-nightly.sh
# unless overridden by ROCM_VERSION / ROCM_TARBALL_URL. See
# docs/NOTES.md for the verified nfpm env-expansion gotcha that is
# why an effective nfpm config is rendered before packaging.
#
# Environment:
#   ROCM_ARCH            target arch (default: gfx1151)
#   ROCM_VERSION         ROCm version override (default: resolver)
#   ROCM_TARBALL_URL     tarball URL override (default: resolver)
#   RESOLVE_ROCM_SCRIPT  resolver path (default: <repo>/scripts/resolve-rocm-nightly.sh)
#   BASE_IMAGE           OCI base image (default: Dockerfile default)
#   IMAGE                OCI repository (default: ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151)
#   IMAGE_TAG            OCI tag (default: ROCM_VERSION)
#   CONTAINER_ENGINE     docker or podman (default: auto-detect)
#   NFPM_BIN             nfpm binary (default: nfpm)
#   OUTPUT_DIR           package output dir (default: <repo>/dist)
#   ROCM_ROOTFS_DIR      pre-extracted ROCm tree to package (--skip-oci only)
#   PUSH=1               push OCI tags (same as --push)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
RESOLVE_ROCM_SCRIPT="${RESOLVE_ROCM_SCRIPT:-$SCRIPT_DIR/resolve-rocm-nightly.sh}"
ROCM_ARCH="${ROCM_ARCH:-gfx1151}"
NFPM_CONFIG="${NFPM_CONFIG:-$REPO_ROOT/runners/rocm-nightly-gfx1151/nfpm.yaml}"
DOCKERFILE_DIR="$REPO_ROOT/runners/rocm-nightly-gfx1151"
DEFAULT_STAGING_DIR="$REPO_ROOT/build/rocm-rootfs"
OUTPUT_DIR="${OUTPUT_DIR:-$REPO_ROOT/dist}"
IMAGE="${IMAGE:-ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151}"
NFPM_BIN="${NFPM_BIN:-nfpm}"

push=false
skip_oci=false
skip_packages=false
[ "${PUSH:-0}" = "1" ] && push=true

usage() {
  cat <<'EOF'
Usage: build-rocm-base.sh [options]

Builds the strixd-rocm-nightly-gfx1151 OCI image and .deb/.rpm
packages (via nfpm) for the resolved AMD TheRock ROCm nightly.

Options:
  --push               Push OCI tags to the registry (requires prior login)
  --skip-oci           Skip the OCI build; package from ROCM_ROOTFS_DIR
                       or by downloading/extracting the tarball locally
  --skip-packages      Skip .deb/.rpm packaging (OCI build only)
  --output-dir <dir>   Package output directory (default: dist/)
  --image <ref>        OCI repository (default: ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151)
  --tag <tag>          OCI tag (default: resolved ROCM_VERSION)
  -h, --help           Show this help

Environment: ROCM_ARCH, ROCM_VERSION, ROCM_TARBALL_URL,
RESOLVE_ROCM_SCRIPT, BASE_IMAGE, IMAGE_tag via --tag/IMAGE_TAG,
CONTAINER_ENGINE, NFPM_BIN, OUTPUT_DIR, ROCM_ROOTFS_DIR, PUSH=1.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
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
  --output-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --output-dir needs a value" >&2; exit 2
    }
    OUTPUT_DIR="$2"
    shift 2
    ;;
  --image)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --image needs a value" >&2; exit 2
    }
    IMAGE="$2"
    shift 2
    ;;
  --tag)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --tag needs a value" >&2; exit 2
    }
    IMAGE_TAG="$2"
    shift 2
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

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}
log() { printf '%s\n' "$*"; }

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

# --- Resolve ROCm version/URL (environment overrides win) ---
if [ -z "${ROCM_VERSION:-}" ] || [ -z "${ROCM_TARBALL_URL:-}" ]; then
  [ -x "$RESOLVE_ROCM_SCRIPT" ] || die "resolver not executable: $RESOLVE_ROCM_SCRIPT"
  rocm_json="$("$RESOLVE_ROCM_SCRIPT" "$ROCM_ARCH")"
  if [ -z "${ROCM_VERSION:-}" ]; then
    ROCM_VERSION="$(printf '%s' "$rocm_json" | jq -r '.version // empty')"
  fi
  if [ -z "${ROCM_TARBALL_URL:-}" ]; then
    ROCM_TARBALL_URL="$(printf '%s' "$rocm_json" | jq -r '.url // empty')"
  fi
fi
[ -n "${ROCM_VERSION:-}" ] || die "could not determine ROCM_VERSION"
if [ -z "${ROCM_TARBALL_URL:-}" ]; then
  # Canonical filename pattern verified from resolver output (docs/NOTES.md).
  ROCM_TARBALL_URL="https://nightly.repo.amd.com/rocm/core/tarball/therock-dist-linux-$ROCM_ARCH-$ROCM_VERSION.tar.gz"
fi
[[ "$ROCM_VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._+~-]*$ ]] || die "invalid ROCM_VERSION: $ROCM_VERSION"
case "$ROCM_VERSION" in
*..* | *"-tests-"*) die "invalid ROCM_VERSION: $ROCM_VERSION" ;;
esac
case "$ROCM_TARBALL_URL" in
https://*) : ;;
*) die "ROCM_TARBALL_URL must be https: $ROCM_TARBALL_URL" ;;
esac
case "$ROCM_TARBALL_URL" in
*"-tests-"*) die "refusing -tests- tarball: $ROCM_TARBALL_URL" ;;
esac

IMAGE_TAG="${IMAGE_TAG:-$ROCM_VERSION}"
log "ROCm version: $ROCM_VERSION"
log "ROCm tarball: $ROCM_TARBALL_URL"
log "OCI image:    $IMAGE:$IMAGE_TAG"

workdir="$(mktemp -d)"
container_id=""
cleanup() {
  if [ -n "$container_id" ] && [ -n "${ENGINE:-}" ]; then
    "$ENGINE" rm -f "$container_id" >/dev/null 2>&1 || true
  fi
  rm -rf "$workdir"
}
trap cleanup EXIT

# Absolute output dir (nfpm wants an existing directory for -t).
mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"

# --- OCI build (and staging the ROCm tree for packaging) ---
mkdir -p "$DEFAULT_STAGING_DIR"
DEFAULT_STAGING_DIR="$(cd -- "$DEFAULT_STAGING_DIR" && pwd)"
staging_dir="$DEFAULT_STAGING_DIR"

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

  build_args=(
    --build-arg "ROCM_TARBALL_URL=$ROCM_TARBALL_URL"
    --build-arg "ROCM_VERSION=$ROCM_VERSION"
  )
  if [ -n "${BASE_IMAGE:-}" ]; then
    build_args+=(--build-arg "BASE_IMAGE=$BASE_IMAGE")
  fi

  log "Building OCI image with $ENGINE ..."
  "$ENGINE" build "${build_args[@]}" \
    -t "$IMAGE:$IMAGE_TAG" \
    -t "$IMAGE:nightly" \
    "$DOCKERFILE_DIR"

  if [ "$push" = true ]; then
    log "Pushing $IMAGE:$IMAGE_TAG and $IMAGE:nightly ..."
    "$ENGINE" push "$IMAGE:$IMAGE_TAG"
    if [ "$IMAGE_TAG" != "nightly" ]; then
      "$ENGINE" push "$IMAGE:nightly"
    fi
  fi

  if [ "$skip_packages" = false ]; then
    case "$staging_dir" in
    "$REPO_ROOT"/build/rocm-rootfs) rm -rf -- "$staging_dir" ;;
    *) die "refusing to replace unexpected staging dir: $staging_dir" ;;
    esac
    mkdir -p "$staging_dir"
    container_id="$("$ENGINE" create "$IMAGE:$IMAGE_TAG")"
    log "Copying /opt/strixd/rocm/$ROCM_VERSION out of the built image ..."
    "$ENGINE" cp "$container_id:/opt/strixd/rocm/$ROCM_VERSION/." "$staging_dir/"
    "$ENGINE" rm -f "$container_id" >/dev/null
    container_id=""
    [ -n "$(ls -A "$staging_dir")" ] || die "staged ROCm tree is empty: $staging_dir"
  fi
else
  # No OCI build: package a supplied tree or download+extract locally,
  # mirroring the Dockerfile (--strip-components=1 into the version dir).
  if [ -n "${ROCM_ROOTFS_DIR:-}" ]; then
    [ -d "$ROCM_ROOTFS_DIR" ] || die "ROCM_ROOTFS_DIR is not a directory: $ROCM_ROOTFS_DIR"
    staging_dir="$(cd -- "$ROCM_ROOTFS_DIR" && pwd)"
    [ -n "$(ls -A "$staging_dir")" ] || die "ROCM_ROOTFS_DIR is empty: $staging_dir"
    log "Packaging supplied ROCm tree: $staging_dir"
  elif [ "$skip_packages" = false ]; then
    command -v curl >/dev/null 2>&1 || die "curl is required to download the ROCm tarball"
    command -v tar >/dev/null 2>&1 || die "tar is required to extract the ROCm tarball"
    case "$staging_dir" in
    "$REPO_ROOT"/build/rocm-rootfs) rm -rf -- "$staging_dir" ;;
    *) die "refusing to replace unexpected staging dir: $staging_dir" ;;
    esac
    mkdir -p "$staging_dir"
    log "Downloading and extracting ROCm tarball locally ..."
    curl --proto '=https' --proto-redir '=https' -fsSL "$ROCM_TARBALL_URL" | tar -xz -C "$staging_dir" --strip-components=1
    [ -n "$(ls -A "$staging_dir")" ] || die "extracted ROCm tree is empty: $staging_dir"
  fi
fi

# --- .deb/.rpm via nfpm ---
if [ "$skip_packages" = false ]; then
  command -v "$NFPM_BIN" >/dev/null 2>&1 || die "nfpm not found (NFPM_BIN=$NFPM_BIN); install nfpm to package"

  rendered_config="$workdir/nfpm.yaml"
  # nfpm expands ${VAR} only in `version:` and never uses ${VAR:-def}
  # syntax, and expands nothing in contents.src/dst (docs/NOTES.md).
  # Render the effective config with the concrete version + staging path.
  python3 - "$NFPM_CONFIG" "$rendered_config" "$ROCM_VERSION" "$staging_dir" <<'PY'
import pathlib
import sys

src_path, out_path, version, staging = sys.argv[1:5]
text = pathlib.Path(src_path).read_text()
text = text.replace("${ROCM_VERSION:-0.0.0}", version)
text = text.replace("${ROCM_VERSION}", version)
text = text.replace("$ROCM_VERSION", version)
text = text.replace("./build/rocm-rootfs/", staging.rstrip("/") + "/")
text = text.replace("./build/rocm-rootfs", staging.rstrip("/"))
if "${ROCM_VERSION" in text or "$ROCM_VERSION" in text:
    sys.stderr.write("ERROR: unrendered ROCM_VERSION placeholder in nfpm config\n")
    sys.exit(1)
if version not in text:
    sys.stderr.write("ERROR: ROCm version missing from rendered nfpm config\n")
    sys.exit(1)
pathlib.Path(out_path).write_text(text)
PY

  for packager in deb rpm; do
    log "Packaging .${packager} via nfpm ..."
    "$NFPM_BIN" package -f "$rendered_config" -p "$packager" -t "$OUTPUT_DIR/"
  done

  found_deb="$(find "$OUTPUT_DIR" -maxdepth 1 -name "*$ROCM_VERSION*.deb" -print -quit)"
  found_rpm="$(find "$OUTPUT_DIR" -maxdepth 1 -name "*$ROCM_VERSION*.rpm" -print -quit)"
  [ -n "$found_deb" ] || die "no .deb produced in $OUTPUT_DIR"
  [ -n "$found_rpm" ] || die "no .rpm produced in $OUTPUT_DIR"
  log "Packages:"
  log "  $found_deb"
  log "  $found_rpm"
fi

log "Done."
