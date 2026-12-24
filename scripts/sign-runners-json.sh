#!/usr/bin/env bash
# Sign or verify runners.json with cosign (S-43).
#
# The catalog signing identity is CONFIRMED (2026-12-21, Depth-0/
# user decision; amended 2026-12-22 to the Fulcio URI SAN form,
# matching strixd#110 ca2392e; see docs/SIGNING.md): keyless cosign
# bundles, issuer https://token.actions.githubusercontent.com,
# identities https://github.com/Heretek-AI/strixd-runners/
# .github/workflows/<workflow>@refs/heads/main for
# nightly-build.yml and promote-verified.yml. cosign matches
# --certificate-identity against the Fulcio certificate SAN,
# which Fulcio sets to the GitHub job-workflow URL.
# This harness:
#   * defaults to --dry-run (prints the plan, signs/verifies nothing);
#   * supports local-key signing/verifying (tests only, never for
#     publication);
#   * signs keyless only when --keyless is passed explicitly
#     (SIGNED_CATALOG_IDENTITY_CONFIRMED=0 acts as a kill-switch);
#   * verifies keyless against the confirmed identity by default
#     (overridable via --identity-regexp/--issuer or env).
#
# Usage:
#   sign-runners-json.sh [options]
#     --file <path>            catalog JSON (default: runners.json)
#     --bundle <path>          bundle output/input (default: <file>.bundle)
#     --dry-run                print plan only (default when signing
#                              is requested without --key/--keyless)
#     --key <path>             sign with a local cosign private key (local/tests)
#     --keyless                sign keyless via GitHub OIDC (kill-switch via env)
#     --verify                 verify --file against --bundle
#     --verify-key <path>      verify with a local cosign public key
#     --identity-regexp <re>   expected keyless identity (RE2; default: confirmed allowlist)
#     --issuer <url>           expected OIDC issuer (default: GitHub Actions)
#   COSIGN_BIN                 cosign binary (default: cosign)
#   COSIGN_PASSWORD            local private-key password (env:// supported by cosign)
set -euo pipefail

usage() {
  sed -n '2,35p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

FILE="runners.json"
BUNDLE=""
MODE="dry-run"
sign_key=""
verify_key=""
identity_regexp="${COSIGN_IDENTITY_REGEXP:-^https://github\.com/Heretek-AI/strixd-runners/\.github/workflows/(nightly-build|promote-verified)\.yml@refs/heads/main$}"
issuer="${COSIGN_ISSUER:-https://token.actions.githubusercontent.com}"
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
  printf 'dry-run: pass --keyless to sign (confirmed identity, see docs/SIGNING.md)\n'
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
    --yes --bundle "$BUNDLE" "$FILE" >/dev/null
  printf 'signed (local key): %s -> %s\n' "$FILE" "$BUNDLE"
  ;;
sign-keyless)
  [ "${SIGNED_CATALOG_IDENTITY_CONFIRMED:-1}" != "0" ] ||
    die "keyless catalog signing refused: SIGNED_CATALOG_IDENTITY_CONFIRMED=0 kill-switch is set"
  command -v "$COSIGN_BIN" >/dev/null 2>&1 || die "cosign not found (set COSIGN_BIN)"
  [ -f "$FILE" ] || die "catalog not found: $FILE"
  # --yes: skip cosign's interactive confirmation prompt (it
  # declines on EOF stdin in CI; nightly run 51478673794 died
  # here after upload succeeded).
  "$COSIGN_BIN" sign-blob --yes --bundle "$BUNDLE" "$FILE" >/dev/null
  printf 'signed (keyless): %s -> %s\n' "$FILE" "$BUNDLE"
  ;;
verify)
  if [ -z "$verify_key" ] && [ "${SIGNED_CATALOG_IDENTITY_CONFIRMED:-1}" = "0" ]; then
    die "keyless verify refused: SIGNED_CATALOG_IDENTITY_CONFIRMED=0 kill-switch is set"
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
    [ -n "$identity_regexp" ] || die "keyless verify requires --identity-regexp"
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
