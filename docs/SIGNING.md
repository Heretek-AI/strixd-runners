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
