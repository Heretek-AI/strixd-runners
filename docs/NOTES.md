# Implementation Notes

Findings verified by running commands (never guessed). Update this file
whenever an upstream flag, CLI shape, or environment quirk is confirmed.

## R1 — ROCm nightly resolver re-run (2026-12-21)

Command: `./scripts/resolve-rocm-nightly.sh gfx1151`

```json
{
  "arch": "gfx1151",
  "version": "10.4.0a20261221",
  "filename": "therock-dist-linux-gfx1151-10.4.0a20261221.tar.gz",
  "url": "https://nightly.repo.amd.com/rocm/core/tarball/therock-dist-linux-gfx1151-10.4.0a20261221.tar.gz",
  "mtime": 1797824855.0
}
```

Matches the verified output recorded in `docs/IMPLEMENTATION_PROMPT.md`
section 4. The filename pattern is
`therock-dist-linux-<arch>-<version>.tar.gz`; `-tests-` archives are
excluded by the resolver.

ShellCheck note: baseline `main` failed `shellcheck scripts/*.sh`
(SC2016, info) because the python `-c` program in the resolver
contained backticks around `const files` inside single quotes, which
ShellCheck reads as intended command substitution. Removing the
backticks from that one error string fixes the false positive with
no behaviour change; resolver output is byte-identical.

## R1 — GitHub API shapes for upstream change detection (2026-12-21)

Verified with unauthenticated `curl` against
`https://api.github.com/repos/<owner>/<repo>/...` for every
`upstream_repo` in `runners.json`:

- `GET /repos/<owner>/<repo>/commits/HEAD` returns HTTP 200 with `.sha`
  for `mrsirg97-rgb/libosmos`, `mw00/project-maya`, `gufo-org/gufo`,
  `jaedync/crucible-strix-halo`, and `ggml-org/llama.cpp`.
- `GET /repos/<owner>/<repo>/releases/latest` returned HTTP 200 with
  `.tag_name` for all five repos on this date, but a repo without
  releases answers 404, so `scripts/check-upstream-changes.sh` treats a
  failed release lookup as "no tag" (warning on stderr) rather than a
  hard failure.
- Unauthenticated requests are rate-limited by GitHub; the checker
  honours `GH_TOKEN`/`GITHUB_TOKEN` when set and degrades to
  `sha`/`tag` = `null` (conservatively "changed") on fetch errors so
  the matrix is still emitted.

## R1 — `runners.json` channel shape

- `.rocm_base` (target `gfx1151`) is separate from the 8 entries in
  `.runners[]` (libosmos x1, project-maya x2, gufo x2,
  crucible-strix-halo x1, llama-cpp x2).
- Every `channels.nightly` is currently `null`, which the checker
  treats as "changed" for all 8 runner IDs (acceptance for R1).
- A populated nightly may be a string (sha or tag) or an object. The
  checker compares, in order, object keys `sha`/`commit`/`head`/
  `upstream_sha` against upstream HEAD sha, then
  `tag`/`tag_name`/`version`/`release`/`upstream_tag` against the
  latest release tag (for ROCm: `version`/`rocm_version`/`tag`/
  `release` against the resolved ROCm version). An object carrying
  none of those keys cannot prove "unchanged", so it is treated as
  changed. The R6 updater should therefore write `version` (ROCm)
  and `sha`/`tag` (engines) alongside any digest.

## R1 — nfpm CLI and env expansion (verified 2.49.2, 2026-12-21)

`nfpm` was not installed on the dev host; verified by downloading the
official `nfpm_2.49.2_Linux_x86_64.tar.gz` release binary to a scratch
dir and running it (CI must install nfpm itself; see
`scripts/build-rocm-base.sh` prerequisites).

- `nfpm --help`: subcommand is `package` (alias shown in some docs as
  `pkg` also works in this build, but `package` is the documented
  name). Flags: `-f/--config`, `-p/--packager`
  (`apk|archlinux|deb|ipk|msi|msix|rpm|srpm`), `-t/--target`
  (existing directory or empty for the current directory; a
  non-existent target path fails).
- Env expansion gotcha: plain `${ROCM_VERSION}` expands in the
  `version:` field, but `${ROCM_VERSION:-0.0.0}` (shell default
  syntax) does **not** — it produced version `0.0.0~rc0`.
- `contents[].src`/`dst` are **not** env-expanded at all: a stub
  package built from the stock manifest installed to a literal
  `/opt/strixd/rocm/${ROCM_VERSION}/` path. Therefore
  `scripts/build-rocm-base.sh` renders an effective nfpm config with
  the resolved ROCm version substituted into `version`, `dst`, and
  the symlink target, and an absolute staging path for `src`. The
  checked-in `runners/rocm-nightly-gfx1151/nfpm.yaml` remains the
  template: `version: "${ROCM_VERSION}"` (plain form) plus
  `${ROCM_VERSION}` placeholders in `contents` for the renderer.
- With a rendered config, both packagers succeed against a stub
  rootfs: `.deb` lands at
  `strixd-rocm-nightly-gfx1151_<version>_amd64.deb` with
  `/opt/strixd/rocm/<version>/...` plus the `current` symlink, and
  `.rpm` at `strixd-rocm-nightly-gfx1151-<version>-1.x86_64.rpm`.

## R1 — ROCm base `Dockerfile` (verified by reading, 2026-12-21)

`runners/rocm-nightly-gfx1151/Dockerfile` takes build args
`BASE_IMAGE` (default `ubuntu:24.04`), `ROCM_TARBALL_URL`, and
`ROCM_VERSION`; extracts the tarball with `--strip-components=1`
into `/opt/strixd/rocm/${ROCM_VERSION}`, symlinks
`/opt/strixd/rocm/current`, and sets
`ROCM_PATH=/opt/strixd/rocm/current`. The build script copies that
exact versioned directory out of the built image so the `.deb`/`.rpm`
contents match the OCI image.

## R1 — Verification performed (2026-12-21)

- `shellcheck scripts/*.sh` exits 0 (after the SC2016 fix above);
  `actionlint .github/workflows/*.yml` exits 0;
  `jq` structural validation of `runners.json` (the CI step) passes.
- `./scripts/check-upstream-changes.sh` against the live GitHub API
  and the live AMD index emitted a JSON array whose entries include
  all 8 runner IDs from `runners.json` (plus the
  `rocm-nightly-gfx1151` base entry, since `.rocm_base` nightly is
  `null`), each with the current upstream HEAD `sha` and latest
  release `tag_name`.
- Checker logic was also exercised against a local stub GitHub API
  and stub resolver: fully-matching populated channels emit `[]`, a
  single sha mismatch emits only that runner, and a ROCm-only version
  change emits the base entry plus the five `rocm-gfx1151` runners
  (not the `vulkan` ones).
- `scripts/build-rocm-base.sh --skip-oci` was exercised (a) with a
  stub `ROCM_ROOTFS_DIR` and (b) with `--skip-oci` downloading a stub
  tarball served over local HTTP. Both produced a `.deb` and `.rpm`
  whose contents land under `/opt/strixd/rocm/<version>/` with the
  `current` symlink pointing at that version (inspected with
  `ar`/`tar` for the `.deb` and `rpm2cpio` for the `.rpm`). The
  `docker cp <container>:/opt/strixd/rocm/<version>/.` copy semantics
  used after a real OCI build were verified against a stock
  `ubuntu:22.04` container. A full multi-GB ROCm OCI build was not
  run for R1 (see acceptance criteria) and remains to be exercised
  by the R6 nightly workflow on a runner with disk reclaimed.

## R1 — SonarCloud S6506 on the tarball download (2026-12-21)

SonarCloud PR analysis flagged one vulnerability on new code
(`shell:S6506`, "HTTPS should be enforced on HTTP clients following
redirects") at the `curl` download in `build-rocm-base.sh`, failing
the Security Rating gate; the 68 `shell:S7688` `[` vs `[[` code
smells do not affect that gate. Fixed at the root, no suppression:
tarball URLs must now be `https://` (matching AGENTS.md rule 2,
always target the HTTPS nightly index) and the download uses
`curl --proto '=https' --proto-redir '=https'`
(`curl --help all` confirms both flags on curl 8.24.0). Plain-HTTP
tarball URLs are rejected before any download, so the local-HTTP
stub used to verify the download+extract path during development
can no longer be used against the final script; that path was
verified before this tightening, and the supplied-rootfs packaging
path remains locally verifiable.

## R1 — Container tooling on the dev host (2026-12-21)

- `docker` 29.10.2 and `podman` 6.2.1 are both present;
  `scripts/build-rocm-base.sh` auto-detects `$CONTAINER_ENGINE`,
  then `docker`, then `podman`.
- `shellcheck` 0.11.0, `actionlint` 1.7.12, and `jq` 1.8.2 are
  present. Full multi-GB tarball OCI builds were not run during R1
  verification (acceptance is shellcheck + matrix output); the nfpm
  packaging path was verified against a stub rootfs instead.
