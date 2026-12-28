# strixd-runners — Implementation Prompt (Spoonfeeder Brief)

## 1. Mission

Build **`Heretek-AI/strixd-runners`**, the automated nightly build factory and `runners.json` registry that compiles `rocm-nightly-gfx1151` (from `https://nightly.repo.amd.com/rocm/core/tarball/`) plus `libosmos`, `project-maya`, `gufo`, `crucible-strix-halo`, and `llama-cpp` into GHCR OCI images, `.deb` (Ubuntu 24.04/Debian 13), and `.rpm` (Fedora 41+) packages whenever upstream commits/releases or ROCm nightlies change. Read this entire file before writing code; your training data is out of date for AMD TheRock `gfx1151` tarballs and these engines.

## 2. How to Work

1. Complete milestones **in order (R1 -> R6)**, one GitHub issue and one topic branch (`feat/r<N>-<slug>`) per milestone.
2. Never start `R(N+1)` until `R(N)`'s **Acceptance** checks pass verbatim.
3. Stage explicit repo-relative paths (`git add <file>...`), sign off commits (`git commit --signoff`), never push to `main`, never bypass Lefthook.
4. Pin every third-party GitHub Action to a full 40-hex commit SHA allowed by `Heretek-AI/.github/org-actions-allowlist.json`.
5. Validate every shell script with `shellcheck` and every workflow with `actionlint` before committing.
6. Log every upstream build flag or ROCm quirk in `docs/NOTES.md`. Stop after 3 identical failures.

## 3. Paths and Setup

- Repository root: `<REPO_ROOT>` (`Heretek-AI/strixd-runners`).
- Disposable scratch dir: `<SCRATCH_DIR>` = `<REPO_ROOT>/.scratch`.
- Required tools: `bash`, `curl`, `jq`, `python3`, `shellcheck`, `actionlint`, `docker` (or `podman`), `nfpm`.

## 4. Verified Facts

### Live AMD Nightly Tarball Resolver (Verified by Running)
Running `./scripts/resolve-rocm-nightly.sh gfx1151` against `https://nightly.repo.amd.com/rocm/core/tarball/` returns:
```json
{
  "arch": "gfx1151",
  "version": "10.4.0a20261221",
  "filename": "therock-dist-linux-gfx1151-10.4.0a20261221.tar.gz",
  "url": "https://nightly.repo.amd.com/rocm/core/tarball/therock-dist-linux-gfx1151-10.4.0a20261221.tar.gz",
  "mtime": 1797824855.0
}
```
- The index HTML embeds `const files = [...]`; `-tests-` archives MUST be excluded.
- In bash, never combine `<<<"$html"` with `<<'PY'` on the same command — the second heredoc overrides stdin. Use `python3 -c '...' "$arg" <<<"$html"`.

### Not Verified, Be Careful
- Exact CMake/Make flags for `libosmos`, `project-maya`, `gufo`, and `crucible-strix-halo` against TheRock ROCm `10.4.x` (`ROCM_PATH=/opt/strixd/rocm/current`, `AMDGPU_TARGETS=gfx1151`) must be verified by inspecting each upstream repo's build files before finalizing R2–R5 Dockerfiles.

## 5. Target Layout

```text
<REPO_ROOT>/
├── runners.json                        # Two-channel (nightly + verified) runner registry
├── GLOSSARY.md
├── docs/IMPLEMENTATION_PROMPT.md
├── scripts/
│   ├── resolve-rocm-nightly.sh         # Live AMD TheRock gfx1151 resolver (verified)
│   ├── check-upstream-changes.sh       # Compares upstream HEAD/tag + ROCm vs runners.json
│   ├── update-runners-json.py          # Atomic digest/channel updater
│   └── publish-apt-rpm-repo.sh         # Generates APT/RPM metadata for GitHub Pages
├── runners/
│   ├── rocm-nightly-gfx1151/{Dockerfile,nfpm.yaml}
│   ├── libosmos/{Dockerfile,build.sh,nfpm.yaml}
│   ├── project-maya/{Dockerfile,build.sh,nfpm.yaml}
│   ├── gufo/{Dockerfile,build.sh,nfpm.yaml}
│   ├── crucible-strix-halo/{Dockerfile,build.sh,nfpm.yaml}
│   └── llama-cpp/{Dockerfile,build.sh,nfpm.yaml}
└── .github/workflows/
    ├── ci.yml
    ├── hygiene.yml
    ├── nightly-build.yml
    └── promote-verified.yml
```

## 6. Milestones (Small Slices — One GitHub Issue Each)

### R1 — ROCm Nightly Base Package & Change Detector
- **Do:**
  - Re-run `./scripts/resolve-rocm-nightly.sh gfx1151` and record output in `docs/NOTES.md`.
  - Implement `scripts/check-upstream-changes.sh` querying GitHub API (`repos/<owner>/<repo>/commits/HEAD` and latest release) + `resolve-rocm-nightly.sh`, comparing against `runners.json`, and outputting a GitHub Actions JSON matrix of only changed targets.
  - Implement `scripts/build-rocm-base.sh` building `ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151` + `.deb`/`.rpm` via `nfpm`.
- **Acceptance:** `shellcheck scripts/*.sh` exits 0; `./scripts/check-upstream-changes.sh` outputs valid JSON array containing all 8 runner IDs when `channels.nightly` is `null`.

### R2 — `llama-cpp` (`rocm-gfx1151` + `vulkan`) Runner Build
- **Do (updated 2026-12-28, issue #245):**
  - Consume pinned prebuilt upstream archives via `runners/llama-cpp/release.json` + `fetch_release.py`: `rocm-gfx1151` uses `lemonade-sdk/llamacpp-rocm` `b1420` gfx1151 zip (bundled ROCm runtime, checksums/qualification verified), `vulkan` uses `ggml-org/llama.cpp` `b13731` Ubuntu Vulkan tar.gz (same llama.cpp build 13731). This replaced the earlier source HIP/Vulkan compile path (Dockerfile base is `ubuntu:24.04`, no ROCm base layer).
  - Add ELF/ldd + `llama-server --version`/`llama-cli --version` smoke check (`smoke.sh`) and package `/opt/strixd/runners/llama-cpp/{bin,share/licenses/llama-cpp}` via `nfpm` with per-configuration runtime deps rendered from `release.json`.
- **Acceptance:** `shellcheck runners/llama-cpp/build.sh` exits 0; `nfpm` produces both `.deb` and `.rpm` for both configurations (`rocm-gfx1151` is self-contained with bundled ROCm and does not depend on `strixd-rocm-nightly-gfx1151`; `vulkan` declares its loader/OpenSSL/zstd/OpenMP deps).

### R3 — `libosmos` (`rocm-gfx1151`) Runner Build
- **Do:**
  - Inspect `mrsirg97-rgb/libosmos` `Makefile` in `<SCRATCH_DIR>`; write `runners/libosmos/{Dockerfile,build.sh}` building `osmos-api` against `/opt/strixd/rocm/current` with `AMDGPU_TARGETS=gfx1151`, ELF/ldd smoke check, and `nfpm` `.deb`/`.rpm` packaging.
- **Acceptance:** `shellcheck runners/libosmos/build.sh` exits 0; `osmos-api --help` runs cleanly inside the built container; `.deb` and `.rpm` generated via `nfpm`.

### R4 — `project-maya` & `gufo` (`rocm-gfx1151` + `vulkan`) Runner Builds
- **Do:**
  - Inspect `mw00/project-maya` (`CMakeLists.txt`) and `gufo-org/gufo` (`CMakeLists.txt` + `Cargo.toml`) in `<SCRATCH_DIR>`.
  - Write `Dockerfile` + `build.sh` + `nfpm` packaging for both engines (recording exact verified flags in `docs/NOTES.md`).
- **Acceptance:** `shellcheck runners/project-maya/build.sh runners/gufo/build.sh` exits 0; ELF/ldd smoke check passes; `.deb` and `.rpm` generated via `nfpm`.

### R5 — `crucible-strix-halo` (`rocm-gfx1151`) Runner Build
- **Do:**
  - Inspect `jaedync/crucible-strix-halo` (`CMakeLists.txt`, `Dockerfile`, `rust/`) in `<SCRATCH_DIR>`.
  - Write `runners/crucible-strix-halo/{Dockerfile,build.sh}` layering on `strixd-rocm-nightly-gfx1151` + Rust toolchain, smoke check, and `nfpm` `.deb`/`.rpm` packaging.
- **Acceptance:** `shellcheck runners/crucible-strix-halo/build.sh` exits 0; `.deb` and `.rpm` generated via `nfpm`.

### R6 — Nightly Orchestrator, APT/RPM Repo Publisher & `verified` Gate Promotion
- **Do:**
  - Write `.github/workflows/nightly-build.yml` (cron `0 6 * * *` + `workflow_dispatch`, disk-reclaim, `sccache`, `Heretek-AI/.github` `resolve-runner.yml` hook, parallel matrix, GHCR OCI push, GitHub Release `.deb`/`.rpm` upload, `runners.json` `nightly` update).
  - Write `scripts/publish-apt-rpm-repo.sh` (APT `Packages.gz`/`Release` + RPM `repodata` published to GitHub Pages).
  - Write `.github/workflows/promote-verified.yml` accepting a `strixd` benchmark gate report JSON and promoting the digest from `nightly` -> `verified` in `runners.json`.
- **Acceptance:** `actionlint .github/workflows/*.yml` and `shellcheck scripts/*.sh` exit 0; `jq` validates `runners.json` after dry-run update.

## 7. Gotchas

1. GitHub-hosted `ubuntu-24.04` runners have ~14 GB free disk; always reclaim `/usr/share/dotnet`, `/usr/local/lib/android`, and `/opt/ghc` before extracting the multi-GB TheRock ROCm tarball.
2. Always exclude `-tests-` archives from `nightly.repo.amd.com/rocm/core/tarball/`.
3. Never hardcode unpinned action tags (`@v4`, `@main`) — pin every action to a 40-hex SHA.

## 8. Definition of Done

- [ ] Milestones R1–R6 merged with green CI.
- [ ] Nightly workflow builds OCI + `.deb` + `.rpm` for `rocm-nightly-gfx1151` and all 5 engines on change.
- [ ] `runners.json` exposes both `nightly` and `verified` channels with SHA-256 digests.
