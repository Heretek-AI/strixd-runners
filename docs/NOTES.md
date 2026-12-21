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

## R2 — upstream `llama.cpp` build flags (verified by reading, 2026-12-21)

Verified against a shallow clone of `ggml-org/llama.cpp` at HEAD
`d0a75b311e63` (2026-12-20); paths below are relative to that
upstream tree. The Runner `Dockerfile` clones the same upstream
project at `UPSTREAM_REF` (empty = default branch HEAD).

- HIP (`rocm-gfx1151`): `docs/build.md:402` configures with
  `-DGGML_HIP=ON -DGPU_TARGETS=gfx1030` and `docs/build.md:401` sets
  `HIPCXX="$(hipconfig -l)/clang"` / `HIP_PATH="$(hipconfig -R)"`.
  `ggml/src/ggml-hip/CMakeLists.txt:35-40` forwards `AMDGPU_TARGETS`
  to `GPU_TARGETS` (when the latter is unset) and then to
  `CMAKE_HIP_ARCHITECTURES`, and `.devops/rocm.Dockerfile:50,69-70`
  passes `-DAMDGPU_TARGETS="$ROCM_DOCKER_ARCH"`. So the prompt's
  `-DAMDGPU_TARGETS=gfx1151` works via that forwarding; the Runner
  `Dockerfile` passes both `-DAMDGPU_TARGETS=gfx1151` and
  `-DGPU_TARGETS=gfx1151` with `-DGGML_HIP=ON` to be explicit for
  either spelling. `ggml/CMakeLists.txt:216` defines `GGML_HIP` (OFF
  by default) and `ggml/src/ggml-hip/CMakeLists.txt:46-48` requires
  the `hip`, `hipblas`, and `rocblas` CMake packages from `ROCM_PATH`
  (the ROCm nightly base sets `ROCM_PATH=/opt/strixd/rocm/current`).
- Vulkan (`vulkan`): `ggml/CMakeLists.txt:225` defines `GGML_VULKAN`
  (OFF by default). `docs/build.md:468` states the Vulkan build
  needs the Vulkan C/C++ headers and loader development library and
  builds Shaderc from source (CMake 3.22.1+, Python 3);
  `docs/build.md:541-545` gives `apt-get install libvulkan-dev
  python3` for Debian/Ubuntu, and `.devops/vulkan.Dockerfile:33`
  installs `build-essential ca-certificates cmake git libssl-dev
  libvulkan-dev python3`. No separate `glslang`/`spirv-tools` apt
  packages are needed: `docs/build.md:470` states Shaderc, glslang
  and SPIRV-Tools are linked into the Vulkan code. The Runner uses
  `-DGGML_VULKAN=ON` plus the `libvulkan-dev`/`libvulkan1` packages
  (runtime loader also installed so `llama-server --version` runs in
  the built OCI image). No Ninja is required: both upstream
  Dockerfiles use the default generator.
- Install layout: `tools/server/CMakeLists.txt:77` installs the
  `llama-server` target `RUNTIME`, root `CMakeLists.txt:40-41` puts
  runtime and library output in `build/bin`, and
  `CMakeLists.txt:75,79` defaults `BUILD_SHARED_LIBS` ON on Linux
  (`ggml/CMakeLists.txt:86` defaults `GGML_BACKEND_DL` OFF). Upstream
  Dockerfiles therefore copy `build/bin/*` together with the `.so`
  files into one directory (`.devops/rocm.Dockerfile:75-79`,
  `.devops/vulkan.Dockerfile:45-49`). The checked-in `nfpm.yaml`
  template packages only the `bin/` tree, so the Runner `Dockerfile`
  instead configures `-DBUILD_SHARED_LIBS=OFF` (the static-build
  option documented at `docs/build.md:64-68`; `LLAMA_BUILD_TESTS`
  exists at root `CMakeLists.txt:132`), installs with
  `-DCMAKE_INSTALL_PREFIX=/opt/strixd/runners/llama-cpp`, verifies
  `bin/llama-server` landed there, and falls back to copying
  `build/bin/llama-server` if the install layout ever changes.
  External libraries (HIP/rocBLAS from the ROCm base, the Vulkan
  loader) remain dynamic, which is why the `rocm-gfx1151` Runner
  keeps its ROCm base dependency below.
- `-DGGML_NATIVE=OFF` is set for both configurations so the Runner
  is not tuned to the build host CPU (upstream's Vulkan Dockerfile
  passes it at `.devops/vulkan.Dockerfile:42`; its ROCm Dockerfile
  does not).

## R2 — configuration, version, and base-image decisions (2026-12-21)

- Base image: Docker cannot select `FROM` conditionally, so
  `build.sh` resolves `BASE_IMAGE` fully and passes it as a build
  arg (default in the `Dockerfile`: `ubuntu:24.04`). For
  `rocm-gfx1151` that is `ROCM_IMAGE` if set, else an explicit
  `BASE_IMAGE`, else
  `ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<tag>` where the
  tag is the sanitized `ROCM_VERSION` (resolved live via
  `scripts/resolve-rocm-nightly.sh` under `timeout 120` when neither
  is set, mirroring `scripts/build-rocm-base.sh`). For `vulkan` it
  is `ubuntu:24.04` (or an explicit `BASE_IMAGE`); the vulkan Runner
  never layers on the ROCm base.
- Depends: the `rocm-gfx1151` Runner packages depend on
  `strixd-rocm-nightly-gfx1151`. The vulkan Runner does not use
  ROCm, so the renderer removes that `depends` entry for `vulkan`
  (rendering `depends: []` when it was the only entry) and fails if
  a rocm rendering lost it. The checked-in `nfpm.yaml` stays the
  template unchanged (it carries the ROCm dependency; only the
  rendered effective config for `vulkan` drops it).
- Runner version derivation: an explicit `RUNNER_VERSION` (env or
  `--runner-version`) wins as-is. If only `UPSTREAM_REF` is set and
  it looks like a version/tag (optional leading `v` followed by a
  digit), the version derives from the ref with the leading `v`
  stripped; otherwise it defaults to `0.1.0` (the template default).
  Sanitization for `nfpm`: a leading `v` is stripped only when
  followed by a digit, characters outside `[A-Za-z0-9.+~-]` map to
  `-`, and the result must start with a digit and contain no `..`,
  whitespace, `/`, or `\` — anything else is rejected. Verified:
  `--upstream-ref v2.3.4` produced version `2.3.4`, and
  `--runner-version v9.9+rc1` produced version `9.9+rc1` (default
  OCI tag `9.9-rc1-rocm-gfx1151`; the configuration suffix keeps
  same-version tags distinct per configuration). OCI tags
  additionally map `+`/`~` and other invalid characters to `-`
  (max 128 chars), as in R1.
- The output package filenames are never constructed from the raw
  version string: `build.sh` finds the file `nfpm` produced with
  `find -maxdepth 1 -name '*.deb'`/`*.rpm` in a per-run directory
  and moves it into `OUTPUT_DIR/<configuration>/`, mirroring R1
  (both configurations share the package name/version, so the
  per-configuration directory keeps their outputs distinct).
- Container smoke after an OCI build runs the installed
  `llama-server --version` plus `file` (ELF) and `ldd` (no
  `not found`) checks inside the image; the `--skip-oci` path runs
  the same three checks locally on the supplied tree. That path
  takes the tree from `--bin-dir`/`LLAMA_BIN_DIR` and was exercised
  with a stub ELF `llama-server` (a copy of the system `true`), so
  no GPU is needed to verify packaging.

## R2 — Verification performed (2026-12-21)

- `shellcheck runners/llama-cpp/build.sh` exits 0;
  `./runners/llama-cpp/build.sh --help` exits 0 and the help text
  matches the implemented flags.
- Stub packaging with `nfpm` 2.49.2 (`--skip-oci --bin-dir <stub>`
  with the stub ELF above) produced `.deb` and `.rpm` for both
  configurations. Inspected with `ar`/`tar` for the `.deb` (no
  `dpkg-deb` on the dev host) and `rpm --requires` plus
  `rpm2cpio | cpio -t` for the `.rpm`: the rocm packages carry
  `Depends`/`Requires: strixd-rocm-nightly-gfx1151`, the vulkan
  packages carry neither, and both payloads land at
  `/opt/strixd/runners/llama-cpp/bin/llama-server`.
- Bad inputs verified non-zero: unknown `--configuration` (exit 1),
  unknown flag (exit 2), `--runner-version 1.0/bad` and `-1.0`
  (exit 1), and `--skip-oci` without `--bin-dir`/`LLAMA_BIN_DIR`
  (exit 1).
- Not verified: a real OCI build (full ROCm base pull plus upstream
  compile) was not run; only the stub packaging path, the
  container-smoke command shape, and `--help` were exercised
  locally. A real OCI build remains for later CI verification.
- Reviewer regressions (fixed before PR): the `nfpm` renderer's
  no-trailing-slash substitution referenced an undefined variable;
  verified fixed by packaging from a template variant with
  `src: ./build/llama-cpp/bin` (no trailing slash), which now
  produces `.deb` and `.rpm`. The `Dockerfile` and container smoke
  `ldd` checks now also accept a static executable (`not a
  dynamic executable`) instead of aborting under `set -e`, mirroring
  the local smoke check.
- SonarCloud (`docker:S6471`, `shell:S131`) fixed at the root: the
  Runner `Dockerfile` creates a non-root system user `strixd`
  (added to `render`/`video` groups when present) and ends with
  `USER strixd`, so the published image does not run as root by
  default; a supervisor may still override with its own user/group
  mapping. `build.sh` case statements gained explicit default
  clauses. The remaining `shell:S7688` `[` vs `[[` code smells
  match the pre-existing style of `scripts/build-rocm-base.sh`
  (R1) and do not affect the Security Rating gate.
- CodeRabbit regressions (fixed before merge): the default OCI
  tag now suffixes the configuration (`<version>-<configuration>`)
  so same-version builds never share a tag; packages land in
  `OUTPUT_DIR/<configuration>/` so the two configurations cannot
  overwrite each other in a shared output directory; and the
  rendered `nfpm` config gains per-packager `overrides.depends`
  (verified with `nfpm` 2.49.2: `overrides.depends` replaces the
  base `depends` list, so the ROCm base dep is repeated per
  packager for `rocm-gfx1151`). Upstream evidence: `ggml-vulkan`
  links `Vulkan::Vulkan` (`ggml/src/ggml-vulkan/CMakeLists.txt:56`),
  so `vulkan` packages declare `libvulkan1` (deb) / `vulkan-loader`
  (rpm) instead of an empty `depends: []` base list; and
  `GGML_OPENMP` defaults ON (`ggml/CMakeLists.txt:250`), so both
  configurations declare the OpenMP runtime (`libgomp1` deb /
  `libgomp` rpm). The renderer merges those lists into any existing
  template `overrides:` mapping (preserving unrelated packager
  settings, never duplicating the top-level key) and starts from the
  template's base `depends:` (minus the ROCm dep for `vulkan`), so
  extra template dependencies survive; verified against template
  variants with extra base deps and pre-existing `overrides:`.
  The default OCI tag is not truncated to 128 chars: an over-length
  version-plus-configuration tag is rejected by validation on the
  OCI path instead of silently losing its configuration suffix.
  The merge parser skips blank lines and comments inside dependency
  lists, applies the `vulkan` ROCm exclusion to the combined
  base-plus-override lists, and rejects flow-style `overrides:`
  mappings with a clear error instead of emitting invalid YAML
  (all verified with template variants). The `vulkan` ROCm
  exclusion filters by package identity (first token), so
  version-constrained dependencies are excluded too (`name (>=
  v)` deb form, `name >= v` rpm form, verified in per-packager
  overrides for both configurations; the same identity check
  gates the `rocm-gfx1151` requirement). YAML anchors/tags on
  `overrides:` and packager headers (`overrides: &packagers`,
  `deb: &common`) are accepted as block-mapping properties;
  only a remaining `{`/`[` inline value is rejected as
  flow-style. Note: a Debian-style constraint in the shared base
  `depends:` list is rejected by `nfpm`'s rpm packager itself
  (`Rpm: malformed relation ... (>= ...)`), so constraints
  belong in the per-packager `overrides:` lists. Both
  section-boundary scans in the merge skip comment-only lines,
  so a comment between a packager header and its `depends:`
  block (e.g. under an anchored `deb: &common` header) no
  longer truncates the section and drops the declared
  dependencies; verified for both packagers.

## R2 — renderer parity port (2026-12-21)

- The hardened `nfpm` renderer from the R3 libosmos Runner was
  ported into the llama-cpp renderer's embedded `python3` heredoc,
  together with the two contract fixes the libosmos copy carries:
  (1) `_strip_props` drops leading anchor/tag tokens before
  flow-list detection in `_parse_list`, so an anchored flow base
  list (`depends: &based [...]`) parses; (2) `_split_flow_items`
  splits flow sequences quote/bracket-aware, so quoted constraints
  containing commas survive intact; (3) block items match at any
  deeper indent and `_parse_list` stops at the first non-item
  line, reconstructing the exact original range (no dropped
  deeper-indented items); (4) packager sections are matched
  case-insensitively at the inferred actual indent (first
  non-comment child level under `overrides:`) and headers are
  normalized to lowercase (`Deb:` renders as `deb:`); (5)
  duplicate packager sections are rejected loudly
  (`ERROR: duplicate overrides section ...`); (6) the ROCm gate
  runs on the FINAL per-packager lists, so a ROCm dep present only
  in `overrides:` satisfies `rocm-gfx1151` (the `vulkan` exclusion
  still filters by first-token identity over base+existing+required);
  (7) the rendered `version:` field value is verified directly by
  regex capture, not by whole-text substring. Contract fixes:
  (8) the ROCm version pin (`PIN_ROCM_VERSION` env with the
  `__DEFAULT__` sentinel, `--pin-rocm-version` in both forms,
  regex plus `..`/`-tests-` rejection; deb
  `strixd-rocm-nightly-gfx1151 (>= <pin>)`, rpm
  `strixd-rocm-nightly-gfx1151 >= <pin>`, flowing into the OCI
  path after the resolver and as the `--skip-oci` default from
  `ROCM_VERSION`); (9) the upstream-commit cache input
  (`UPSTREAM_REPO` default `ggml-org/llama.cpp`, `UPSTREAM_COMMIT`
  env/`--upstream-commit` with 40-hex validation and mismatch
  die, GitHub API resolution in the OCI path via `timeout 30 curl
  --proto '=https' --proto-redir '=https' --max-time 30`, passed
  as the `UPSTREAM_COMMIT` build arg; the `Dockerfile` clone layer
  fetches and checks out `FETCH_HEAD` when it is set, keeping the
  `--branch`/plain-clone fallbacks). `--help` and the Environment
  lists document both new inputs.
- Divergence closed: the R2 renderer now equals the R3 renderer
  logic modulo engine specifics (two configurations with the
  vulkan dependency set `libvulkan1`/`libgomp1` deb /
  `vulkan-loader`/`libgomp` rpm and the identity-based ROCm
  exclusion, the `./build/llama-cpp/bin/` staging placeholder in
  both slash forms, the `llama-server` binary set, and the
  per-configuration OCI tags and output directories). The
  round-5 comment-line skipping in both section-boundary scans is
  subsumed by the ported logic and re-verified by test; the
  round-4 identity exclusion, flow-mapping rejection, and
  anchored-header acceptance are preserved.
- Verification (local, `nfpm` 2.49.2, stub ELF `llama-server`):
  `shellcheck` exit 0; `--help` exit 0 including the new flags;
  a 25-case matrix over both configurations passed (anchored flow
  base list, indent-4 sections with capital headers verified in
  package metadata, duplicate-section rejection, deeper-indented
  items, quoted flow constraint with comma, hardcoded-version
  field rejection, space-before-colon, ROCm-only-in-overrides for
  both configurations, comment-line and constrained-dep guards,
  flow-mapping rejection, anchored headers, canonical templates
  with pin/plain/vulkan dependency sets and the
  `/opt/strixd/runners/llama-cpp/bin/llama-server` payload, the
  no-trailing-slash staging placeholder variant, and bad-input
  exits for invalid `--upstream-commit`/`--pin-rocm-version` and
  unknown flags); `docker build --check runners/llama-cpp` exit 0.
- Not verified: a real OCI build (ROCm base pull plus upstream
  compile) and the live GitHub API commit resolution including
  the explicit-commit mismatch die (that code runs only on the
  OCI path after the base-image resolution; the explicit-value
  40-hex validation is verified locally). The llama `Dockerfile`
  has no `curl` download step, so no `--proto`/`--max-time`
  hardening was needed there.
