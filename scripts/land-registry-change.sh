#!/usr/bin/env bash
# Land a runners.json (+ bundle) change on protected main (issue #6).
#
# main is ruleset-protected ("keep summer safe": PR required +
# `hygiene / No machine-local paths` check + thread resolution).
# Direct pushes are rejected (GH013), and PRs authored by commits
# from the workflow GITHUB_TOKEN never trigger required checks
# (GitHub suppresses Actions for bot-authored PR heads), so the
# landing identity matters:
#
#   * With LANDING_TOKEN set (a GitHub App installation token),
#     the branch commit is authored by the App: PR creation works
#     regardless of the org "Actions can create PRs" setting,
#     required checks run, and auto-merge lands unattended.
#   * Without it, the script pushes the branch and prints the
#     exact manual steps (open the PR as a human so checks run,
#     then merge). It exits non-zero so the workflow run is loud,
#     never silently green.
#
# Usage (env-driven, mirroring sibling scripts):
#   RELEASE_TAG=<tag> COMMIT_SUBJECT="..." BRANCH_PREFIX=nightly \
#     scripts/land-registry-change.sh
# Environment:
#   GH_TOKEN / LANDING_TOKEN  token for push + PR (LANDING_TOKEN wins)
#   RELEASE_TAG               nightly tag (branch nightly/<tag>)
#   BRANCH_PREFIX             branch prefix (default: nightly)
#   COMMIT_SUBJECT            commit/PR title (default derived)
#   ACTOR_NAME / ACTOR_EMAIL  commit identity overrides
set -euo pipefail

BRANCH_PREFIX="${BRANCH_PREFIX:-nightly}"
RELEASE_TAG="${RELEASE_TAG:-}"
ACTOR_NAME="${ACTOR_NAME:-github-actions[bot]}"
ACTOR_EMAIL="${ACTOR_EMAIL:-41898282+github-actions[bot]@users.noreply.github.com}"
TOKEN="${LANDING_TOKEN:-${GH_TOKEN:-}}"

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[ -n "$TOKEN" ] || die "GH_TOKEN/LANDING_TOKEN is required"
[ -n "$RELEASE_TAG" ] || die "RELEASE_TAG is required"

if [ -z "$(git status --porcelain -- runners.json runners.json.bundle)" ]; then
  echo "::notice::runners.json and bundle unchanged; nothing to land."
  exit 0
fi

# With an App token, author as the App so GitHub treats the PR
# head as a real actor (checks run; PR creation permitted).
if [ -n "${LANDING_TOKEN:-}" ]; then
  app_slug="$(gh api /user --jq .slug 2>/dev/null || true)"
  if [ -n "$app_slug" ]; then
    ACTOR_NAME="${app_slug}[bot]"
    ACTOR_EMAIL="${ACTOR_NAME}@users.noreply.github.com"
  fi
fi

branch="${BRANCH_PREFIX}/${RELEASE_TAG}"
subject="${COMMIT_SUBJECT:-chore(runners): nightly update ${RELEASE_TAG}}"

git config user.name "$ACTOR_NAME"
git config user.email "$ACTOR_EMAIL"
git add runners.json runners.json.bundle
# NOTE: no [skip ci] marker — it suppresses Actions on the PR
# head, including the required hygiene check the ruleset
# demands (PRs #44/#46 stalled exactly on this).
git commit --signoff -m "$subject"
git push "https://x-access-token:${TOKEN}@github.com/${GITHUB_REPOSITORY}.git" HEAD:"refs/heads/${branch}"

if [ -z "${LANDING_TOKEN:-}" ]; then
  # Workflow-token PRs from bot-authored commits would never run
  # the required hygiene check; fail loudly with manual steps
  # instead of opening an unmergeable PR silently.
  cat >&2 <<EOF
ERROR: no LANDING_TOKEN (GitHub App) configured; branch ${branch} pushed but not landed.
Open the PR manually as a human so required checks run, then merge:
  https://github.com/${GITHUB_REPOSITORY}/pull/new/${branch}
Or provision APP_ID/APP_PRIVATE_KEY secrets for unattended landing
(see docs/NOTES.md, protected-branch landing).
EOF
  exit 1
fi

GH_TOKEN="$TOKEN" gh pr create --base main --head "$branch" \
  --title "$subject" \
  --body "Automated registry update for ${RELEASE_TAG} (runners.json + signature bundle), landed via scripts/land-registry-change.sh."
GH_TOKEN="$TOKEN" gh pr merge "$branch" --auto --merge
