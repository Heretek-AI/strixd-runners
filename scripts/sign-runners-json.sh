#!/usr/bin/env bash
# Sign or verify runners.json with cosign (S-43 harness, prep slice).
#
# Safety posture (Depth-0 coordination, 2026-12-21): the catalog
# signing identity is a cross-repo contract with strixd S-16 and is
# NOT yet confirmed. This harness therefore:
#   * defaults to --dry-run (prints the plan, signs/verifies nothing);
#   * supports local-key signing/verifying (tests and local dry runs
#     only; never for publication);
#   * refuses keyless signing unless SIGNED_CATALOG_IDENTITY_CONFIRMED=1
#     is set by the calling workflow after Depth-0 confirmation;
#   * refuses keyless verification without an explicit identity
#     regexp + issuer (no identity is hardcoded here).
# Publication workflows (nightly-build.yml, promote-verified.yml)
# gain signing steps only after that confirmation; see
# docs/SIGNING.md for the proposal and wiring plan.
#
# Usage:
#   sign-runners-json.sh [options]
#     --file <path>            catalog JSON (default: runners.json)
#     --bundle <path>          bundle output/input (default: <file>.bundle)
#     --dry-run                print plan only (default when signing
#                              is requested without --key/--keyless)
#     --key <path>             sign with a local cosign private key (local/tests)
#     --keyless                sign keyless via GitHub OIDC (gated, see above)
#     --verify                 verify --file against --bundle
#     --verify-key <path>      verify with a local cosign public key
#     --identity-regexp <re>   expected keyless certificate identity (RE2)
#     --issuer <url>           expected OIDC issuer for keyless verify
#   COSIGN_BIN                 cosign binary (default: cosign)
#   COSIGN_PASSWORD            local private-key password (env:// supported by cosign)
set -euo pipefail

usage() {
  sed -n '2,31p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

FILE="runners.json"
BUNDLE=""
MODE="dry-run"
sign_key=""
verify_key=""
identity_regexp=""
issuer=""
COSIGN_BIN="${COSIGN_BIN:-cosign}"

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

while [ "$#" -gt 0 ]; do
  case "$1" in
  -h | --help)
    usage
    exit 0
    ;;
  --file)
    [ "$#" -ge 2 ] || die "--file needs a value"
    FILE="$2"
    shift 2
    ;;
  --bundle)
    [ "$#" -ge 2 ] || die "--bundle needs a value"
    BUNDLE="$2"
    shift 2
    ;;
  --dry-run)
    MODE="dry-run"
    shift
    ;;
  --key)
    [ "$#" -ge 2 ] || die "--key needs a value"
    MODE="sign-local"
    sign_key="$2"
    shift 2
    ;;
  --keyless)
    MODE="sign-keyless"
    shift
    ;;
  --verify)
    MODE="verify"
    shift
    ;;
  --verify-key)
    [ "$#" -ge 2 ] || die "--verify-key needs a value"
    verify_key="$2"
    shift 2
    ;;
  --identity-regexp)
    [ "$#" -ge 2 ] || die "--identity-regexp needs a value"
    identity_regexp="$2"
    shift 2
    ;;
  --issuer)
    [ "$#" -ge 2 ] || die "--issuer needs a value"
    issuer="$2"
    shift 2
    ;;
  *)
    die "unknown argument: $1"
    ;;
  esac
done

[ -n "$BUNDLE" ] || BUNDLE="${FILE}.bundle"

case "$MODE" in
dry-run)
  printf 'dry-run: would sign %s -> %s (no signing performed)\n' "$FILE" "$BUNDLE"
  printf 'dry-run: keyless publication signing requires SIGNED_CATALOG_IDENTITY_CONFIRMED=1 (see docs/SIGNING.md)\n'
  exit 0
  ;;
sign-local)
  command -v "$COSIGN_BIN" >/dev/null 2>&1 || die "cosign not found (set COSIGN_BIN)"
  [ -f "$FILE" ] || die "catalog not found: $FILE"
  [ -f "$sign_key" ] || die "signing key not found: $sign_key"
  tmpdir="$(mktemp -d)"
  trap 'rm -rf "$tmpdir"' EXIT
  config="$tmpdir/signing-config.json"
  "$COSIGN_BIN" signing-config create --out "$config" >/dev/null
  "$COSIGN_BIN" sign-blob --key "$sign_key" --signing-config "$config" \
    --bundle "$BUNDLE" "$FILE" >/dev/null
  printf 'signed (local key): %s -> %s\n' "$FILE" "$BUNDLE"
  ;;
sign-keyless)
  [ "${SIGNED_CATALOG_IDENTITY_CONFIRMED:-0}" = "1" ] ||
    die "keyless catalog signing is disabled until the S-43 identity is confirmed with Depth-0/strixd S-16 (set SIGNED_CATALOG_IDENTITY_CONFIRMED=1 only after confirmation)"
  command -v "$COSIGN_BIN" >/dev/null 2>&1 || die "cosign not found (set COSIGN_BIN)"
  [ -f "$FILE" ] || die "catalog not found: $FILE"
  "$COSIGN_BIN" sign-blob --bundle "$BUNDLE" "$FILE" >/dev/null
  printf 'signed (keyless): %s -> %s\n' "$FILE" "$BUNDLE"
  ;;
verify)
  # Identity arguments are validated before tool presence so a
  # missing identity fails with the actionable message everywhere.
  if [ -z "$verify_key" ]; then
    [ -n "$identity_regexp" ] || die "keyless verify requires --identity-regexp (no identity is hardcoded; confirmation pending)"
    [ -n "$issuer" ] || die "keyless verify requires --issuer"
  fi
  command -v "$COSIGN_BIN" >/dev/null 2>&1 || die "cosign not found (set COSIGN_BIN)"
  [ -f "$FILE" ] || die "catalog not found: $FILE"
  [ -f "$BUNDLE" ] || die "bundle not found: $BUNDLE"
  if [ -n "$verify_key" ]; then
    [ -f "$verify_key" ] || die "public key not found: $verify_key"
    # Local/offline bundles carry no transparency-log entry.
    "$COSIGN_BIN" verify-blob --key "$verify_key" --bundle "$BUNDLE" \
      --insecure-ignore-tlog=true "$FILE"
  else
    [ -n "$identity_regexp" ] || die "keyless verify requires --identity-regexp (no identity is hardcoded; confirmation pending)"
    [ -n "$issuer" ] || die "keyless verify requires --issuer"
    "$COSIGN_BIN" verify-blob --bundle "$BUNDLE" \
      --certificate-identity-regexp "$identity_regexp" \
      --certificate-oidc-issuer "$issuer" "$FILE"
  fi
  printf 'verified: %s against %s\n' "$FILE" "$BUNDLE"
  ;;
*)
  die "unknown mode: $MODE"
  ;;
esac
