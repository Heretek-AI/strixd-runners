#!/usr/bin/env bash
# S-76 signed one-line bootstrap for strixd on Debian/Ubuntu (APT).
#
# Adds the GPG-signed strixd package repository (signed-by keyring; the
# signer fingerprint is pinned below and verified before installing the
# keyring), then installs the `strixd` core package (plus an optional
# runner package via --runner). No untrusted-repository option is ever written.
#
# Usage:
#   curl -fsSL https://heretek-ai.github.io/strixd-runners/install.sh | sudo bash
#   sudo bash install.sh [--dry-run] [--channel nightly] [--runner <name>]
#
# --dry-run prints the planned actions without changing the system and
# does not require root. Packages themselves are verified by apt from
# the signed InRelease/Release.gpg repository metadata.
set -euo pipefail

REPO_URL="https://heretek-ai.github.io/strixd-runners"
EXPECTED_KEY_FPR="7F50FDB068975D3AE939DD353A519E42A0332B16"
KEYRING="/etc/apt/keyrings/strixd-nightly.gpg"
SOURCES_LIST="/etc/apt/sources.list.d/strixd-nightly.list"
CHANNEL="nightly"
RUNNER=""
DRY_RUN=0

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: install.sh [--dry-run] [--channel <nightly>] [--runner <name>]

Adds the GPG-signed strixd APT repository and installs the strixd
package. Supported OS: Debian/Ubuntu on x86_64 (amd64).

Options:
  --dry-run             Print the planned actions; change nothing.
  --channel <name>      APT suite to configure (default: nightly).
  --runner <name>       Also install one runner package:
                        libosmos, project-maya, gufo,
                        crucible-strix-halo, llama-cpp, llama-cpp-rocm,
                        llama-cpp-vulkan.
  -h, --help            Show this help.
EOF
}

while [[ "$#" -gt 0 ]]; do
  case "$1" in
  --dry-run)
    DRY_RUN=1
    shift
    ;;
  --channel)
    [[ "$#" -ge 2 ]] || die "--channel requires a value"
    CHANNEL="$2"
    shift 2
    ;;
  --runner)
    [[ "$#" -ge 2 ]] || die "--runner requires a value"
    RUNNER="$2"
    shift 2
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    usage >&2
    die "unknown argument: $1"
    ;;
  esac
done

case "$CHANNEL" in
nightly) ;;
stable)
  die "channel stable is not published yet; use --channel nightly"
  ;;
*)
  die "unsupported channel: $CHANNEL (expected nightly)"
  ;;
esac

OS_RELEASE_FILE="${STRIXD_OS_RELEASE_FILE:-/etc/os-release}"
if [[ -r "$OS_RELEASE_FILE" ]]; then
  # shellcheck disable=SC1090,SC1091
  . "$OS_RELEASE_FILE"
else
  die "cannot read ${OS_RELEASE_FILE}; Debian or Ubuntu is required"
fi
case " ${ID:-} " in
*" debian "* | *" ubuntu "*) ;;
*) die "unsupported OS: ${ID:-unknown} (Debian or Ubuntu is required)" ;;
esac
case "$(uname -m)" in
x86_64) ;;
*) die "unsupported architecture: $(uname -m) (amd64 is required)" ;;
esac

PACKAGES=(strixd)
if [[ -n "$RUNNER" ]]; then
  case "$RUNNER" in
  libosmos) PACKAGES+=("strixd-runner-libosmos") ;;
  project-maya) PACKAGES+=("strixd-runner-project-maya") ;;
  gufo) PACKAGES+=("strixd-runner-gufo") ;;
  crucible-strix-halo) PACKAGES+=("strixd-runner-crucible-strix-halo") ;;
  llama-cpp | llama-cpp-rocm | llama-cpp-vulkan)
    PACKAGES+=("strixd-runner-llama-cpp")
    ;;
  *) die "unknown runner: $RUNNER" ;;
  esac
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  cat <<EOF
[dry-run] strixd signed bootstrap (no changes made)
  repository: ${REPO_URL}/apt ${CHANNEL} main (signed-by ${KEYRING})
  pinned key fingerprint: ${EXPECTED_KEY_FPR}
  keyring:    curl ${REPO_URL}/strixd-nightly.asc -> verify fingerprint -> ${KEYRING}
  sources:    deb [signed-by=${KEYRING}] ${REPO_URL}/apt ${CHANNEL} main -> ${SOURCES_LIST}
  commands:   apt-get update
              DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ${PACKAGES[*]}
EOF
  exit 0
fi

[[ "$(id -u)" -eq 0 ]] || die "must run as root (use: sudo bash install.sh)"

missing=()
for cmd in apt-get curl gpg; do
  command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
done
if [[ "${#missing[@]}" -gt 0 ]]; then
  DEBIAN_FRONTEND=noninteractive apt-get update -o Acquire::Retries=3
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates curl gnupg
fi

tmp="$(mktemp -d)"
chmod 0700 "$tmp"
cleanup() {
  rm -rf "$tmp"
}
trap cleanup EXIT

curl_opts=(-fsSL --proto '=https' --proto-redir '=https' --max-time 60 --retry 2)
curl "${curl_opts[@]}" "${REPO_URL}/strixd-nightly.asc" -o "$tmp/key.asc"
got_fpr="$(gpg --batch --with-colons --show-keys "$tmp/key.asc" 2>/dev/null |
  awk -F: '$1 == "fpr" { print $10; exit }')"
[[ "$got_fpr" == "$EXPECTED_KEY_FPR" ]] || die \
  "repository key fingerprint mismatch: got ${got_fpr:-none}, expected ${EXPECTED_KEY_FPR}"

gpg --batch --yes --dearmor --output "$tmp/keyring.gpg" "$tmp/key.asc"
install -d -m 0755 /etc/apt/keyrings
install -m 0644 "$tmp/keyring.gpg" "$KEYRING"
printf 'deb [signed-by=%s] %s/apt %s main\n' \
  "$KEYRING" "$REPO_URL" "$CHANNEL" >"$tmp/strixd.list"
install -m 0644 "$tmp/strixd.list" "$SOURCES_LIST"

DEBIAN_FRONTEND=noninteractive apt-get update -o Acquire::Retries=3
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${PACKAGES[@]}"
command -v strixd >/dev/null 2>&1 || die "strixd binary was not installed"
printf 'Installed from signed strixd repository: %s\n' "${PACKAGES[*]}"
