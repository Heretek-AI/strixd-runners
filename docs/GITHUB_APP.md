# GitHub App for unattended registry landing

Nightly and promotion runs cannot push to protected `main` directly
(and the org blocks `GITHUB_TOKEN` PR creation), so
`scripts/land-registry-change.sh` lands `runners.json` +
`runners.json.bundle` via a bot branch, PR and auto-merge using a
GitHub App installation token. Without the App configured, the
workflow still publishes releases and signs the catalog, then pushes
the landing branch and fails loudly with a manual PR link; nothing is
silently skipped.

Set up one App once per GitHub account/org that owns
`Heretek-AI/strixd-runners`.

## 1. Create the App

1. Open GitHub **Settings → Developer settings → GitHub Apps → New
   GitHub App** (for an organization: the organization's settings,
   e.g. `https://github.com/organizations/Heretek-AI/settings/apps/new`).
2. Fill in:
   - **GitHub App name**: e.g. `strixd-runners-landing` (must be unique
     across GitHub; append a suffix if taken).
   - **Homepage URL**: `https://github.com/Heretek-AI/strixd-runners`
   - **Webhook**: uncheck **Active** (this App is push-only; no webhook
     receiver is needed).
3. **Repository permissions** (only these two need write):
   - **Contents**: Read and write — push the landing branch and commit.
   - **Pull requests**: Read and write — open the PR and enable
     auto-merge.
   - Leave everything else at **No access** (Metadata: Read-only is
     automatic).
4. **Where can this app be installed?** Choose **Only on this
   account** (or the organization).
5. Click **Create GitHub App**.
6. On the App's settings page, copy the **App ID** (a number, not the
   client ID).
7. Scroll to **Private keys → Generate a private key**. A `.pem` file
   downloads; keep it out of git and delete stray copies after storing
   it in GitHub secrets.

## 2. Install the App on the repository

1. On the App settings page open **Install App** (left sidebar).
2. Choose the `Heretek-AI` account/organization.
3. Select **Only select repositories** → `Heretek-AI/strixd-runners`.
4. Click **Install**.

> The workflow mints a short-lived installation token with
> `actions/create-github-app-token` v3.5.0 (SHA-pinned in
> `.github/workflows/nightly-build.yml` and `promote-verified.yml`)
> and requests scoped `permission-contents: write` +
> `permission-pull-requests: write`; it does not need the
> installation ID in repository settings.

## 3. Configure repository variable and secret

In `Heretek-AI/strixd-runners` → **Settings → Secrets and variables →
Actions**:

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `APP_ID` | the numeric App ID from step 1.6 |
| Secret | `APP_PRIVATE_KEY` | the full `.pem` contents, including the `-----BEGIN ... KEY-----` / `-----END ... KEY-----` lines |

Or with the `gh` CLI:

```sh
gh variable set APP_ID --repo Heretek-AI/strixd-runners --body "<APP_ID>"
gh secret set APP_PRIVATE_KEY --repo Heretek-AI/strixd-runners < path/to/app.private-key.pem
```

The landing step is gated on `vars.APP_ID != ''`. When both are set it
also checks the App can read the repo through `gh api /user` (to pick
the bot login for commit authorship).

> **Repository prerequisite — Allow auto-merge:** in
> `Heretek-AI/strixd-runners` → **Settings → General → Pull Requests**,
> enable **Allow auto-merge** (`gh api -X PATCH repos/Heretek-AI/strixd-runners -F allow_auto_merge=true`).
> `scripts/land-registry-change.sh` opens the bot PR and runs
> `gh pr merge --auto --merge`; without this setting the PR is created
> but landing exits with `GraphQL: Auto merge is not allowed for this
> repository (enablePullRequestAutoMerge)`.

## 4. Verify

1. Run the nightly workflow (**Actions → Nightly build → Run
   workflow** or `gh workflow run nightly-build.yml --repo
   Heretek-AI/strixd-runners --ref main`).
2. In the `publish` job, confirm:
   - **Mint landing token (GitHub App, optional)** succeeds.
   - **Land runners.json via protected-branch PR** pushes
     `refs/heads/nightly/<release-tag>`, opens a PR titled
     `chore(runners): nightly update <release-tag>` and enables
     auto-merge.
3. The ruleset (`keep summer safe`) still requires the PR, the
   `hygiene / No machine-local paths` check, and resolved review
   threads; auto-merge completes once those pass. `runners.json` and
   the updated signature bundle land together, signed by the trusted
   workflow identity.

If the App credentials are missing or invalid, the publish job prints
the exact manual PR steps (`https://github.com/Heretek-AI/strixd-runners/pull/new/<branch>`)
and exits non-zero; the release itself is already published, and the
`pages` job is independent of landing and still runs (issue #6).

## Rotation and revocation

- Generate a new private key on the App settings page, update
  `APP_PRIVATE_KEY`, then delete the old key.
- Revoke access immediately by uninstalling the App or deleting the
  key; the workflow falls back to the loud manual-landing path.
- Minimum permissions stay **Contents: write** and **Pull requests:
  write**; do not grant Actions or Workflows write.
