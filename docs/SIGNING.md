# Catalog signing (S-43) — identity CONFIRMED 2026-12-21, amended 2026-12-22

Status: **confirmed 2026-12-21 by Depth-0/user decision** as the
single program signing identity, per-workflow subjects variant;
**amended 2026-12-22 to the Fulcio URI SAN form** (user decision
2026-12-22, merging strixd#110 with the divergence recorded):
cosign matches `--certificate-identity` against the Fulcio
certificate SAN — which Fulcio sets to the GitHub job-workflow
URL — not the OIDC `repo:` subject claim (strixd#110 commit
`ca2392e` rationale; cosign 3.1.7 `--help` confirms the
certificate-identity values are URIs). Identities:
`https://github.com/Heretek-AI/strixd-runners/.github/workflows/nightly-build.yml@refs/heads/main`
and `.../promote-verified.yml@refs/heads/main` (exact
per-workflow allowlist, independent revocation), issuer
`https://token.actions.githubusercontent.com`, cosign 3.1.7
keyless `sign-blob --bundle` (SHA-pinned installer). Bundle is attached to dated nightly
releases AND committed beside `runners.json`; promotion equality
holds across report == nightly == signed manifest. Core S-16
(strixd#41) uses the same identity pattern/bundle format
(`release.yml` subject); Depth-0 relayed this confirmation to
the strixd lead. Wiring landed in nightly-build/promote-verified
(sign + self-verify before the bot commit; harness gate flipped:
keyless allowed after explicit `--keyless`,
`SIGNED_CATALOG_IDENTITY_CONFIRMED=0` kill-switch retained). The
first real signed publish still waits for the first populated
nightly channel (publication gate) — no publish is fabricated.
The harness (`scripts/sign-runners-json.sh`) remains dry-run by
default.

## Confirmed identity (keyless cosign / Sigstore)

- Tool: cosign `sign-blob --bundle <file>.bundle <file>` (bundles
  only; no legacy `.sig`/`.crt` pair), Rekor transparency log
  entry included in the bundle (SET survives certificate expiry).
- Keyless vs pinned key: **keyless** (GitHub Actions OIDC). No
  signing secret to custody or rotate; the bundle is verifiable
  offline against the Fulcio chain + Rekor entry.
- Issuer (OIDC): `https://token.actions.githubusercontent.com`
- Identity allowlist (per-workflow, exact Fulcio URI SANs):
  - `https://github.com/Heretek-AI/strixd-runners/.github/workflows/nightly-build.yml@refs/heads/main`
  - `https://github.com/Heretek-AI/strixd-runners/.github/workflows/promote-verified.yml@refs/heads/main`
  - `https://github.com/Heretek-AI/strixd-runners/.github/workflows/verified-gate.yml@refs/heads/main`
    (signs `strixd.verified-gate.v1` gate reports from the hardware gate;
    never `runners.json`)
  Self-verify pins each workflow's own identity exactly
  (`--identity-regexp` anchored to that one SAN); the harness
  default and the watchdog use the two-subject regexp.
- Shared vs per-workflow: the two identities above share issuer
  and tooling but are distinct, so either workflow can be
  revoked independently.
- Rotation: identity is bound to workflow file path + ref.
  Renaming/moving a workflow is a rotation event: update the
  verifier allowlist first, then the workflow. Revocation:
  remove the subject from the verifier allowlist (core) and/or
  disable the workflow; already-published bundles remain
  historically verifiable via their Rekor entries.
- Pinning: cosign installer pinned by version + SHA-256 in CI
  (3.1.7: amd64 `51c91de4…`, arm64 `c84ae4e7…` — computed from
  the release artifacts, same house style as nfpm/actionlint).

## What gets signed, and where (wired 2026-12-21)

1. Nightly publish job: after `check-publication-gate.py
   --require-populated` and the `runners.json` nightly updates,
   run `scripts/sign-runners-json.sh --keyless` with
   `SIGNED_CATALOG_IDENTITY_CONFIRMED=1`, self-verify with the
   pinned identity, then bot-commit `runners.json` +
   `runners.json.bundle` together and attach the bundle to the
   dated nightly release.
2. Promote-verified workflow: same sign+verify after the
   promotion update, before the bot commit. Promotion equality
   must then hold across report == nightly == signed manifest
   sha256 (the signature binds the exact bytes promoted).
3. Verified gate workflow (#244): `.github/workflows/verified-gate.yml`
   runs on the self-hosted Strix Halo hardware runner, executes
   `scripts/run-verified-gate.py` (KFD gfx topology check + live
   loopback chat completion + correctness probe), writes the
   canonical `strixd.verified-gate.v1` report, signs it keyless with
   cosign (pinned `verified-gate.yml@refs/heads/main` identity), and
   uploads artifact `verified-gate-<runner_id>` containing
   `gate-report.json` + `gate-report.json.bundle`. Promote accepts
   only a successful main-branch dispatch run of that workflow
   (`gate_run_id`), downloads the artifact via GitHub API (never an
   arbitrary URL), verifies the detached bundle before trusting any
   field, and promotes exactly the gated digest. Populated `verified`
   channels are additionally guarded in CI: `runners.json.bundle`
   must verify against the manifest (pinned
   nightly-build/promote-verified identity allowlist) or direct edits
   fail `check-publication-gate.py` / `check-runners-consistency.py`.
3. Core verifier (strixd-owned, S-16/S-43): registry/downloader
   verifies the bundle **before parsing** `runners.json`
   (`cosign verify-blob --bundle … --certificate-identity-regexp
   '…' --certificate-oidc-issuer
   https://token.actions.githubusercontent.com`), refusing on
   missing/mismatched bundle. Until core lands that, runners-side
   CI verifies any tracked bundle when present.

## Harness behavior (post-confirmation)

- Default: `--dry-run` prints the plan; nothing is signed.
- `--key <private-key>`: local-key signing (tests/local only,
  empty transparency-log signing config; never for publication).
- `--keyless`: signs with the confirmed identity;
  `SIGNED_CATALOG_IDENTITY_CONFIRMED=0` is a kill-switch that
  refuses both keyless signing and keyless verification.
- `--verify` with `--verify-key <public-key>`: local verify
  (offline bundles: `--insecure-ignore-tlog=true`).
- `--verify` keyless: defaults to the confirmed per-workflow
  allowlist regexp + GitHub Actions issuer (overridable via
  `--identity-regexp`/`--issuer` or env).

## Resolved by the 2026-12-21 confirmation

1. Per-workflow subject allowlist (not single repo-ref subject).
2. Same cosign 3.1.7 pin and bundle format for core S-16.
3. Bundle attached to nightly releases AND committed beside
   `runners.json`.

Remaining dependency: core verifier (S-16/S-43 core slice) lands
in strixd; the first real signed publish waits for the first
populated nightly channel.
