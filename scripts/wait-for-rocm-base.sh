#!/usr/bin/env bash
# Wait until the shared ROCm nightly base OCI image tag is visible
# to the container engine (i.e. the `rocm-nightly-gfx1151` matrix
# leg of nightly-build.yml has pushed it).
#
# Why this exists: the nightly workflow builds the ROCm base leg
# and every `rocm-gfx1151` engine leg in one parallel matrix, but
# engine Dockerfiles layer on
# ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<rocm-version>
# (same-day tag) which only exists after the base leg pushes it.
# Without this gate every engine leg dies at `FROM` resolution
# (observed 2026-12-21..23: nightly red 3/3 runs, all channels
# null). Engine legs call this before dispatch when the base leg
# is part of the run's matrix; on reruns after a push the first
# probe already succeeds.
#
# Usage: wait-for-rocm-base.sh --tag <tag> [--max-attempts N]
#                                 [--interval-secs S]
#
# Environment:
#   IMAGE            OCI repository (default:
#                    ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151)
#   IMAGE_TAG        tag when --tag is not given
#   CONTAINER_ENGINE container CLI for `manifest inspect`
#                    (default: docker)
#
# Exit codes: 0 = tag visible, 1 = attempts exhausted,
# 2 = usage/validation error.
set -euo pipefail

IMAGE="${IMAGE:-ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151}"
CONTAINER_ENGINE="${CONTAINER_ENGINE:-docker}"
IMAGE_TAG="${IMAGE_TAG:-}"
max_attempts=120
interval_secs=60

usage() {
  cat >&2 <<'EOF'
Usage: wait-for-rocm-base.sh --tag <tag> [--max-attempts N] [--interval-secs S]

Polls `<container-engine> manifest inspect <image>:<tag>` until the
tag resolves or the attempt budget is exhausted. The caller must
already be logged in to the registry.
EOF
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

die_usage() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 2
}

while [ "$#" -gt 0 ]; do
  case "$1" in
  --tag)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --tag needs a value" >&2
      exit 2
    }
    IMAGE_TAG="$2"
    shift 2
    ;;
  --max-attempts)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --max-attempts needs a value" >&2
      exit 2
    }
    max_attempts="$2"
    shift 2
    ;;
  --interval-secs)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --interval-secs needs a value" >&2
      exit 2
    }
    interval_secs="$2"
    shift 2
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    echo "ERROR: unknown argument: $1" >&2
    usage
    exit 2
    ;;
  esac
done

[ -n "$IMAGE_TAG" ] || {
  echo "ERROR: --tag (or IMAGE_TAG) is required" >&2
  exit 2
}
[[ "$IMAGE_TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$ ]] ||
  die_usage "invalid OCI tag: $IMAGE_TAG"
if ! [[ "$max_attempts" =~ ^[0-9]+$ ]] || [ "$max_attempts" -lt 1 ]; then
  die_usage "--max-attempts must be a positive integer: $max_attempts"
fi
[[ "$interval_secs" =~ ^[0-9]+$ ]] ||
  die_usage "--interval-secs must be a non-negative integer: $interval_secs"
command -v "$CONTAINER_ENGINE" >/dev/null 2>&1 ||
  die "container engine not found: $CONTAINER_ENGINE (need docker or podman, or set CONTAINER_ENGINE)"

ref="$IMAGE:$IMAGE_TAG"
printf 'Waiting for %s (max %s attempts, %ss apart)...\n' "$ref" "$max_attempts" "$interval_secs"
attempt=1
while [ "$attempt" -le "$max_attempts" ]; do
  if "$CONTAINER_ENGINE" manifest inspect "$ref" >/dev/null 2>&1; then
    printf 'Found %s on attempt %s of %s.\n' "$ref" "$attempt" "$max_attempts"
    exit 0
  fi
  if [ "$attempt" -lt "$max_attempts" ]; then
    printf 'Not visible yet (attempt %s of %s); sleeping %ss...\n' "$attempt" "$max_attempts" "$interval_secs"
    sleep "$interval_secs"
  fi
  attempt=$((attempt + 1))
done

die "timed out waiting for $ref after $max_attempts attempts; the rocm-nightly-gfx1151 leg may have failed or may not be part of this run's matrix (rerun with force_all to include it)"
