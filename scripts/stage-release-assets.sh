#!/usr/bin/env bash
# Stage per-target release assets for the dated GitHub Release
# (nightly-build.yml publish job).
#
# Layout: each target's .deb and .rpm are staged as SEPARATE
# assets named `<target-id>-<package-filename>` (e.g.
# `llama-cpp-rocm-gfx1151-strixd-runner-llama-cpp_1.2.0_amd64.deb`).
# Prefixing with the target id keeps same-basename
# configurations of one Engine from colliding on the release.
#
# Why not one tarball per target (the pre-2026-12-23 shape)?
# GitHub caps release assets at < 2 GiB, and an engine's deb+rpm pair
# can exceed that (the pre-#245 llama-cpp ROCm pair was ~2.2 GiB; run
# 51413462784 died at upload with HTTP 422). Each package individually
# must stay under the cap (llama-cpp now uses zstd compression; see
# docs/NOTES.md). The published nightly URL in runners.json
# names the .deb asset — the exact file whose SHA-256 the
# channel records — so one-URL consumers (the Tier Store
# downloader + `verify_artifact_sha256`) work unchanged.
#
# Usage: stage-release-assets.sh --pkg-dir <dir> --out-dir <dir>
# Environment: PKG_DIR, OUT_DIR.
set -euo pipefail

PKG_DIR="${PKG_DIR:-}"
OUT_DIR="${OUT_DIR:-}"

usage() {
  cat >&2 <<'EOF'
Usage: stage-release-assets.sh --pkg-dir <dir> --out-dir <dir>

Stages <target-id>-<package>.{deb,rpm} assets under --out-dir.
EOF
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

while [ "$#" -gt 0 ]; do
  case "$1" in
  --pkg-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --pkg-dir needs a value" >&2; exit 2
    }
    PKG_DIR="$2"
    shift 2
    ;;
  --out-dir)
    [ "$#" -ge 2 ] || {
      echo "ERROR: --out-dir needs a value" >&2; exit 2
    }
    OUT_DIR="$2"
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

[ -n "$PKG_DIR" ] || die "--pkg-dir (or PKG_DIR) is required"
[ -n "$OUT_DIR" ] || die "--out-dir (or OUT_DIR) is required"
[ -d "$PKG_DIR" ] || die "package directory not found: $PKG_DIR"

mkdir -p "$OUT_DIR"

staged=0
for d in "$PKG_DIR"/packages-*; do
  [ -d "$d" ] || continue
  base="$(basename -- "$d")"
  target="${base#packages-}"
  deb_count="$(find "$d" -maxdepth 2 -type f -name '*.deb' | wc -l | tr -d ' ')"
  if [ "$deb_count" -ne 1 ]; then
    die "expected exactly one .deb under $d, found $deb_count"
  fi
  while IFS= read -r -d '' pkg; do
    size="$(stat -c %s "$pkg")"
    # GitHub rejects release assets >= 2 GiB (HTTP 422). Refuse
    # here, naming the asset, instead of dying mid-upload.
    if [ "$size" -ge 2147483648 ]; then
      die "asset ${target}-$(basename -- "$pkg") is $size bytes (>= 2 GiB GitHub release cap); recompress (nfpm zstd) or split the package"
    fi
    cp -- "$pkg" "$OUT_DIR/${target}-$(basename -- "$pkg")"
    echo "staged ${target}-$(basename -- "$pkg") ($size bytes)"
  done < <(find "$d" -type f \( -name '*.deb' -o -name '*.rpm' \) -print0 | sort -z)
  staged=$((staged + 1))
done

[ "$staged" -gt 0 ] || die "no packages-* directories found under $PKG_DIR"
find "$OUT_DIR" -maxdepth 1 -type f | sort
