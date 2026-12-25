#!/usr/bin/env bash
# Compare upstream HEAD/tag and the AMD TheRock ROCm nightly against
# runners.json and emit a GitHub Actions matrix (JSON array on stdout)
# containing only the changed targets.
#
# A target is "changed" when:
#   * its channels.nightly is null/missing, or does not match the
#     current upstream HEAD sha / latest release tag (object form:
#     .sha/.commit/.head/.upstream_sha/.commit_sha against HEAD sha,
#     else .tag/.tag_name/.version/.release/.upstream_tag against the
#     latest tag — and, since R6, `version` may also hold the HEAD sha
#     itself when the nightly was built from an untagged commit; see
#     docs/NOTES.md), or
#   * (rocm-gfx1151 configuration / the ROCm base itself) the resolved
#     ROCm nightly version differs from .rocm_base.channels.nightly.
# Fetch failures degrade to "changed" (with a warning on stderr) so a
# matrix is always emitted; see docs/NOTES.md for the channel shape.
#
# Environment:
#   RUNNERS_JSON          runners.json path (default: <repo>/runners.json)
#   ONBOARDING_RUNNERS_JSON  pending onboarding entries (default:
#                         <repo>/scripts/onboarding-runners.json) built
#                         once before admission into runners.json; entries
#                         whose id already exists in runners.json are skipped
#   GITHUB_API_BASE       API base (default: https://api.github.com)
#   GH_TOKEN/GITHUB_TOKEN optional bearer token for the GitHub API
#   ROCM_ARCH             ROCm target arch (default: .rocm_base.target)
#   RESOLVE_ROCM_SCRIPT   resolver path (default: <repo>/scripts/resolve-rocm-nightly.sh)
#
# All diagnostics go to stderr; stdout is only the JSON array.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
RUNNERS_JSON="${RUNNERS_JSON:-$REPO_ROOT/runners.json}"
ONBOARDING_RUNNERS_JSON="${ONBOARDING_RUNNERS_JSON:-$REPO_ROOT/scripts/onboarding-runners.json}"
GITHUB_API_BASE="${GITHUB_API_BASE:-https://api.github.com}"
RESOLVE_ROCM_SCRIPT="${RESOLVE_ROCM_SCRIPT:-$SCRIPT_DIR/resolve-rocm-nightly.sh}"

usage() {
  cat >&2 <<'EOF'
Usage: check-upstream-changes.sh [--help]

Compares upstream HEAD/tag and the ROCm nightly against runners.json
and prints a JSON array (GitHub Actions matrix) of changed targets.

Environment: RUNNERS_JSON, ONBOARDING_RUNNERS_JSON, GITHUB_API_BASE,
GH_TOKEN/GITHUB_TOKEN, ROCM_ARCH, RESOLVE_ROCM_SCRIPT (see script header).
EOF
}

for arg in "$@"; do
  case "$arg" in
  -h | --help)
    usage
    exit 0
    ;;
  *)
    echo "ERROR: unknown argument: $arg" >&2
    usage
    exit 2
    ;;
  esac
done

warn() { printf 'WARN: %s\n' "$*" >&2; }
die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

command -v jq >/dev/null 2>&1 || die "jq is required but not found in PATH"
command -v curl >/dev/null 2>&1 || die "curl is required but not found in PATH"
command -v python3 >/dev/null 2>&1 || die "python3 is required but not found in PATH"
[ -f "$RUNNERS_JSON" ] || die "runners.json not found: $RUNNERS_JSON"
jq empty "$RUNNERS_JSON" 2>/dev/null || die "runners.json is not valid JSON: $RUNNERS_JSON"

ROCM_ARCH="${ROCM_ARCH:-$(jq -r '.rocm_base.target // "gfx1151"' "$RUNNERS_JSON")}"

# --- Resolve the current ROCm nightly (non-fatal on failure) ---
rocm_version=""
rocm_url=""
rocm_filename=""
if [ -x "$RESOLVE_ROCM_SCRIPT" ]; then
  rocm_rc=0
  if command -v timeout >/dev/null 2>&1; then
    rocm_json="$(timeout --kill-after=5 45 "$RESOLVE_ROCM_SCRIPT" "$ROCM_ARCH" 2>/dev/null)" || rocm_rc=$?
  else
    rocm_json="$("$RESOLVE_ROCM_SCRIPT" "$ROCM_ARCH" 2>/dev/null)" || rocm_rc=$?
  fi
  if [ "$rocm_rc" -eq 0 ] && [ -n "$rocm_json" ] && jq -e 'type == "object"' >/dev/null 2>&1 <<<"$rocm_json"; then
    rocm_version="$(printf '%s' "$rocm_json" | jq -r '.version // empty')"
    rocm_url="$(printf '%s' "$rocm_json" | jq -r '.url // empty')"
    rocm_filename="$(printf '%s' "$rocm_json" | jq -r '.filename // empty')"
  else
    warn "ROCm resolver failed or timed out for arch=$ROCM_ARCH (exit=$rocm_rc); treating ROCm as changed"
  fi
else
  warn "resolver not executable: $RESOLVE_ROCM_SCRIPT; treating ROCm as changed"
fi

# ROCm changed?
rocm_nightly_type="$(jq -r '.rocm_base.channels.nightly | type' "$RUNNERS_JSON")"
rocm_changed=true
if [ "$rocm_nightly_type" = "string" ]; then
  rocm_nightly_val="$(jq -r '.rocm_base.channels.nightly' "$RUNNERS_JSON")"
  [ -n "$rocm_version" ] && [ "$rocm_nightly_val" = "$rocm_version" ] && rocm_changed=false
elif [ "$rocm_nightly_type" = "object" ]; then
  rocm_nightly_val="$(jq -r '.rocm_base.channels.nightly | (.version // .rocm_version // .tag // .release // empty)' "$RUNNERS_JSON")"
  if [ -n "$rocm_nightly_val" ] && [ -n "$rocm_version" ] && [ "$rocm_nightly_val" = "$rocm_version" ]; then
    rocm_changed=false
  fi
fi

# --- GitHub API helpers (cached per repo) ---
declare -A UPSTREAM_SHA=()
declare -A UPSTREAM_TAG=()
declare -A UPSTREAM_DONE=()

gh_get() {
  # $1 = url; prints body on HTTP 2xx, returns 1 otherwise.
  local url="$1" tmp code
  tmp="$(mktemp)"
  local -a auth=()
  local token="${GH_TOKEN:-${GITHUB_TOKEN:-}}"
  if [ -n "$token" ]; then
    auth=(-H "Authorization: Bearer $token")
  fi
  code="$(curl -sSL --max-time 30 \
    -A 'strixd-runners-check-upstream' \
    -H 'Accept: application/vnd.github+json' \
    -H 'X-GitHub-Api-Version: 2022-11-28' \
    "${auth[@]}" \
    -o "$tmp" -w '%{http_code}' "$url" 2>/dev/null || printf '000')"
  if [[ "$code" == 2* ]]; then
    cat "$tmp"
    rm -f "$tmp"
    return 0
  fi
  warn "GitHub API $url returned HTTP $code"
  rm -f "$tmp"
  return 1
}

fetch_upstream() {
  # $1 = owner/repo; fills UPSTREAM_SHA/UPSTREAM_TAG (empty on failure)
  local repo="$1"
  [ -n "${UPSTREAM_DONE[$repo]:-}" ] && return 0
  UPSTREAM_DONE[$repo]=1
  UPSTREAM_SHA[$repo]=""
  UPSTREAM_TAG[$repo]=""
  local body
  if body="$(gh_get "$GITHUB_API_BASE/repos/$repo/commits/HEAD")"; then
    UPSTREAM_SHA[$repo]="$(printf '%s' "$body" | jq -r '.sha // empty' 2>/dev/null || true)"
  fi
  if body="$(gh_get "$GITHUB_API_BASE/repos/$repo/releases/latest")"; then
    UPSTREAM_TAG[$repo]="$(printf '%s' "$body" | jq -r '.tag_name // empty' 2>/dev/null || true)"
  fi
}

matrix_tmp="$(mktemp)"
trap 'rm -f "$matrix_tmp"' EXIT

emit_entry() {
  # Args arrive via globals set by the caller (jq reads env vars).
  jq -cn \
    --arg id "$entry_id" \
    --arg engine "$entry_engine" \
    --argjson upstream_repo "$entry_upstream_repo" \
    --arg configuration "$entry_configuration" \
    --arg recipe_dir "$entry_recipe_dir" \
    --argjson upstream_sha "$entry_upstream_sha" \
    --argjson upstream_tag "$entry_upstream_tag" \
    --argjson rocm_version_entry "$entry_rocm_version" \
    --argjson rocm_url_entry "$entry_rocm_url" \
    --argjson rocm_filename_entry "$entry_rocm_filename" \
    '{id: $id, engine: $engine, upstream_repo: $upstream_repo,
		  configuration: $configuration, recipe_dir: $recipe_dir,
		  upstream_sha: $upstream_sha, upstream_tag: $upstream_tag,
		  rocm_version: $rocm_version_entry, rocm_url: $rocm_url_entry,
		  rocm_filename: $rocm_filename_entry}' >>"$matrix_tmp"
}

json_or_null() {
  # $1 = string value (may be empty) -> JSON string or null
  if [ -n "$1" ]; then
    jq -cn --arg v "$1" '$v'
  else
    printf 'null'
  fi
}

# --- ROCm base target ---
if [ "$rocm_changed" = true ]; then
  entry_id="rocm-nightly-$ROCM_ARCH"
  entry_engine="rocm-nightly-$ROCM_ARCH"
  entry_upstream_repo="null"
  entry_configuration="rocm-gfx1151"
  entry_recipe_dir="runners/rocm-nightly-$ROCM_ARCH"
  entry_upstream_sha="null"
  entry_upstream_tag="null"
  entry_rocm_version="$(json_or_null "$rocm_version")"
  entry_rocm_url="$(json_or_null "$rocm_url")"
  entry_rocm_filename="$(json_or_null "$rocm_filename")"
  emit_entry
fi

# --- Runner targets ---
runner_count="$(jq -r '.runners | type as $t | if $t == "array" then length else -1 end' "$RUNNERS_JSON")"
[ "$runner_count" -ge 0 ] || die ".runners must be an array in $RUNNERS_JSON"

i=0
while [ "$i" -lt "$runner_count" ]; do
  id="$(jq -r ".runners[$i].id // empty" "$RUNNERS_JSON")"
  engine="$(jq -r ".runners[$i].engine // empty" "$RUNNERS_JSON")"
  repo="$(jq -r ".runners[$i].upstream_repo // empty" "$RUNNERS_JSON")"
  configuration="$(jq -r ".runners[$i].configuration // empty" "$RUNNERS_JSON")"
  recipe_dir="$(jq -r ".runners[$i].recipe_dir // empty" "$RUNNERS_JSON")"
  [ -n "$id" ] || die "runners[$i] is missing .id"

  upstream_sha=""
  upstream_tag=""
  if [ -n "$repo" ]; then
    fetch_upstream "$repo"
    upstream_sha="${UPSTREAM_SHA[$repo]:-}"
    upstream_tag="${UPSTREAM_TAG[$repo]:-}"
  fi

  nightly_type="$(jq -r ".runners[$i].channels.nightly | type" "$RUNNERS_JSON")"
  upstream_changed=true
  if [ "$nightly_type" = "string" ]; then
    nightly_val="$(jq -r ".runners[$i].channels.nightly" "$RUNNERS_JSON")"
    if { [ -n "$upstream_sha" ] && [ "$nightly_val" = "$upstream_sha" ]; } ||
      { [ -n "$upstream_tag" ] && [ "$nightly_val" = "$upstream_tag" ]; }; then
      upstream_changed=false
    fi
  elif [ "$nightly_type" = "object" ]; then
    nightly_sha="$(jq -r ".runners[$i].channels.nightly | (.sha // .commit // .head // .upstream_sha // .commit_sha // empty)" "$RUNNERS_JSON")"
    nightly_tag="$(jq -r ".runners[$i].channels.nightly | (.tag // .tag_name // .version // .release // .upstream_tag // empty)" "$RUNNERS_JSON")"
    if [ -n "$nightly_sha" ]; then
      [ -n "$upstream_sha" ] && [ "$nightly_sha" = "$upstream_sha" ] && upstream_changed=false
    elif [ -n "$nightly_tag" ]; then
      # `version` may hold the latest tag OR the HEAD sha (R6 nightly
      # convention: untagged engines record the built commit sha in
      # `version`). Match either; a mismatch on both stays changed.
      if { [ -n "$upstream_tag" ] && [ "$nightly_tag" = "$upstream_tag" ]; } ||
        { [ -n "$upstream_sha" ] && [ "$nightly_tag" = "$upstream_sha" ]; }; then
        upstream_changed=false
      fi
    fi
  fi

  changed="$upstream_changed"
  if { [ "$configuration" = "rocm-gfx1151" ] || [ "$configuration" = "rocm-gfx1151-npu" ]; } && [ "$rocm_changed" = true ]; then
    changed=true
  fi

  if [ "$changed" = true ]; then
    entry_id="$id"
    entry_engine="$engine"
    entry_upstream_repo="$(json_or_null "$repo")"
    entry_configuration="$configuration"
    entry_recipe_dir="$recipe_dir"
    entry_upstream_sha="$(json_or_null "$upstream_sha")"
    entry_upstream_tag="$(json_or_null "$upstream_tag")"
    entry_rocm_version="$(json_or_null "$rocm_version")"
    entry_rocm_url="$(json_or_null "$rocm_url")"
    entry_rocm_filename="$(json_or_null "$rocm_filename")"
    emit_entry
  fi
  i=$((i + 1))
done

# --- Onboarding targets (not yet admitted to runners.json) ---
# Built once before registry admission; publish admits them into
# runners.json with the populated nightly triple and signs the catalog.
onboarding_count=0
if [ -f "$ONBOARDING_RUNNERS_JSON" ]; then
  jq empty "$ONBOARDING_RUNNERS_JSON" 2>/dev/null || die "onboarding runners file is not valid JSON: $ONBOARDING_RUNNERS_JSON"
  onboarding_count="$(jq -r 'if type == "array" then length else -1 end' "$ONBOARDING_RUNNERS_JSON")"
  [ "$onboarding_count" -ge 0 ] || die "onboarding runners file must be a JSON array: $ONBOARDING_RUNNERS_JSON"
fi
i=0
while [ "$i" -lt "$onboarding_count" ]; do
  id="$(jq -r ".[$i].id // empty" "$ONBOARDING_RUNNERS_JSON")"
  engine="$(jq -r ".[$i].engine // empty" "$ONBOARDING_RUNNERS_JSON")"
  repo="$(jq -r ".[$i].upstream_repo // empty" "$ONBOARDING_RUNNERS_JSON")"
  configuration="$(jq -r ".[$i].configuration // empty" "$ONBOARDING_RUNNERS_JSON")"
  recipe_dir="$(jq -r ".[$i].recipe_dir // empty" "$ONBOARDING_RUNNERS_JSON")"
  for field in id engine repo configuration recipe_dir; do
    [ -n "${!field}" ] || die "onboarding entry [$i] is missing $field"
  done
  i=$((i + 1))
  if jq -e --arg id "$id" '.runners | any(.id == $id)' "$RUNNERS_JSON" >/dev/null; then
    continue
  fi
  fetch_upstream "$repo"
  upstream_sha="${UPSTREAM_SHA[$repo]:-}"
  upstream_tag="${UPSTREAM_TAG[$repo]:-}"
  entry_id="$id"
  entry_engine="$engine"
  entry_upstream_repo="$(json_or_null "$repo")"
  entry_configuration="$configuration"
  entry_recipe_dir="$recipe_dir"
  entry_upstream_sha="$(json_or_null "$upstream_sha")"
  entry_upstream_tag="$(json_or_null "$upstream_tag")"
  entry_rocm_version="$(json_or_null "$rocm_version")"
  entry_rocm_url="$(json_or_null "$rocm_url")"
  entry_rocm_filename="$(json_or_null "$rocm_filename")"
  emit_entry
done

if [ -s "$matrix_tmp" ]; then
  jq -s '.' "$matrix_tmp"
else
  printf '[]\n'
fi
