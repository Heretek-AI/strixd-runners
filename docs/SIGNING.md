# Catalog signing proposal (S-43) — identity pending confirmation

Status: **proposal only (2026-12-21)**. Per Depth-0 coordination,
no signed catalog is published under a runners-only identity.
This doc is the concrete proposal Depth-0 relays to the strixd
lead (S-16, `Heretek-AI/strixd#41`) for confirmation as the single
program signing identity. Implementation wiring in
`nightly-build.yml` / `promote-verified.yml` lands only after
that confirmation. The local harness
(`scripts/sign-runners-json.sh`) is dry-run by default and refuses
keyless signing until `SIGNED_CATALOG_IDENTITY_CONFIRMED=1`.

## Proposed identity (keyless cosign / Sigstore)

- Tool: cosign `sign-blob --bundle <file>.bundle <file>` (bundles
  only; no legacy `.sig`/`.crt` pair), Rekor transparency log
  entry included in the bundle (SET survives certificate expiry).
- Keyless vs pinned key: **keyless** (GitHub Actions OIDC). No
  signing secret to custody or rotate; the bundle is verifiable
  offline against the Fulcio chain + Rekor entry.
- Issuer (OIDC): `https://token.actions.githubusercontent.com`
- Subject allowlist (per-workflow, exact):
  - `repo:Heretek-AI/strixd-runners:.github/workflows/nightly-build.yml@refs/heads/main`
  - `repo:Heretek-AI/strixd-runners:.github/workflows/promote-verified.yml@refs/heads/main`
- Shared vs per-workflow: the two subjects above share issuer and
  tooling but are distinct identities, so either workflow can be
  revoked independently. A single repo-ref subject
  (`repo:Heretek-AI/strixd-runners:ref:refs/heads/main`) is the
  simpler alternative if Depth-0 prefers one identity; the
  verifier allowlist is the only place that choice materializes.
- Rotation: identity is bound to workflow file path + ref.
  Renaming/moving a workflow is a rotation event: update the
  verifier allowlist first, then the workflow. Revocation:
  remove the subject from the verifier allowlist (core) and/or
  disable the workflow; already-published bundles remain
  historically verifiable via their Rekor entries.
- Pinning: cosign installer pinned by version + SHA-256 in CI
  (3.1.7: amd64 `51c91de4…`, arm64 `c84ae4e7…` — computed from
  the release artifacts, same house style as nfpm/actionlint).

## What gets signed, and where (wiring plan, post-confirmation)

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

## Harness behavior today (prep slice)

- Default: `--dry-run` prints the plan; nothing is signed.
- `--key <private-key>`: local-key signing (tests/local only,
  empty transparency-log signing config; never for publication).
- `--keyless`: refused unless
  `SIGNED_CATALOG_IDENTITY_CONFIRMED=1`.
- `--verify` with `--verify-key <public-key>`: local verify
  (offline bundles: `--insecure-ignore-tlog=true`).
- `--verify` keyless: refuses without explicit
  `--identity-regexp` + `--issuer`; no identity is hardcoded.

## Open questions for Depth-0 / strixd lead

1. Per-workflow subject allowlist (above) vs single repo-ref
   subject?
2. Does S-16 core signing use the same cosign version pin
   (3.1.7) and bundle format, so one verifier serves both?
3. Should the bundle also be attached to nightly releases (plan
   above) or only committed beside `runners.json`?
