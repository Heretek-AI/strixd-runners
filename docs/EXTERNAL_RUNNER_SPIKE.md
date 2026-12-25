# External-image optional Runner — design spike (S-61)

Status: **spike only (2026-12-21). Trigger unmet: no closed/vendor
Engine has been adopted.** Per the Tier C gate, this document is
the complete deliverable for now. No `runners.json` entry is added
(an entry without a real digest-pinned vendor image would violate
the acceptance rule below), and no code changes are proposed for
merge until a named vendor Engine is adopted by the owner.

## Trigger check (evidence)

- The strixd core `Engine` enum is closed with exactly the five
  in-tree Engines (`libosmos`, `project-maya`, `gufo`,
  `crucible-strix-halo`, `llama-cpp`); `runners.json` carries only
  in-tree builds of those Engines. No vendor/closed Engine is
  named in any repo manifest, recipe, or issue.
- Hal0's analogue (digest-pinned halogen/cuda external images,
  explicit-only) exists because Hal0 adopted those vendor Engines;
  strixd has no equivalent adoption to pin.

## Proposed shape (when triggered; for Depth-0/core confirmation)

Additive, digest-pinned, never auto-selected. Proposed
`runners.json` entry shape (core `RunnerEntry` change is
strixd-owned and flagged to Depth-0, not made here):

```json
{
  "id": "vendor-x-external",
  "engine": "vendor-x",
  "configuration": "external",
  "external_image": {
    "reference": "ghcr.io/vendor/vendor-x",
    "digest": "sha256:<64 lowercase hex>"
  },
  "channels": {"nightly": null, "verified": null}
}
```

Rules proposed with it:

1. `external_image.digest` is **required** and must be 64
   lowercase hex; a digest-less (or tag-only) entry fails
   validation in core `RunnerManifest::validate` and in the
   runners-side consistency gate. Tags never identify the image.
2. **Never auto-selected:** default resolution
   (`select_release` with `configuration: None`, and any
   `default_channel` walk) must skip `external_image` entries.
   Selection requires an explicit engine+configuration (or entry
   id) request from the operator/Route. This mirrors Hal0's
   explicit-only admission.
3. Channels stay promotion-only: a vendor image enters
   `verified` only by digest equality with the gated digest
   (the landed verified-gate v1 equality), never by tag motion.
4. `recipe_dir` is absent for external entries (no in-tree
   `build.sh` exists); the S-14 consistency gate must treat
   `external_image` entries by rule 1–2 instead of requiring
   building paths, and must reject any entry carrying both
   `external_image` and a `recipe_dir` build claim.
5. Version pinning on digest change is a manifest change like
   any promotion (reviewable diff), never a floating tag chase.

## Acceptance (when triggered)

- Default resolution never selects an external entry (core test:
  engine-only selection over a manifest mixing in-tree + external
  entries returns the in-tree Runner or `AmbiguousRunner`, never
  the external one).
- Digest-less or malformed-digest external entry fails core
  validation and the runners consistency gate (fixture test).
- Explicit selection of the pinned digest succeeds; a digest
  change without a manifest diff is impossible (digest is in the
  signed manifest, S-43).

## Open questions for Depth-0

1. Which vendor Engine, registry, and digest source of truth?
2. Does the external image participate in `nightly` at all, or
   is it verified-only by construction?
3. Core-owned: new `Engine` variant(s) vs stringly-typed external
   engine ids? (Recommendation: enum variant per adopted vendor
   Engine, matching the closed-enum discipline.)

## S-76 disposition (signed one-line bootstrap) — implemented 2026-12-25

The recorded precondition is now met: S-16 signing is live and the
Pages APT/RPM repository is GPG-signed (fingerprint
`7F50FDB068975D3AE939DD353A519E42A0332B16`; `InRelease`, `Release.gpg`,
`repomd.xml.asc` verified with good signatures). The Pages workflow
discovers the latest stable core release, verifies `SHA256SUMS.txt`
against the GitHub release API `sha256` digest, verifies the core
`.deb`/`.rpm` against both `SHA256SUMS.txt` and the release API digest,
mirrors them into the signed repository, and runs a parity check before
deploy.

`scripts/install.sh` is the signed one-line bootstrap (Debian/Ubuntu
amd64 first; pinned key fingerprint; `signed-by` keyring, never
`[trusted=yes]`; `--dry-run`, `--runner`). It installs `strixd` via
`apt-get install` from the signed repository. `install.sh`,
`install.sh.asc`, and versioned copies are published; the watchdog
verifies the key fingerprint and installer signature. Scope decisions:
Debian/Ubuntu amd64 APT first, core `strixd` package by default with
optional runner, single signed `nightly` suite (RPM repo metadata signed
for metadata-verified clients). See `docs/NOTES.md` S-76.
