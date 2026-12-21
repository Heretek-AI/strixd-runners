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

## S-76 disposition (signed one-line bootstrap) — deferred

Recorded here and on issue #19: **deferred until S-16 signing
(strixd#41) and a signed core APT/RPM repository exist.** Today
the Pages APT repo is explicitly unsigned (`InRelease` is the
unsigned twin of `Release`; the index instructs
`apt … [trusted=yes]`, which plain apt would otherwise reject),
and no cosign-signed channel manifest exists in core. Building
a `curl | sudo bash` bootstrap now would hard-code trust in an
unsigned mirror ecosystem (mirror + parity + watchdog trio) with
nothing to authenticate against. Preferred path remains
`apt install strixd` from a signed repository once S-16 lands;
revisit S-76 only with a security review at that point.
