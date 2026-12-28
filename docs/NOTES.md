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
- Deepened merge-logic audit (R3, stub matrix over both packagers):
  the renderer now strips leading anchor/tag tokens before flow-list
  detection (`depends: &based [...]`), splits flow items on
  top-level commas respecting quotes/brackets (quoted constraints
  with commas survive intact), accepts block items at any deeper
  indent and preserves the original list range on reconstruction,
  recognizes packager sections case-insensitively at their actual
  indent (inferred from the first child; `Deb:` normalized to
  `deb:`), rejects duplicate packager sections loudly instead of
  collapsing them, tolerates `depends :` (space before colon),
  checks the ROCm dependency against the final per-packager lists
  (a dep only in `overrides:` satisfies the gate), and verifies
  the rendered `version:` field value directly instead of a
  whole-text substring check. The identical pre-fix logic in
  `runners/llama-cpp/build.sh` (R2) is tracked separately; the
  R3 copy carries the fixes.
- Packaging contract fixes (CodeRabbit round on PR #10): the
  `--skip-oci` path now requires the `osmos-serve` sibling (the
  API execs it via `/proc/self/exe`; matches the OCI staged-tree
  check); native packages pin the ROCm nightly version in their
  dependencies (deb `name (>= v)`, rpm `name >= v`; default is
  the resolved `ROCM_VERSION`, `--pin-rocm-version=` disables,
  forms verified with `nfpm` 2.49.2); the upstream `LICENSE`
  notice (MIT) ships in the payload at
  `/opt/strixd/runners/libosmos/bin/LICENSE` (Dockerfile copies
  it alongside the binaries); and the upstream commit is
  resolved via the GitHub API (timeout-wrapped, exit preserved)
  and passed as `UPSTREAM_COMMIT` so the clone layer is a
  build-cache input keyed to the exact commit (Dockerfile
  `fetch`+`checkout FETCH_HEAD` path verified against the live
  upstream: API/`ls-remote`/`FETCH_HEAD` all `875c8b4…`). The
  same pin applies to the R2 llama-cpp renderer by the same
  contract; that copy is tracked separately per Depth-0 routing.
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

## R3 — upstream `libosmos` build system (verified by reading, 2026-12-21)

Verified against a shallow clone of `mrsirg97-rgb/libosmos` at HEAD
`875c8b419a32` (merge of PR #152); paths below are relative to that
upstream tree. The Runner `Dockerfile` clones the same upstream
project at `UPSTREAM_REF` (empty = default branch HEAD).

- Build system: GNU `make` only — no CMake is involved in the
  `serve`/`api` targets (`Makefile:195,168` build them; the only
  `cmake` mention in the tree is a comment for an unrelated
  requant tool at `Makefile:178`). `serve` links the HIP child
  `osmos-serve` with `$(HIPCC)` (`Makefile:140-142`); `api` links
  the host-only frontend `osmos-api` with plain `gcc`
  (`Makefile:165-167`) over the pure-C library in `libosmos.a`
  (`Makefile:55,60-61`). `osmos-api` therefore has no HIP linkage
  of its own: at serving time it execs `osmos-serve`, located next
  to itself via `/proc/self/exe` (`tools/api/main.c:216-219`), so
  the Runner ships both binaries in the same bin directory
  (`Makefile:134` sets `SERVE := bin/osmos-serve`; `Makefile:159`
  sets `API := bin/osmos-api`).
- The `HIP_ARCH` knob is load-bearing, `AMDGPU_TARGETS` is not
  read: `Makefile:51` defaults `HIP_ARCH ?= gfx1151` and passes it
  as `--offload-arch=$(HIP_ARCH)` to every `hipcc` compile
  (`Makefile:107,121,128`), while a grep of the upstream tree for
  `AMDGPU_TARGETS` returns no hits. The Runner `Dockerfile` sets
  `HIP_ARCH=gfx1151` explicitly (and also exports
  `AMDGPU_TARGETS=gfx1151` for any tool that reads it). The ROCm
  location is the `ROCM` variable (`Makefile:44`, default
  `/opt/rocm`): `HIPCC := $(ROCM)/bin/hipcc` (`Makefile:45`) and
  `HIP_RUNPATH` embeds `-Wl,-rpath,$(ROCM)/lib` (`Makefile:50`),
  so the Runner passes `ROCM=/opt/strixd/rocm/current` — the
  nightly base sets `ROCM_PATH=/opt/strixd/rocm/current`. The HIP
  child also links `-lhsa-runtime64` (`Makefile:142`) and a
  `-no-pie` link flag via `HIP_RUNPATH` (`Makefile:48-50`); both
  come from the Makefile, not from the Runner.
- Submodule: `third_party/libevt` is a git submodule
  (`.gitmodules` → `mrsirg97-rgb/libevt`, recorded at
  `32988ad4a854` in the clone) whose sources are built into
  `libosmos.a` (`Makefile:22-24`). A plain `git clone` leaves
  the submodule directory empty, so the `Dockerfile` runs
  `git submodule update --init` after cloning (verified against
  a local git mock: the init checks out the recorded commit).
  `Makefile:98`
  additionally reads `third_party/stb` (committed in-tree, not a
  submodule).
- Flags and libraries: host `CFLAGS` is
  `-Wall -Wextra -Werror -Iinclude -Isrc/model -Isrc/mem -O2 -g`
  (`Makefile:4`); `LDLIBS := -lpthread -lm` (`Makefile:5`). The
  HIP objects compile with `-O2 -ffp-contract=off --offload-arch=`
  (`Makefile:107`). No `-fopenmp`, `hipblas`, or `rocblas`
  anywhere in `Makefile`/`cuda.mk`/`src`/`include`/`kernels`/
  `tools` (verified by grep); NPU/XRT support is opt-in via
  `NPU=1` (`Makefile:27-34`) and stays off. The HIP runtime
  libraries the child needs (`libamdhip64`, `libhsa-runtime64`)
  come from the ROCm nightly base package, exactly like R2.
- `--help`/`--version`: `tools/api/cli.c:96-99` parses both flags;
  `tools/api/main.c:189-198` prints the usage text / `osmos
  <OSMOS_VERSION>` and exits 0 before any Engine child is spawned,
  so `osmos-api --help` is a safe smoke check that needs no GPU
  (`include/osmos/version.h` defines the upstream release
  string). The Runner `CMD` is `osmos-api --help`.
- Apt build prerequisites (from the Makefile's tools/flags only):
  `gcc`/`make` via `build-essential`, `git` (clone),
  `file`/`python3` (smoke/render), `passwd` (non-root user), plus
  `ca-certificates`. No `cmake`: upstream has no CMake build for
  these targets (the only `cmake` reference is the unrelated
  requant comment above — see the build-system bullet).

## R3 — configuration, version, and base-image decisions (2026-12-21)

- Single configuration: `libosmos` is fixed `rocm-gfx1151` — there
  is no `vulkan` configuration for this Engine (no Vulkan build
  exists upstream; the HIP child is the only GPU path). So unlike
  R2 there is no `--configuration` flag and no Vulkan branch in
  the renderer: `CONFIGURATION` is hard-set and the default OCI
  tag is `<sanitized-version>-rocm-gfx1151`. Explicit `--tag`
  values are unchanged.
- Base image: Docker cannot select `FROM` conditionally, so
  `build.sh` resolves `BASE_IMAGE` fully and passes it as a build
  arg (default in the `Dockerfile`: `ubuntu:24.04`). That is
  `ROCM_IMAGE` if set, else an explicit `BASE_IMAGE`, else
  `ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<tag>` where the
  tag is the sanitized `ROCM_VERSION` (resolved live via
  `scripts/resolve-rocm-nightly.sh` under `timeout 120` when
  neither is set, exit status preserved — never masked).
- Depends: both packagers declare only
  `strixd-rocm-nightly-gfx1151` (already in the checked-in
  template base `depends:`). Per-packager `overrides.depends`
  replace the base list under `nfpm` 2.49.2, so the renderer
  repeats the ROCm base dependency in each packager's merged list
  (verified merge logic reused from R2: base deps + existing
  overrides + required deps, deduped; blank/comment lines skipped;
  flow-style `overrides:` headers rejected clearly, anchors
  allowed). No other runtime deps are declared: verified upstream
  linkage needs none beyond the ROCm base (no OpenMP → no
  `libgomp1`/`libgomp`; no `hipblas`/`rocblas`; `pthread`/`m` are
  part of the base system C library on Ubuntu 24.04/Fedora).
  Inventing deps without evidence was avoided.
- Runner version derivation/sanitization is identical to R2 (`--upstream-ref vX` → strip `v`; only one override set resolves the
  other; whitespace/`/`/`\`/leading-non-digit/`..` rejected).
- `--skip-oci` path: `--bin-dir`/`LIBOSMOS_BIN_DIR` supplies a
  prebuilt bin tree holding `osmos-api`; the smoke check is ELF
  (`file`) + `ldd` (no `not found`; a static `not a dynamic
  executable` is OK) + `osmos-api --help` (`timeout`-wrapped).
  When an `osmos-serve` sibling is present it gets the same
  ELF/`ldd` checks (no `--help` run); when absent the frontend-only
  tree is packaged with a warning (the full OCI path always ships
  both and requires both). Package outputs land in
  `OUTPUT_DIR/rocm-gfx1151/` (found via `find` in per-run
  directories, moved in — never constructed from the raw version).
- CI note for R6: the real OCI build needs the nightly base image
  published (same sequencing constraint as R2); the `--skip-oci`
  stub path is the locally verifiable one.

## R3 — Verification performed (2026-12-21)

- `shellcheck runners/libosmos/build.sh` exits 0;
  `./runners/libosmos/build.sh --help` exits 0 and the help text
  matches the implemented flags.
- Stub packaging with `nfpm` 2.49.2 (`--skip-oci --bin-dir <stub>`
  with a stub ELF `osmos-api` — a copy of the system `true`, which
  exits 0 on `--help`) produced `.deb` and `.rpm` under
  `<out>/rocm-gfx1151/`. Inspected with `ar`/`tar` for the `.deb`
  and `rpm --requires`/`rpm2cpio` for the `.rpm`: both carry
  `Depends`/`Requires: strixd-rocm-nightly-gfx1151`, and the
  payload lands at `/opt/strixd/runners/libosmos/bin/osmos-api`
  (plus `osmos-serve` when the stub tree provides it).
- Bad inputs verified non-zero: unknown flag (exit 2), bad
  version (exit 1), `--skip-oci` without `--bin-dir`/
  `LIBOSMOS_BIN_DIR` (exit 1), and an over-length version OCI tag
  rejected (exit 1).
- `docker build --check runners/libosmos` passes (Dockerfile lint
  only; no build was run).
- Not verified: a real OCI build (full ROCm base pull plus the
  upstream `make serve api` compile, including the submodule
  fetch and the in-image `--help` smoke) was not run — only the
  stub packaging path, upstream source reading, and Dockerfile
  lint were exercised locally. A real OCI build remains for R6 CI
  verification, together with an `ldd` capture of the real
  `osmos-serve` child.

## R4 — upstream `project-maya` build system (verified by reading, 2026-12-21)

Verified against a shallow clone of `mw00/project-maya` at HEAD
`51748ca0ee99`; paths below are relative to that upstream tree. The Runner
`Dockerfile` clones the same upstream project at `UPSTREAM_REF` (empty =
default branch HEAD), mirroring R3's `UPSTREAM_COMMIT` cache-input pattern.

- Build system: CMake (minimum 3.24, `CMakeLists.txt:10-11`, C++20).
  The GPU Engines are the executables `maya` (GLM-5.3-Flash,
  `add_executable(maya ...)` at `CMakeLists.txt:1399`), `maya-ds4`
  (DeepSeek-V4.1-Flash, `CMakeLists.txt:1407`) and `maya-mm3`
  (MiniMax-M3.1, `CMakeLists.txt:1817`) — the three targets upstream's
  own `docker/Dockerfile:45-51` builds and copies to `/out/bin/`.
  Upstream's Docker image is CUDA-only (`docker/Dockerfile:17,41`
  `MAYA_ENABLE_CUDA=ON`) and ships the whole Python tree
  (`maya.py`/`serve/server.py`); the Runner ships only the compiled
  Engines + `LICENSE`, like R2/R3.
- HIP (`rocm-gfx1151`): `MAYA_ENABLE_HIP=ON` (`CMakeLists.txt:63`)
  requires `MAYA_PREFILL_MMQ=ON` (`CMakeLists.txt:82-85`, fatal
  otherwise) and includes `cmake/hip_backend.cmake`, which defaults
  `CMAKE_HIP_ARCHITECTURES` to `gfx1100` (`hip_backend.cmake:4-6`),
  validates `gfx1151` as a maintainer-validated Strix Halo target
  (`hip_backend.cmake:14`), runs `enable_language(HIP)` and
  `find_package(hip REQUIRED)` + `find_package(hipblas REQUIRED)`,
  with `hipblaslt` optional (`QUIET`, `hip_backend.cmake:101-116`).
  `maya.py`'s HIP setup (`compile_engine_hip`, `maya.py:4575-4581`)
  is the canonical invocation: `-DMAYA_ENABLE_HIP=ON
  -DMAYA_ENABLE_CUDA=OFF -DMAYA_PREFILL_MMQ=ON
  -DMAYA_NATIVE_EXPERTS=ON -DMAYA_BUILD_TESTS=OFF
  -DCMAKE_HIP_ARCHITECTURES=<archs> -DCMAKE_HIP_COMPILER=<ROCM>/llvm/bin/clang++
  -DCMAKE_PREFIX_PATH=<ROCM> -DMAYA_GGML_DIR=<llama.cpp checkout>`.
  The Runner `Dockerfile` passes exactly that with
  `CMAKE_HIP_ARCHITECTURES=gfx1151` and `ROCM` =
  `/opt/strixd/rocm/current` (the nightly base sets
  `ROCM_PATH=/opt/strixd/rocm/current`).
- ggml source: `CMakeLists.txt:2584,2615-2627` takes ggml from
  `-DMAYA_GGML_DIR=...` or FetchContent-pins llama.cpp commit
  `3cf03257f219afbe7334045ff7c6a06ac68c627d` (== `setup.py:30`
  `LLAMA_CPP_COMMIT`). The `Dockerfile` fetches that commit's
  archive (as `docker/Dockerfile:34-38` does) and passes
  `-DMAYA_GGML_DIR=/llama.cpp`, so configure needs no network.
  ggml is forced static with `GGML_OPENMP=OFF`
  (`CMakeLists.txt:2590-2594`) — no OpenMP runtime dependency.
- Vulkan: none. A case-insensitive grep for `vulkan` over
  `CMakeLists.txt` returns no hits; the backends are CUDA / HIP /
  SYCL / Metal / CPU (`MAYA_ENABLE_CUDA`, `MAYA_ENABLE_HIP` at
  `CMakeLists.txt:62-63,94,245`). There is no Vulkan configuration
  to build, so `--configuration vulkan` is rejected (exit 1) rather
  than packaging a fabricated build. The `project-maya-vulkan`
  registry entry therefore cannot be populated by this Runner.
- Linkage / runtime deps: HIP targets link `hip::host` (via
  `maya_hip_runtime`, `hip_backend.cmake:127`) and `roc::hipblas`
  (`CMakeLists.txt:725` `_maya_gpu_blas_target` for HIP), plus
  `roc::hipblaslt` only when found (`CMakeLists.txt:1391-1393,1459-1461`).
  All come from the ROCm nightly base package (`strixd-rocm-nightly-gfx1151`),
  already declared. No OpenMP (`GGML_OPENMP=OFF` above), no Vulkan
  loader — no extra package dependencies are declared.
- Smoke flags (verified in source): `maya --help` prints usage and
  returns 0 (`src/program/generate.cpp:4817`); `maya-ds4 --version`
  prints `maya-ds4 <release> (build <id>)` and returns 0
  (`src/ds4/ds4_main.cpp:4333-4336`); `maya-mm3` has no
  `--help`/`--version` flag — its `usage()` returns 2
  (`src/mm3/mm3_main.cpp:1646-1662`) — so it gets ELF/`ldd` checks
  only. None of the Engines execs a sibling at runtime (no
  `/proc/self/exe` exec in `generate.cpp`); all three ship together
  because upstream ships them together (`docker/Dockerfile:54`).
- License: `LICENSE` is MIT ("MIT License", `LICENSE:1`), so the
  template's `Apache-2.0` was corrected to `MIT`. Sub-licenses
  (`LICENSE.qwen4` etc.) cover model weights, not this Engine.

## R4 — upstream `gufo` build system (verified by reading, 2026-12-21)

Verified against a shallow clone of `gufo-org/gufo` at HEAD
`b0d218f06290`; paths below are relative to that upstream tree. The
Runner `Dockerfile` clones the same upstream project at
`UPSTREAM_REF` (empty = default branch HEAD).

- Build system: CMake (minimum 3.21, `CMakeLists.txt:1-2`, C++20)
  plus Rust components. The single shipped executable is `gufo`
  (`add_executable(gufo ...)` at `CMakeLists.txt:736-745`), installed
  to `bin/` (`CMakeLists.txt:834`) with a `gufo-server` symlink alias
  (`CMakeLists.txt:786-796` + `cmake/GufoInstallExecutableAlias.cmake`).
  The Rust crates (workspace of 32 members, `Cargo.toml:1-15`,
  `rust-version = "1.89"`, edition 2024) build into one static
  library via `src/platform/ffi/rust_bundle/CMakeLists.txt`
  (`find_program(CARGO_EXECUTABLE cargo REQUIRED)`, `cargo build
  --profile ... --locked`). So the build truly needs cargo: the
  `Dockerfile` installs rustup with the channel pinned in
  `rust-toolchain.toml` (`channel = "1.100.1"`, profile minimal) and
  documents the decision here.
- HIP (`rocm-gfx1151`): `ENGINE_ENABLE_HIP=ON` (default ON,
  `CMakeLists.txt:153`), `CMAKE_HIP_ARCHITECTURES` defaults to
  `gfx1151` and must list only `gfx1150`/`gfx1151`
  (`CMakeLists.txt:157-174`). Requires `hip`, `hipblas`,
  `hipblaslt`, `rocblas` CMake packages and `hipcub`/`rocprim`/
  `rocwmma` headers (`CMakeLists.txt:247-254`), all from ROCM_PATH.
  The shipped configuration is the `release` preset
  (`CMakePresets.json`: `RelWithDebInfo`, `BUILD_TESTING=OFF`,
  `ENGINE_ENABLE_HIP=ON`, generator Ninja); the `Dockerfile`
  configures the same flags directly (preset expansion) with
  `-DCMAKE_HIP_COMPILER=/opt/strixd/rocm/current/llvm/bin/clang++`
  (as the Nix build passes ROCm clang, `.devops/nix/package.nix:228`).
- Vulkan: none. A case-insensitive grep for `vulkan` over
  `CMakeLists.txt` returns no hits. `ENGINE_ENABLE_HIP=OFF` builds a
  CPU-only binary for host checks (the `cpu-test`/`cpu-sanitizer`
  presets) — not a gfx1151 Runner configuration — so
  `--configuration vulkan` is rejected (exit 1) and the
  `gufo-vulkan` registry entry cannot be populated by this Runner.
- XRT (build-time + runtime, issue #34): `CMakeLists.txt:92-93`
  requires `xrt/xrt_bo.h` and `libxrt_coreutil` from
  `/opt/xilinx/xrt` (or `XRT_DIR` / `XILINX_XRT`) on every
  configuration, because `gufo_npu_xrt` (the NPU module,
  `src/platform/npu/CMakeLists.txt:24-32`) links
  `XRT::xrt_coreutil`. XRT has no distribution package
  (`docs/install/source.md:39-42`); upstream builds it only via Nix
  (`.devops/nix/xrt/default.nix` pins XRT
  `06c43a7f93fee129d32def1d372e17a8e69c05d2` + xdna-driver
  `010b7d2fbcb10b5412cdf829e0a53728f43de01d`). `Dockerfile` stage 1
  (`xrt-builder`) now reproduces that pinned pair from SHA-256
  verified codeload tarballs (XRT + xdna-driver + every XRT
  submodule at its recorded gitlink commit; checksums in the
  Dockerfile), builds XRT NPU-only (`XRT_NPU=ON`, `XRT_ALVEO=OFF`,
  `XRT_UPSTREAM_DEBIAN=ON`, `DISABLE_WERROR=ON`, pyxrt off) and the
  matched amdxdna plugin (`xdna-wrapper.CMakeLists.txt`, plugin
  2.26.0, `MAP_LOCKED`→`MAP_POPULATE` as in upstream Nix), installing
  the prefix at `/opt/xilinx/xrt` (79 MB) copied into the final image
  with `ldconfig` + `XILINX_XRT=/opt/xilinx/xrt`. `XRT_DIR`/
  `XRT_PREFIX` remain optional overrides for a custom prebuilt
  prefix. Runtime: `gufo` itself does not link XRT — the module is
  dlopen'd on first NPU use (`src/platform/npu/probe.cpp:36-55`,
  searching `<prefix>/lib/gufo/libgufo_npu_xrt.so` beside the
  executable's `bin/`), while `gufo_npu` (statically linked) dlopens
  XRT through the module's C interface. The build now runs `ldd` on
  `libgufo_npu_xrt.so` and `libxrt_driver_xdna.so.2` inside the image
  (both resolve via `/etc/ld.so.conf.d/xrt.conf`) and the OCI smoke
  check asserts the XRT CMake config, `libxrt_coreutil.so.2` and the
  plugin symlink exist. Native `.deb`/`.rpm` packages still do not
  declare an XRT dependency (no distribution package exists); the
  packaged modules ship in `lib/gufo/`.
- Extensions: `GUFO_EXTENSIONS_FROM_LOCK=ON` selects the shipped
  `extensions.lock` set (14 extensions) as releases do
  (`docs/install/source.md:35-37`; `cmake/GufoExtensionDiscovery.cmake:7,121`).
  `embedding_gemma2`/`minimax_h3` additionally need FFmpeg dev
  libraries (their `extension.json` `packages`: libavformat/
  libavcodec/libavutil/libswscale) — installed in the `Dockerfile`.
  The `loom` extension builds `libloom_text_embed.so` via
  ExternalProject at configure time (`src/models/loom/runtime.cmake`,
  needs CMake 3.26+ and Python 3.12+, downloads the pinned hrx-system
  release) and installs it to `lib/gufo/`; the `Dockerfile`
  requires it in the install tree.
- Other apt deps (from `docs/install/source.md:25-29` + CMake
  `find_package`/`pkg_check_modules`): `libicu-dev` (ICU uc/i18n,
  `CMakeLists.txt:67`), `libwebp-dev` (`CMakeLists.txt:77`
  `pkg_check_modules(WEBP REQUIRED ... libwebp)`), `libopus-dev`
  (rust_bundle `pkg_check_modules(OPUS REQUIRED ... opus)`),
  `uuid-dev` (`CMakeLists.txt:117-118`), plus `build-essential
  cmake ninja-build pkg-config file git passwd python3`.
- Linkage / runtime deps: `gufo_core` links ICU, libwebp, Threads
  and `gufo_rust` (which links libopus) (`CMakeLists.txt:506-508`),
  and OpenMP when found — `find_package(OpenMP)` (not REQUIRED)
  then `target_link_libraries(gufo_core PUBLIC OpenMP::OpenMP_CXX)`
  (`CMakeLists.txt:527-554`), with an explicit workaround linking
  the resolved `libgomp.so` for hipcc-linked executables. So the
  packages declare `libgomp1` (deb) / `libgomp` (rpm); ICU/libwebp/
  libopus runtime libraries are part of the base system on
  Ubuntu 24.04/Fedora. HIP runtime libraries come from the ROCm
  nightly base package.
- Smoke flags (verified in source): `gufo --help`/`-h` and
  `gufo --version`/`-v` both print and return 0 in the Rust
  dispatcher before any model/GPU work
  (`src/cli/dispatch/src/dispatch.rs:185-192`); the Nix package's
  install check runs exactly `gufo --version` and `gufo --help`
  (`.devops/nix/package.nix:293-300`). Bare `gufo` also prints help
  and returns 0 (`dispatch.rs:180-183`).
- License: `LICENSE` is MIT (`LICENSE:1`, "MIT License"), so the
  template's `Apache-2.0` was corrected to `MIT`. Upstream also
  installs `NOTICE`/`THIRD_PARTY_NOTICES.md` to
  `share/licenses/gufo` (`CMakeLists.txt:838`); the Runner ships the
  `LICENSE` payload in `bin/` like R3 (R6 may widen this).

## R4 — configuration, version, and base-image decisions (2026-12-21)

- Single configuration (both Engines): upstream has no Vulkan build
  (verified above), so like R3 there is no vulkan branch — the only
  configuration is `rocm-gfx1151` and `--configuration vulkan` is
  rejected with a clear error (exit 1). `CONFIGURATION` defaults to
  `rocm-gfx1151` (env/`--configuration` accepted, only that value
  valid), so the default OCI tag is `<sanitized-version>-rocm-gfx1151`
  and packages land in `OUTPUT_DIR/rocm-gfx1151/`. The
  `project-maya-vulkan` and `gufo-vulkan` registry entries cannot
  be populated until/unless upstream grows a Vulkan backend.
- Base image: `build.sh` resolves `BASE_IMAGE` fully (R3 pattern):
  `ROCM_IMAGE` if set, else explicit `BASE_IMAGE`, else
  `ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<sanitized ROCM_VERSION>`
  (resolved live via `scripts/resolve-rocm-nightly.sh` under
  `timeout 120` when neither is set, exit status preserved). Gufo's
  image bakes the pinned XRT + amdxdna plugin prefix in `Dockerfile`
  stage 1 (issue #34); `XRT_DIR`/`XRT_PREFIX` are optional overrides
  only (see the XRT bullet).
- Depends: both packagers declare
  `strixd-rocm-nightly-gfx1151 (>= <pin>)` deb / `>= <pin>` rpm
  (R3 pin pattern; default pin = resolved `ROCM_VERSION`,
  `--pin-rocm-version=` disables; the unpinned base entry stays
  alongside, exactly as R3). project-maya declares nothing else
  (verified: `GGML_OPENMP=OFF`, HIP libs from the ROCm base). gufo
  additionally declares `libgomp1`/`libgomp` (verified OpenMP
  linkage above); XRT is deliberately not declared as a package
  dependency (no distribution package; the OCI image bakes the
  pinned prefix, native packages rely on host XRT for NPU use).
- Renderer: R3's hardened renderer copied verbatim per Engine
  (anchor/tag stripping, quote-aware flow split, any-indent block
  items, inferred packager indent, case-insensitive headers
  normalized, duplicate-section rejection, flow-mapping rejection
  with anchors allowed, comment/blank skipping in all scans
  including section boundaries, first-token ROCm identity,
  version-FIELD check, whole-scalar quoted staging for
  `./build/<engine>/bin/` in both slash forms), adapted only at:
  staging placeholder per Engine, `_required` per Engine (gufo adds
  libgomp), the ROCm gate on final lists (Vulkan branch unreachable
  since the configuration is fixed), and for gufo a second
  `lib/gufo/` staging placeholder (both slash forms) for the
  dlopen'd modules shipped in `lib/gufo/`.
- Version derivation/sanitization identical to R3 (explicit
  `RUNNER_VERSION` wins; version-like `UPSTREAM_REF` derives with
  leading `v` stripped; otherwise `0.1.0`; whitespace/`/`/`\`/
  leading-non-digit/`..` rejected; over-length OCI tag rejected on
  the OCI path, never truncated).
- Upstream commit: resolved via the GitHub API
  (`repos/<owner>/commits/<ref>`, `timeout 30 curl --proto '=https'
  --proto-redir '=https' --max-time 30`, exit preserved) and passed
  as `UPSTREAM_COMMIT` so the clone layer is a build-cache input
  (R3 `fetch`+`checkout FETCH_HEAD` pattern). `UPSTREAM_REPO`
  defaults per Engine (`mw00/project-maya`, `gufo-org/gufo`), env
  overridable.
- `--skip-oci` path: `--bin-dir`/`PROJECT_MAYA_BIN_DIR` supplies a
  prebuilt tree holding `maya`, `maya-ds4`, `maya-mm3` (plus
  `LICENSE` when present); `--bin-dir`/`GUFO_BIN_DIR` supplies the
  engine root holding `bin/gufo` plus `lib/gufo/libgufo_npu_xrt.so`
  and `libloom_text_embed.so`. Smoke = ELF + `ldd` (static OK) +
  the verified exec flags per Engine, on every required binary;
  missing siblings fail (exit 1).

## R4 — Verification performed (2026-12-21)

- `shellcheck runners/project-maya/build.sh runners/gufo/build.sh`
  exits 0 (S131 defaults present; no suppressions).
  `./runners/project-maya/build.sh --help` and
  `./runners/gufo/build.sh --help` exit 0 and match the implemented
  flags.
- Stub packaging with `nfpm` 2.49.2 (`--skip-oci`, stub ELF trees
  from copies of the system `true`, which exits 0 on
  `--help`/`--version`) produced `.deb` and `.rpm` for both Engines
  under `<out>/rocm-gfx1151/` (exit 0). Inspected with `ar`/`tar`
  (deb) and `rpm --requires`/`rpm2cpio` (rpm): project-maya
  `Depends`/`Requires: strixd-rocm-nightly-gfx1151` +
  `strixd-rocm-nightly-gfx1151 (>= 10.4.0a20261221)` / `>= ...`;
  gufo additionally `libgomp1`/`libgomp`. Payloads land at
  `/opt/strixd/runners/project-maya/bin/{maya,maya-ds4,maya-mm3,LICENSE}`
  and `/opt/strixd/runners/gufo/{bin/gufo,bin/LICENSE,lib/gufo/libgufo_npu_xrt.so,lib/gufo/libloom_text_embed.so}`;
  rpm `LICENSE` tag is `MIT` for both (template license corrected
  from `Apache-2.0`).
- Bad inputs verified per Engine: unknown flag (exit 2), unknown
  `--configuration` (exit 1), `--configuration vulkan` (exit 1,
  "no Vulkan build upstream"), bad version `1.0/bad` and `-1.0`
  (exit 1), `--skip-oci` without `--bin-dir` (exit 1),
  sibling/module missing (exit 1), invalid `--upstream-commit`
  (exit 1), over-length version OCI tag (exit 1).
- `docker build --check runners/project-maya` and
  `docker build --check runners/gufo` both pass ("Check complete,
  no warnings found"; lint only, no build run).
- Not verified: a real OCI build for either Engine (full ROCm base
  pull + upstream CMake/Cargo/HIP compile, including project-maya's
  pinned-llama.cpp fetch and gufo's rustup bootstrap, lock-mode
  extensions, Loom ExternalProject download, and in-image smoke).
  Gufo additionally needs a prebuilt XRT prefix in its base image
  (no distribution package exists; upstream's XRT build is Nix-only)
  — when `XRT_DIR` is unset the build fails at configure before any
  compile, by design. A real OCI build remains for R6 CI
  verification, together with `ldd` captures of the real binaries.
- Reviewer fixes (before PR): the gufo OCI staging now also copies
  `lib/gufo/` out of the image (the dlopen'd modules were required
  but never staged); `cmake` added to the gufo image apt line (the
  build runs it; upstream's own apt list includes it); the rustup
  layer no longer deletes the toolchain it installs (removed after
  the build in the final layer); the project-maya ggml archive
  `curl` gained the standard `--proto '=https' --proto-redir
  '=https' --max-time 120` flags; gufo's dlopen'd modules are
  ELF-checked only locally (their XRT libraries are
  system-provided, matching the container smoke); `XRT_PREFIX` is
  passed through by `build.sh` as the Dockerfile advertises; the
  single-quoted lib staging form renders like the bin form; and
  `ffmpeg` is installed in the gufo image and declared in both
  packagers (gufo execs `ffmpeg`/`ffprobe` at runtime:
  `src/platform/os/process_posix.cpp:331`, `process.hpp:20`).
  Scope note: project-maya also defines `maya-hy4`/`maya-ling`/
  `maya-ik2`/`maya-glm-helper` targets upstream (not built by
  this Runner, matching upstream `docker/Dockerfile`'s three
  engines); `strixd-recipes` ling/qwen4-maya recipes need those
  later.
- SonarCloud (`docker:S8482` BLOCKER on the rustup bootstrap):
  the installer is no longer piped unverified into `sh`; it is
  downloaded with the standard HTTPS flags and verified against
  a pinned SHA-256 (`ebecdaf4…4283a1` for `sh.rustup.rs` at
  verification time, `sha256sum -c` exit 0) before execution.
  When rustup rotates the script this build fails loudly until
  the pin is refreshed — intentional. Also fixed the remaining
  new-code Docker smells (sorted apt lists, quoted
  `$xrt_cmake_args`, long-line splits); the consecutive-`RUN`
  smells remain, matching the pre-existing R1 pattern.

## R5 — upstream `crucible-strix-halo` build system (verified by reading, 2026-12-21)

Verified against a shallow clone of `jaedync/crucible-strix-halo`
at HEAD `12a28248af96fc811afbcb461d85715962815384`; paths below are
relative to that upstream tree. The Runner `Dockerfile` clones the
same upstream project at `UPSTREAM_REF` (empty = default branch
HEAD), mirroring R3/R4's `UPSTREAM_COMMIT` cache-input pattern.

- Build composition: two independent builds, no FFI link between
  them at build time. (1) CMake (minimum 3.22,
  `CMakeLists.txt:1`, C++20 + ASM) builds the per-family HIP engine
  plugins as shared libraries; the `crucible_plugin` target
  (`CMakeLists.txt:639`) produces `libcrucible_flashnext.so`, or
  `libcrucible_qwen4.so` under `QWEN4_MODEL_TARGET=ON`
  (`CMakeLists.txt:605-611`), plus `crucible_plugin_inkling2`
  (`CMakeLists.txt:700`), `crucible_plugin_glm5next`
  (`CMakeLists.txt:760`), `crucible_plugin_deepseekv41`
  (`CMakeLists.txt:847`) and `crucible_plugin_nemochonk`
  (`CMakeLists.txt:1028`) targets — six plugins total
  (`docs/BUILD.md:38`, `docs/DOCKER.md:79`). (2) The Rust workspace
  (`rust/Cargo.toml:5` members `crucible-ffi`, `crucible-gen`,
  `crucible-chat`, `crucible-server`) builds the single shipped
  binary `crucible` (`[[bin]] name = "crucible"`,
  `rust/crucible-server/Cargo.toml:15`), which loads the plugins
  at runtime via `dlopen` (`rust/crucible-ffi/src/plugin.rs:94`)
  — the server crate is built with `default-features = false` on
  `crucible-ffi`, so no `libcrucible_engine.a` link is needed for
  the shipped binary. Upstream's own `Dockerfile:18-21,42` is the
  canonical sequence: two CMake/Ninja plugin configurations, then
  the cargo build.
- HIP flags: `ROCM_PATH` (cache path, default `/opt/rocm`,
  `CMakeLists.txt:12`), `GPU_ARCH` (default `"gfx1151"`,
  `CMakeLists.txt:13`) and `HIPCC` (default
  `${ROCM_PATH}/bin/hipcc`, `CMakeLists.txt:14`) — there is no
  `AMDGPU_TARGETS` or `CMAKE_HIP_ARCHITECTURES` knob upstream
  (a grep of `CMakeLists.txt` finds neither; `AMDGPU_TARGETS`
  matches only other engines). Plugin links run
  `hipcc -shared -fPIC --offload-arch=${GPU_ARCH}
  --rocm-path=${ROCM_PATH}` (`CMakeLists.txt:622`). The Runner
  `Dockerfile` passes `-DGPU_ARCH=gfx1151
  -DROCM_PATH=/opt/strixd/rocm/current
  -DCRUCIBLE_EMBED_RPATH=OFF` exactly as upstream's `Dockerfile:18,20`
  does (with the ROCm root substituted), in two configurations:
  `QWEN4_MODEL_TARGET=ON` (`build/qwen4`, target
  `crucible_plugin`) and `OFF` (`build/flashnext`, targets
  `crucible_plugin`, `crucible_plugin_glm5next`,
  `crucible_plugin_inkling2`, `crucible_plugin_deepseekv41`,
  `crucible_plugin_nemochonk`). `CRUCIBLE_EMBED_RPATH=OFF` keeps
  the plugins RUNPATH-free (`CMakeLists.txt:30-34`); resolution
  comes from `LD_LIBRARY_PATH` (the nightly base image sets it to
  `/opt/strixd/rocm/current/lib`), which the Runner `Dockerfile`
  also exports.
- Rust toolchain: no `rust-toolchain.toml`/`rust-toolchain` file
  exists upstream (verified by listing `rust/`), so the channel
  comes from the workspace `rust-version = "1.91"`
  (`rust/Cargo.toml:11`) — the same version upstream pins in its
  own image (`Dockerfile:6` `rust:1.91-slim-bookworm`). The
  `Dockerfile` prefers a `rust-toolchain.toml` channel when one
  appears, then a bare `rust-toolchain` file, then the
  `rust-version` fallback (gufo hardened rustup pattern: HTTPS-only
  download + pinned SHA-256 verify before `sh`, minimal profile,
  charset/`..` validation, toolchain removed only in the final
  cleanup layer).
- Output layout: `bin/crucible` plus `lib/crucible/libcrucible_*.so`
  (upstream `Dockerfile:73-74`, `Dockerfile.ghcr:49,176`;
  `docs/DOCKER.md:79`). Plugin discovery at runtime searches, in
  order, `$CRUCIBLE_PLUGIN_DIR`, `<exe_dir>/../lib/crucible/`,
  `<exe_dir>/lib/`, then `<exe_dir>/`
  (`rust/crucible-server/src/cli/plugin_link.rs:59-78`), so the
  Runner ships the upstream `bin/` + `lib/crucible/` layout — a
  `bin/`-only package would still resolve plugins only via the
  fallback `<exe_dir>/` scan when they sit beside the binary.
  All six plugins are required siblings (like R3's `osmos-serve`
  / R4's modules).
- Smoke flags (verified in source):
  `rust/crucible-server/src/bin/crucible.rs:57-60` handles
  `--help`/`-h`/`help` (prints usage, exits 0) and `:53-55`
  `--version`/`-V`/`version` (prints `crucible <version>`, exits
  0) before any model/GPU work; bare invocation exits 2
  (`:61-63`). The Runner `CMD` is `crucible --help`; both flags
  run in the container and local smoke checks.
- Linkage / runtime deps: a grep of `CMakeLists.txt` and the Rust
  manifests for `vulkan`, `openmp`/`gomp`, `hipblas` and `rocblas`
  finds no hits; plugins link only `-pthread` plus the HIP
  runtime from `ROCM_PATH` (via `hipcc`), and the Rust binary
  links the image codecs statically under
  `CRUCIBLE_STATIC_CODECS=1` (`rust/crucible-server/build.rs:14,28-35`:
  `jpeg`, `z`, `webpdemux`, `webp`, plus `sharpyuv` when present).
  So no extra package dependencies beyond
  `strixd-rocm-nightly-gfx1151` are declared (inventing none,
  like R3/R4 project-maya). Build-time codec dev libraries follow
  upstream's rust stage (`Dockerfile:37`): on the Ubuntu 24.04
  nightly base the verified names are `libjpeg-turbo8-dev`
  (candidate `2.1.5-2ubuntu2` in `ubuntu:24.04`;
  `libjpeg62-turbo-dev` has no candidate there — verified with
  `apt-cache policy` in a stock `ubuntu:24.04` container),
  `zlib1g-dev`, `libwebp-dev` (plus `libsharpyuv-dev`); the
  static archives `libjpeg.a`/`libz.a`/`libwebp.a`/
  `libwebpdemux.a`/`libsharpyuv.a` were verified present in
  `/usr/lib/x86_64-linux-gnu/` after installing them there.
- Submodules: none — no `.gitmodules` file and
  `git submodule status` is empty (verified in the clone);
  `third_party/` is committed in-tree, so the `Dockerfile` runs
  no submodule init (contrast R3).
- Licence: Apache-2.0 — `LICENSE:2` ("Apache License, Version
  2.0"), `rust/Cargo.toml:12` `license = "Apache-2.0"`,
  `Dockerfile.ghcr:173` image label, and
  `gh api repos/jaedync/crucible-strix-halo/license` reporting
  SPDX `Apache-2.0` (verified 2026-12-21). The template's
  `Apache-2.0` was already correct and is kept; the upstream
  `LICENSE` ships in the payload at
  `/opt/strixd/runners/crucible-strix-halo/bin/LICENSE` (like
  R3/R4).

## R5 — configuration, version, and base-image decisions (2026-12-21)

- Single configuration: like R3, `crucible-strix-halo` is fixed
  `rocm-gfx1151` (upstream targets gfx1151 only; no Vulkan build
  exists — see the grep evidence above), so there is no
  `--configuration` flag and no Vulkan branch in the renderer:
  `CONFIGURATION` is hard-set and the default OCI tag is
  `<sanitized-version>-rocm-gfx1151`, untruncated (an over-length
  tag is rejected on the OCI path, never truncated).
- Base image: `build.sh` resolves `BASE_IMAGE` fully (R3/R4
  pattern): `ROCM_IMAGE` if set, else explicit `BASE_IMAGE`,
  else `ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<sanitized
  ROCM_VERSION>` (resolved live via
  `scripts/resolve-rocm-nightly.sh` under `timeout 120` when
  neither is set, exit status preserved).
- Depends: both packagers declare
  `strixd-rocm-nightly-gfx1151` plus the R3/R4 version pin
  (`>= <pin>` deb / `>= <pin>` rpm; default pin = resolved
  `ROCM_VERSION`, `--pin-rocm-version=` disables). The unpinned
  base entry stays alongside the pin, exactly as R3/R4. No other
  runtime deps (verified above: no Vulkan/OpenMP/hipblas/rocblas,
  codecs statically linked).
- Renderer: R3's hardened renderer copied verbatim (anchor/tag
  strip, quote-aware flow split, any-indent block items,
  inferred packager indent + lowercase normalize, duplicate
  rejection, flow-mapping rejection with anchors allowed,
  comment/blank skipping in all scans including section
  boundaries, first-token ROCm identity, version-FIELD check,
  final-list ROCm gate), adapted only at: staging placeholders
  (`./build/crucible-strix-halo/bin/` and
  `./build/crucible-strix-halo/lib/crucible/`, both slash forms,
  whole-scalar quoted — the gufo second-placeholder pattern),
  and `_required` = the ROCm pin only.
- Version derivation/sanitization identical to R3/R4 (explicit
  `RUNNER_VERSION` wins; version-like `UPSTREAM_REF` derives
  with leading `v` stripped; otherwise `0.1.0`;
  whitespace/`/`/`\`/leading-non-digit/`..` rejected).
- Upstream commit: resolved via the GitHub API
  (`repos/<owner>/commits/<ref>`, `timeout 30 curl --proto
  '=https' --proto-redir '=https' --max-time 30`, exit preserved)
  and passed as `UPSTREAM_COMMIT` (R3 `fetch`+`checkout
  FETCH_HEAD` pattern). `UPSTREAM_REPO` defaults to
  `jaedync/crucible-strix-halo`, env overridable.
- `--skip-oci` path: `--bin-dir`/`CRUCIBLE_BIN_DIR` supplies the
  engine root holding `bin/crucible` plus
  `lib/crucible/libcrucible_*.so` (all six) and `bin/LICENSE`
  when present (gufo tree-root pattern). Smoke = ELF + `ldd`
  (static-safe) on every required file, plus `crucible --help`
  and `crucible --version` (both exit 0, verified above) on the
  binary; a missing plugin fails (exit 1).
- `Dockerfile` build parallelism: `BUILD_JOBS` build arg
  defaults to `1`, mirroring upstream's `Dockerfile:11` (each HIP
  compile needs several GB of RAM); raise it only on larger
  hosts. The toolchain is removed only in the final cleanup
  layer (never mid-build, per the R4 rustup lesson).

## R5 — Verification performed (2026-12-21)

- `shellcheck runners/crucible-strix-halo/build.sh` exits 0;
  `./runners/crucible-strix-halo/build.sh --help` exits 0 and
  the help text matches the implemented flags.
- Stub packaging with `nfpm` 2.49.2 (`--skip-oci --bin-dir
  <stub-root>` with stub ELF trees from copies of `/usr/bin/true`
  under the verified names `bin/crucible`,
  `lib/crucible/libcrucible_{qwen4,flashnext,glm5next,inkling2,
  deepseekv41,nemochonk}.so`, plus `bin/LICENSE`; `ROCM_VERSION`
  set) produced `.deb` and `.rpm` under
  `<out>/rocm-gfx1151/` (exit 0). Inspected with `ar`/`tar`
  (deb) and `rpm -qp --requires`/`rpm2cpio` (rpm): both carry
  `Depends`/`Requires: strixd-rocm-nightly-gfx1151` +
  `strixd-rocm-nightly-gfx1151 (>= 10.4.0a20261221)` /
  `>= 10.4.0a20261221`; payloads land at
  `/opt/strixd/runners/crucible-strix-halo/bin/{crucible,LICENSE}`
  and `/opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_*.so`;
  the rpm `LICENSE` tag is `Apache-2.0`.
- Bad inputs verified non-zero: unknown flag (exit 2), bad
  version `1.0/bad` and `-1.0` (exit 1), invalid
  `--upstream-commit` (exit 1), bad `--pin-rocm-version`
  (exit 1), `--skip-oci` without `--bin-dir` (exit 1), a missing
  required plugin sibling (`libcrucible_nemochonk.so` removed;
  exit 1), and an over-length version OCI tag (exit 1).
- `docker build --check runners/crucible-strix-halo` passes
  ("Check complete, no warnings found"; lint only, no build run).
- Upstream apt/static-codec facts were verified in a stock
  `ubuntu:24.04` container (`apt-cache policy` candidates and
  the presence of the static `.a` archives listed above); the
  rustup installer pin (`ebecdaf4…4283a1`) was re-verified
  against the live `https://sh.rustup.rs` download on this date.
- Not verified: a real OCI build (full ROCm base pull + the two
  CMake/HIP plugin configurations + the cargo release build
  with static codecs + in-image smoke) was not run — only the
  stub packaging path, upstream source reading, and Dockerfile
  lint were exercised locally. A real OCI build remains for R6
  CI verification, together with `ldd` captures of the real
  binary and plugins.
- SonarCloud (`docker:S8549` on the cargo build): the Rust build
  now passes `--locked`, so the resolved dependency versions are
  pinned by the checked-in Cargo.lock instead of floating. (The
  same flag is already used for gufo's `rust_bundle` upstream:
  `cargo build --locked`.) Long-line Docker smells in the new
  file were split; the `PATH`/`LD_LIBRARY_PATH` ENV lines remain
  long, matching every sibling Dockerfile.

## R6 — nightly orchestrator, channel convention, and gate schema (2026-12-21)

- **Base-tag race fix (2026-12-23, issue #6):** the single matrix
  job ran the `rocm-nightly-gfx1151` leg in parallel with every
  `rocm-gfx1151` engine leg, but engine Dockerfiles layer on the
  same-day tag (`ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:<rocm-version>`)
  that only the base leg pushes — so all engine legs died at
  FROM resolution (nightly red 2026-12-21/22/23, channels all
  `null`). Engine legs now gate on `scripts/wait-for-rocm-base.sh`
  before dispatch: poll `manifest inspect` for the tag (120×60s
  when the base leg is in this run's matrix — the base leg took
  ~20 min on 2026-12-23; first probe succeeds immediately on
  reruns), probe once and fail fast when it is not. Job graph
  and publish gating are unchanged.

- Channel shape (prevailing, supersedes the R1-note suggestion to
  write `sha`/`tag` keys): the sibling `strixd-core` contract
  (`../strixd/crates/strixd-core/src/lib.rs`, re-verified this
  session) defines `RunnerRelease` as exactly
  `{version?, url?, sha256?}` with `validate()` requiring a
  non-blank whitespace-free `version`, a valid `https://` `url`,
  and 64 lowercase hex `sha256`. The updater therefore writes ONLY
  those three keys:
  - `version` = the upstream latest-release **tag** when the engine
    has releases, else the upstream **HEAD sha** of the commit that
    was built (this is why `version` may hold a sha: it is the
    checker's change-detection key — see below); for `rocm_base`,
    the resolved ROCm version (`10.4.0a20261221` at verification).
  - `url` = the GitHub Release asset URL of the `.deb`.
  - `sha256` = the SHA-256 digest of that `.deb` artifact (the
    `.rpm` digest is not recorded; both artifacts ship in the same
    release and Packages/repodata carry their own sums).
- Checker agreement (minimal fix on this branch): the object branch
  of `scripts/check-upstream-changes.sh` previously compared a
  `version`-only entry against the latest **tag** only, so a
  sha-valued `version` (untagged engines) never matched. It now
  ALSO accepts `version == upstream HEAD sha`. Proved live (2026-
  12-21, real checker + real `runners.json` copies, ROCm base pinned
  current): `{version: <llama.cpp HEAD d106dbe…>}` and
  `{version: v1.2.0}` both suppress `llama-cpp-rocm-gfx1151` from
  the matrix; `{version: 1111…}` keeps it. (An earlier fixture run
  left `.rocm_base` null, which correctly forces every
  `rocm-gfx1151` runner changed via the ROCm-change rule — kept as
  evidence of that interaction, not a checker bug.)
- Matrix mapping: the checker emits
  `{id, engine, upstream_repo, configuration, recipe_dir,
  upstream_sha, upstream_tag, rocm_version, rocm_url,
  rocm_filename}` per changed target (ROCm base:
  `id`/`engine` = `rocm-nightly-gfx1151`, `configuration` =
  `rocm-gfx1151`, `upstream_*` null). `nightly-build.yml` feeds
  that array verbatim into `strategy.matrix.include`; every matrix
  field reaches `run:` shells via `env:` only (never `${{ }}`
  interpolation into shell text).
- Build dispatch (flags verified from each `build.sh --help`, not
  guessed): ROCm base → `scripts/build-rocm-base.sh --push`
  (matrix `rocm_version`/`rocm_url` exported as
  `ROCM_VERSION`/`ROCM_TARBALL_URL`); llama-cpp →
  `runners/llama-cpp/build.sh --configuration <cfg>`; libosmos →
  `runners/libosmos/build.sh` (no `--configuration` flag exists);
  project-maya/gufo → respective `build.sh --configuration <cfg>`;
  crucible-strix-halo → `runners/crucible-strix-halo/build.sh` (no
  `--configuration` flag). All engine builds get
  `--upstream-ref <tag-or-sha> --runner-version <derived> --push`;
  `rocm-gfx1151` legs additionally get `--rocm-version <matrix
  rocm_version>`. Push uses each `build.sh`'s own `--push` path
  (after `docker/login-action` with `secrets.GITHUB_TOKEN`), not a
  separate build-push action, so image tagging stays owned by the
  R1–R5 scripts. `project-maya-vulkan`/`gufo-vulkan` are skipped
  with `::warning::` (R4 verified no upstream Vulkan) instead of
  failing the nightly; any other build failure fails its matrix
  leg and blocks `publish` (`needs: build`).
- Derived package version: `build.sh` sanitization requires a
  leading digit, so when the upstream tag is not version-like (or
  absent) the workflow passes `--runner-version 0.0.0+<run_id>`;
  the registry `version` (tag/sha) is recorded independently by the
  publish job. This keeps nfpm packaging working for untagged
  engines without inventing a fake registry version.
- nfpm install in CI: pinned `2.49.2` tarball downloaded over HTTPS
  and verified against the upstream `checksums.txt` before use
  (x86_64 `494554fc…ca1c15`, arm64 `c8fbda66…cefde` — verified by
  downloading the checksum file and the tarball this session;
  `sha256sum -c` exit 0 locally too).
- Action pins (all full 40-hex, re-verified live via
  `gh api repos/<owner>/<repo>/git/ref/tags/<tag>` this session;
  none had moved): checkout `3d3c42e5…` (# v7.0.1, already used),
  docker/login-action `8aa5831f…` (# v4.8.0),
  mozilla-actions/sccache-action `fd026686…` (# v0.0.11),
  actions/upload-artifact `ea165f8d…` (# v4),
  actions/download-artifact `d3f86a10…` (# v4),
  actions/configure-pages `983d7736…` (# v5),
  actions/upload-pages-artifact `7b1f4a7…` (# v4.0.0, re-pinned
  during run 51670139087 verification: v3 referenced
  `actions/upload-artifact@v4` by tag, which the org's
  `sha_pinning_required` policy rejects at job setup; v4.0.0 pins
  the nested upload to the allowlisted full SHA `ea165f8d…`),
  actions/deploy-pages `d6db9016…` (# v4). All are within the
  `Heretek-AI/.github` org allowlist patterns (verified against
  `org-actions-allowlist.json` on `main`) or github-owned.
  `docker/build-push-action` and `docker/setup-buildx-action` are
  NOT used (build.sh owns the OCI build+push), so no pin is needed.
  `softprops/action-gh-release` was initially used but zizmor flags
  it `superfluous-actions` (info severity, still non-zero exit,
  which fails the lefthook `workflow-audit` gate); the release step
  therefore uses the runner-preinstalled `gh release create` CLI.
- Release naming: `nightly-YYYYMMDD-<run_id>` (UTC date + run id),
  a prerelease holding every built target's `.deb`/`.rpm`. The
  registry `url` is derived deterministically as
  `https://github.com/<repo>/releases/download/<tag>/<deb-file>`.
- Bot commit (no org precedent found — searched
  `Heretek-AI/.github` and `Heretek-AI/strixd` workflow trees for
  `runners.json`/`git push`/`[skip ci]`/`contents: write` patterns
  this session; only `contents: write` scoped jobs exist, no
  established registry-commit pattern): the publish/promote jobs
  carry `contents: write` (top level stays `contents: read`),
  configure `github-actions[bot]`, `git add runners.json` (explicit
  path only), `git commit --signoff`, and push with the
  `x-access-token` URL form. Pushes made with `GITHUB_TOKEN` do NOT
  retrigger workflows (GitHub anti-loop rule), so the `[skip ci]`
  in the message is belt-and-braces, not the loop guard. Checkouts
  elsewhere use `persist-credentials: false`; the pushback steps
  authenticate via the env-injected token in the push URL instead
  of persisted credentials.
- `publish-apt-rpm-repo.sh` format decisions: APT layout
  `apt/dists/nightly/{Release,InRelease,Release.gpg,main/binary-<arch>/
  Packages[.gz]}` + `apt/pool/main/<files>` (copies; Pages serves
  them directly). Repository metadata is GPG-signed when
  `APT_GPG_KEY_FILE` is set: `InRelease` is the clearsigned
  `Release`, `Release.gpg` is its detached signature, and the public
  key is published at `/strixd-nightly.asc` (root); `rpm/repodata/
  repomd.xml.asc` carries the detached repomd metadata signature.
  The Pages workflow materializes repo secrets `APT_GPG_PRIVATE_KEY`
  (+ optional `APT_GPG_PASSPHRASE`) to mode-0600 runner-temp files,
  requires the key secret, passes only paths to the script, and
  removes the material in an `if: always()` step. The script keeps a
  loud-WARNING unsigned fallback for local/tests without a key;
  Pages fails before output if the key is missing. Rotation: replace
  the secrets; the next Pages publish re-signs and replaces the
  published public key. The initial 2026-12-24 deployment was
  unsigned while no key existed; signed from 2026-12-25 onward.
  Provisioned signing key: RSA 4096 sign-only, fingerprint
  `7F50FDB068975D3AE939DD353A519E42A0332B16` (expires 2029-12-24),
  private key + passphrase stored only as repo secrets
  `APT_GPG_PRIVATE_KEY` / `APT_GPG_PASSPHRASE` (passphrase-protected).
  Scanner: `dpkg-scanpackages` when present
  (CI installs `dpkg-dev`), else a python3-stdlib fallback that
  opens the `ar` archive and reads `control.tar.*` — exercised
  locally this session (this host has neither `dpkg-scanpackages`
  nor `dpkg-deb`; the fallback produced valid `Packages` for two
  stub `.deb`s). `Release` SHA256 section is always computed with
  python3 stdlib, paths sorted, fixed header order; `REPO_DATE`
  env overrides the `Date:` header for reproducible local tests.
  RPM: `createrepo_c` (or `createrepo`) when present — CI installs
  `createrepo-c`; without it the script exits 1 loudly with an
  install hint (verified locally: rc=1, no partial output). A
  hand-rolled repomd/primary writer was rejected as too deep a
  format to get silently wrong. The full path was verified locally
  with a Fedora-46 `createrepo_c` 1.2.6 extracted to scratch
  (`repodata/repomd.xml` + `primary.xml.zst` for two stub `.rpm`s;
  ubuntu-24.04's createrepo-c ships gzip primary — either encoding
  is standard repomd).
- Verified-gate schema (`strixd.verified-gate.v1`, defined here;
  consumed by `strixd` M11 "Export verified Gate Report (JSON)"):
  required fields — `schema` (must equal
  `"strixd.verified-gate.v1"`), `runner_id` (string; must match the
  dispatch input AND the nightly entry id), `result`
  (`"pass"`|`"fail"`; promotion requires `"pass"`), `sha256` (64
  lowercase hex; must EQUAL the current nightly `sha256` — promote
  exactly what was gated), `version` (non-blank, no whitespace;
  must equal nightly `version`). Optional: `url` (https; when
  present must equal nightly `url`), `hardware` (object, e.g.
  `{vendor_id, device}`), `evaluated_at` (RFC 3339 string),
  `metrics` (free-form object). Unknown top-level keys are ignored
  (forward-compatible). **S-38 evidence (2026-12-23, additive):**
  for `result == "pass"` the safety-guide validator additionally
  requires `outcome == "ok"`, `runner_image_digest` (64-hex,
  equal to the gated `sha256`), non-empty `lane` + `device`, a
  `workload` echo object, a `correctness` block
  (`prompt` non-empty, `passed: true`, `budget_tokens` positive
  int), and `evaluated_at` freshness (present, ≤24h old by
  default via `--max-age-hours`, ≤5m future skew; `--now`
  overrides the clock for tests). A pass without correctness
  evidence never promotes. Validation lives in
  `scripts/validate-gate-report.py` requires a detached cosign
  bundle (default `<report>.bundle`; `--bundle`) verified with
  `cosign verify-blob` against the pinned
  `verified-gate.yml@refs/heads/main` identity and GitHub Actions
  issuer before any field is trusted (#244; see the #244 section
  below). `promote-verified.yml` is dispatch-only (no `workflow_run`
  trigger) with inputs `runner_id` + `gate_run_id`; it accepts only
  a successful main-branch `verified-gate.yml` run's signed artifact
  downloaded via the GitHub API — never an arbitrary URL.
- `scripts/update-runners-json.py` (stdlib only, no network):
  `--id` accepts a runner id or `rocm_base`
  (`rocm-nightly-gfx1151` alias); `--channel verified` without
  explicit values copies nightly exactly; explicit verified values
  must match nightly unless `--force`. Writes are atomic (temp
  file in the same directory + `os.replace` + fsync), preserve key
  order and `indent=2` + trailing newline formatting, print the
  resulting entry JSON, and are idempotent. Stub matrix verified
  locally (mktemp copy): nightly set (runner + rocm_base), verified
  copy identical, verified-mismatch/bad-sha/bad-url/bad-version/
  unknown-id all rc=1, idempotent rerun rc=0, no temp leftovers,
  `jq empty` + the ci.yml structural check pass after updates.
  Gate validator stub matrix also verified (pass/fail-result/
  sha-mismatch/schema-mismatch/id-mismatch).
- Verification performed (2026-12-21, this branch):
  - `shellcheck scripts/*.sh` exit 0; `bash -n` on all touched
    scripts clean; `python3 -m py_compile` clean on both new
    python scripts.
  - `actionlint .github/workflows/*.yml` exit 0 (both new
    workflows, including the reusable-call format it otherwise
    warns on — the lefthook ignore for that one message was not
    needed).
  - `uvx zizmor@1.33.1` on both workflows: `No findings to report`
    (rc=0) after the `gh release create` switch; 4 suppressed are
    the repo-baseline advisories.
  - Updater + gate-validator stub matrices and the publisher stub
    run above; checker fixtures in the checker bullet above.
- Not verified (requires main-branch context / secrets; do not read
  silence here as success): a live nightly run end-to-end (real
  OCI builds of the multi-GB ROCm base + all engines, GHCR pushes,
  the dated GitHub Release, the bot commit to `main`, and the
  Pages deploy); `resolve-runner.yml` routing to a real `stx-halo`
  host (the probe degrades to `ubuntu-24.04` without
  `RUNNER_PROBE_TOKEN`); a real `promote-verified.yml` dispatch
  against a live gate report; GPG-signed APT `Release` (unsigned
  by design until a key exists); `createrepo-c`/`dpkg-scanpackages`
  from ubuntu-24.04 apt (locally verified via Fedora createrepo_c +
  the stdlib fallback scanner instead).
- Reviewer fixes (before PR): the change matrix is emitted
  compact (`jq -c .`) — pretty JSON in `$GITHUB_OUTPUT` truncated
  at the first newline and broke `fromJson` on the cron path;
  release assets are staged per-target (`packages-<id>.tar.gz`
  carrying that target's exact `.deb`/`.rpm`, registry URL points
  at the tarball) so same-basename configurations cannot
  overwrite each other; the publisher stages per-target
  subdirectories in both pool and rpm trees and scans from the
  apt root so `Filename:` resolves correctly (the fallback
  scanner now emits MD5sum/SHA256 and honors `APT_COMPONENT`);
  the landing page and script comments now give the
  `[trusted=yes]` source line apt actually requires for the
  unsigned repo; the updater re-validates the copied triple on
  promote and both validators use `\Z`-anchored sha256 matching
  (a trailing newline no longer sneaks past); `evaluated_at` is
  parsed as RFC 3339 (seconds optional, offset or `Z`); the two
  ROCm-base runner-id aliases are interchangeable in gate
  reports; bot checkouts pin `ref: main` and both registry
  writers share one concurrency group; release creation is
  rerun-safe (reuse + `upload --clobber`); the publisher resolves
  `createrepo_c` before creating any output (no partial tree on
  the loud-fail path); and the `force_all` matrix is projected to
  the checker's emitted shape (no nested `channels`).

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

## S-14 — runners.json manifest truth (2026-12-21)

- Removed `project-maya-vulkan` and `gufo-vulkan` from
  `runners.json` (8 -> 6 entries). Both `build.sh` files reject
  `vulkan` (R4 verified: no upstream Vulkan build for either
  Engine); the entries advertised builds that cannot exist.
  `llama-cpp-vulkan` stays — llama.cpp genuinely builds Vulkan.
- Added `scripts/check-runners-consistency.py`, wired into CI:
  every entry's `configuration` must be accepted by its
  `recipe_dir/build.sh` `case "$CONFIGURATION"` accepting (`;;`)
  branches, and `Dockerfile`/`nfpm.yaml`/`build.sh` must exist.
  An explicit `vulkan) die ...` rejection branch never counts as
  accepted. Verified: the pre-fix manifest fails naming both
  vulkan entries; the fixed manifest passes
  (`runners.json consistency OK: 6 entries`).
- Removed the now-dead maya/gufo-vulkan skip legs from
  `nightly-build.yml` (dispatch + collect); a vulkan matrix entry
  for those Engines can no longer be emitted because
  `check-upstream-changes.sh` matrices derive from `runners.json`.

## S-13 (strixd-runners) — validator tests + gate completion (2026-12-21)

- Added `tests/` (stdlib `unittest`, black-box CLI subprocess tests):
  `test_validate_gate_report.py` (16 cases: exact-match pass incl.
  rocm alias handling via manifest fixtures; uppercase/short/
  63-char-prefix/different sha256, version-prefix and url
  mismatches, http url, fail result, bad schema, runner-id
  mismatch, missing sha256, naive `evaluated_at`, non-object
  `hardware`, unknown runner), `test_update_runners_json.py`
  (15 cases: nightly write + atomicity, exact promotion,
  `--force` verified write, `rocm_base` target; uppercase/short
  sha256, whitespace version, http/host-less url, verified
  mismatch without force, null-nightly promotion, unknown id,
  missing sha256), and `test_check_runners_consistency.py`
  (12 cases pinning the S-14 case-arm parser + CLI gate).
  43 tests pass locally (`python3 -m unittest discover -s tests`).
- Tests scrub the scripts' env-fallback variables from the child
  environment (hermetic under a polluted parent env, verified);
  updater verified-mismatch cases isolate sha256-prefix and url
  differences with version unchanged.
- Mutation proof: replacing the validator's exact nightly-sha256
  equality with a 63-char prefix check makes the prefix case
  wrongly pass (rc=0 against the mutant) while the shipped test
  asserts failure — the equality->prefix mutation is caught.
- CI: shellcheck now covers `runners/*/build.sh` in addition to
  `scripts/*.sh`; actionlint 1.7.12 is installed SHA-256-verified
  (amd64 `8aca8db9…`, arm64 `325e971b…`, computed by downloading
  the release tarballs) and run over `.github/workflows/*.yml`;
  the unittest suite runs in the validate job.

## S-35 (runners side) — supports{} + publication gate (2026-12-21)

- `runners.json`: llama-cpp entries (the only Engine with
  `b<N>` builds and a draft-kinds concept) now carry
  `"supports": {"draft_kinds": [], "min_build": null}`. Other
  Engines omit `supports` (no capability claims without evidence).
  Current core `RunnerEntry` (strixd) has no `deny_unknown_fields`,
  so the additive key parses today; the core-owned selection
  enforcement is flagged to Depth-0 in the PR (exact proposal:
  `RunnerEntry.supports: Option<RunnerSupports>` with
  `draft_kinds: Vec<String>` + `min_build: Option<u64>`,
  `select_release` refusing a `b<N>` release below `min_build`
  naming the entry).
- New `scripts/check-publication-gate.py`, wired into CI
  (default mode) and as a strict step
  (`--require-populated`) in the nightly publish job before the
  `runners.json` bot commit. Default mode: all-null manifest
  passes (pre-first-publish back-compat); once any nightly is
  populated, every entry + `rocm_base` must be populated.
  Validates supports shape (unknown keys, bool/zero `min_build`,
  duplicate/empty `draft_kinds`), channel triples
  (version/url/sha256), verified==nightly equality, and the
  `min_build` floor against `b<N>` versions (naming the entry).
  Never gates on tag ordering.
- `tests/test_check_publication_gate.py` (12 cases) + updater
  supports-preservation. 55 tests total pass.

## S-43 (prep slice) — catalog signing harness + identity proposal (2026-12-21)

- Per Depth-0 coordination, the S-43 signing identity is a
  cross-repo contract with strixd S-16 (`Heretek-AI/strixd#41`)
  and is not yet confirmed; this slice publishes nothing.
  `docs/SIGNING.md` carries the concrete proposal (keyless
  cosign 3.1.7 bundles, issuer
  `https://token.actions.githubusercontent.com`, per-workflow
  subject allowlist for nightly-build/promote-verified @
  `refs/heads/main`, rotation via workflow-path binding,
  revocation via verifier allowlist) for Depth-0 to relay.
- `scripts/sign-runners-json.sh`: dry-run by default; local-key
  sign/verify for tests (cosign 3.1.7 needs an explicit
  empty-tlog `--signing-config` for offline local keys —
  `--tlog-upload=false` is rejected with the default config;
  verified end-to-end: sign -> verify OK -> tampered catalog
  refused); keyless signing refused unless
  `SIGNED_CATALOG_IDENTITY_CONFIRMED=1`; keyless verify refused
  without explicit `--identity-regexp` + `--issuer`. No identity
  is hardcoded. No publication workflow calls it yet.
- Cosign 3.1.7 pinned in CI by SHA-256 (amd64 `51c91de4…`,
  arm64 `c84ae4e7…`, computed from downloaded release binaries);
  `tests/test_sign_runners_json.py` (4 cases). 59 tests total.

## S-45 — pointer/catalog watchdog (2026-12-21)

- New `scripts/watchdog-pointers.py` + daily
  `.github/workflows/watchdog.yml` (cron `17 7 * * *` +
  dispatch; always runs, no job-level `if`): probes live
  `runners.json` nightly pointers against `nightly-*` releases
  (every pointer tag must exist; the latest release must be
  referenced by ≥1 pointer — a published release whose bot
  commit missed is stale) and the Pages APT `Release` (SHA256
  section must match live `Packages`/`Packages.gz`; `Packages`
  must contain a Filename+SHA256 stanza). Pre-first-publish
  state is explicit `awaiting-first-publish` (verified live
  against the repo: no releases, Pages 404, exit 0), never a
  silent skip — the Hal0 green-skip lesson.
- Exactly-one-issue semantics in the workflow: stale/error
  creates or comments the single `Watchdog: stale runners
  pointer/catalog` issue and fails the job; healthy/awaiting
  closes it. Signed-pointer verification (S-43) is a separate
  step gated on a tracked `runners.json.bundle` AND
  `WATCHDOG_SIGNING_IDENTITY_CONFIRMED=1` with pinned cosign —
  inactive until Depth-0 confirms the identity (see
  `docs/SIGNING.md`), and says so plainly when inactive.
- `tests/test_watchdog_pointers.py` (11 pure-logic fixtures).
  70 tests total (1 skip without a local cosign binary).

## Tier C dispositions recorded (2026-12-21)

- S-61 (#18): spike only — see `docs/EXTERNAL_RUNNER_SPIKE.md`.
  Trigger (a named/adopted vendor Engine) is unmet: core
  `Engine` is a closed 5-variant enum of in-tree Engines and no
  vendor Engine is named anywhere. No manifest entry added (a
  digest-less placeholder would fail the spike's own acceptance
  rule). Proposed digest-pinned, never-auto-selected shape is
  documented for Depth-0/core confirmation.
- S-76 (#19): DEFERRED until S-16 signing (strixd#41) + a signed
  core APT/RPM repo exist. Today the Pages APT repo is
  explicitly unsigned (index instructs `[trusted=yes]`);
  building the bootstrap/mirror ecosystem now would anchor trust
  to nothing. `apt install strixd` from a signed repo is the
  preferred path. Disposition also recorded on issue #19.

## S-76 (#19) — signed one-line bootstrap + signed core repository (2026-12-25)

- **Signed repository live:** Pages APT/RPM repo is GPG-signed with
  repository key fingerprint `7F50FDB068975D3AE939DD353A519E42A0332B16`
  (`InRelease` clearsigned, `Release.gpg` detached, `repomd.xml.asc`,
  public key `/strixd-nightly.asc`; verified with `gpg --verify` Good
  signatures). Secrets: `APT_GPG_PRIVATE_KEY` / `APT_GPG_PASSPHRASE`.
- **Core package mirror + parity:** core `strixd` stable release
  `v0.1.1` (first release published 2026-12-25 after fixing the release
  workflow's stale Bun 1.3.14 pin to 1.4.4 for lockfile v2) is mirrored
  by the Pages job: `scripts/fetch-core-release.py discover` selects the
  newest stable release carrying `SHA256SUMS.txt`, verifies the
  checksum file against the GitHub release API `sha256` digest and saves
  `release.json`; `stage` validates the tag/asset names and API digests,
  downloads `strixd_<ver>_amd64.deb` and `strixd_<ver>-1.x86_64.rpm`,
  verifies each against BOTH `SHA256SUMS.txt` and the API digest, copies
  them to `PKG_DIR/core-strixd/`, and writes `verified.json` for parity.
  (Note: appending a signed S-16 channel manifest to an already-published
  release is rejected by GitHub immutable releases; the mirror therefore
  authenticates immutable release assets via API digests + SHA256SUMS.)
  `scripts/check-pages-parity.py` runs before upload and verifies every
  runner/rocm_base nightly package digest matches `runners.json`, core
  package digests match `stable.json`, APT `Packages` matches pool files,
  `Packages.gz` matches `Packages`, and the `Release` SHA256 section
  matches the dist files.
- **Signed bootstrap:** `scripts/install.sh` (Debian/Ubuntu amd64 APT
  first). Pins the repository key fingerprint, downloads and verifies
  `strixd-nightly.asc`, installs a `signed-by` keyring (never
  `[trusted=yes]`), writes the signed APT source, runs `apt-get update`
  and installs `strixd` (+ optional `--runner
  libosmos|project-maya|gufo|crucible-strix-halo|llama-cpp`). Supports
  `--dry-run` (no writes, no root required) and `--channel nightly`
  (stable suite not published yet; rejected clearly). Published by
  `publish-apt-rpm-repo.sh` as `/install.sh`, `/install.sh.asc`, and
  versioned `/install-<run_id>.sh` + `.asc`; the index page links them
  and shows verification. Watchdog probes fingerprint + installer
  signature on each run and marks stale on failure.
- **Verification:** tests cover core manifest discover/stage validation
  and tamper rejection, parity checks/tamper detection, signed install
  files + signatures, and bootstrap static/dry-run behavior. Live Pages
  refresh run 51733991894 succeeded: signed repo now carries 8 packages
  including `strixd 0.1.1` (core-strixd pool) plus `install.sh`,
  `install.sh.asc`, `install.sh-<run_id>.sh(.asc)`, parity gate passed.
  Live Debian 13 container verification: downloaded pinned key
  (fingerprint `7F50FDB0…`), `gpgv` Good signature on `install.sh.asc` /
  `install.sh`, `--dry-run` succeeded, real install fetched `strixd
  0.1.1` from the signed InRelease repository (signed-by keyring; no
  `[trusted=yes]`), `dpkg-query` shows `strixd 0.1.1 install ok
  installed`. Note: core S-16 `stable.json` signing dispatch remains
  blocked by GitHub immutable-release append (`HTTP 422`); the Pages
  core mirror authenticates immutable assets via release API SHA-256
  digests + `SHA256SUMS.txt` (documented above).
## S-43 wiring — confirmed identity, publication signing (2026-12-21)

- Depth-0/user CONFIRMED the `docs/SIGNING.md` proposal as the
  single program signing identity (per-workflow subjects,
  cosign 3.1.7 keyless bundles). Harness gate flipped:
  `--keyless` signs by default (explicit flag required),
  `SIGNED_CATALOG_IDENTITY_CONFIRMED=0` kill-switch retained,
  keyless verify defaults to the confirmed allowlist regexp +
  GitHub Actions issuer (env/flag overridable).
- `nightly-build.yml` publish job: SHA-pinned cosign install,
  sign + self-verify after the strict publication gate,
  bundle attached to the dated nightly release
  (`gh release upload --clobber`, rerun-safe like the existing
  asset step), bot commit now includes `runners.json.bundle`
  (porcelain check covers the untracked bundle). Job gains
  `id-token: write`.
- `promote-verified.yml`: same install/sign/self-verify before
  its bot commit (promotion equality binds the signed bytes);
  `id-token: write` added.
- Watchdog verify step flipped to confirmed
  (`WATCHDOG_SIGNING_IDENTITY_CONFIRMED=1` + confirmed regexp);
  CI verifies any tracked bundle when present. No bundle is
  tracked yet and no publish is fabricated: the first signed
  catalog lands with the first populated nightly channel.

## ADR-0005 glossary amendment applied (2026-12-22)

- `GLOSSARY.md` updated with the Depth-0/user-accepted
  ADR-0005 §4 text verbatim (strixd PR #119 diff; upstream ADR
  file still reads Proposed there — acceptance is the
  2026-12-21 Depth-0/user decision relayed to this repo): Recipe slimmed to file
  facts + footprint (launch flags removed), new Tune and
  Assignment entries, Route maps to one Assignment, Slot
  unchanged. This repo has no drift pin/checker (S-24 mirror
  not present here: no `scripts/check-drift.py`), so this is a
  glossary-only change; x3 byte-identity is Depth-0's check
  over the reported `sha256sum GLOSSARY.md`.

## S-43 SAN alignment (2026-12-22)

- Signing identity amended from the OIDC `repo:` subject claim
  to the Fulcio URI SAN form, matching strixd#110 (`ca2392e`:
  cosign `--certificate-identity` matches the cert SAN, which
  Fulcio sets to the GitHub job-workflow URL; verified against
  pinned cosign 3.1.7 `--help`). Identities:
  `https://github.com/Heretek-AI/strixd-runners/.github/workflows/nightly-build.yml@refs/heads/main`
  and `.../promote-verified.yml@refs/heads/main`. Harness
  default regexp, nightly/promote exact self-verify pins, and
  the watchdog regexp updated; per-workflow two-subject
  allowlist and fail-closed behavior (dry-run default,
  kill-switch) retained. No catalog signed by this change:
  first signed publish still waits for the first populated
  nightly channel.

## R4 follow-up — gufo removed from runners.json (CI XRT blocker, 2026-12-23, issue #34)

- The gufo nightly leg cannot build in CI: `runners/gufo/Dockerfile`
  requires a prebuilt XRT prefix via `XRT_DIR`/`XRT_PREFIX`, XRT
  has no distribution package, and upstream builds it Nix-only
  (see R4 gufo section above). GitHub-hosted runners have no XRT
  prefix, so the leg fails at configure — observed on nightly
  run 51404543852 after the base-tag race (#31) and API-auth
  (#32) fixes. Because the publication gate requires every
  nightly channel populated, gufo blocked publication for all
  runners.
- Decision (owner, 2026-12-23): remove `gufo-rocm-gfx1151` from
  `runners.json` (S-14 precedent for unbuildable entries).
  Local builds are unchanged: `runners/gufo/build.sh` with
  `XRT_DIR`/`XRT_PREFIX` set still works where a prebuilt XRT
  prefix exists, and the recipe/Dockerfile stay in-tree.
- Re-add criteria tracked in issue #34: bake a pinned prebuilt
  XRT into the gufo image (or wire another reproducible XRT
  source), green CI leg, entry restored + channel populated.
  Issue #4 (R4) stays open until gufo publishes.

- **Oversized release assets split (2026-12-23, issue #6):** nightly
  run 51413462784 built all six legs green, then publish died
  uploading `packages-llama-cpp-rocm-gfx1151.tar.gz` — GitHub
  caps release assets at < 2 GiB (HTTP 422) and deb+rpm together
  were ~2.2 GiB. Staging moved to
  `scripts/stage-release-assets.sh`: each target's `.deb` and
  `.rpm` upload as separate `<target>-<package>` assets (each
  ~1.1 GiB, under the cap), and the runners.json nightly URL
  names the `.deb` asset — the exact file whose SHA-256 the
  channel records — so one-URL downloaders verify unchanged.
  (An earlier split-tarball draft was replaced during review
  because the recorded URL must resolve to a real asset.)
- **ROCm base zstd payloads (2026-12-24, issue #6):** nightly
  run 51466974457 built all six legs green, then publish died
  on the ROCm base RPM: the gzip `strixd-rocm-nightly-gfx1151`
  deb+rpm pair measured ~2.43 GB *each* (tree 9.87 GB), over
  the 2 GiB asset cap even after per-package staging.
  `runners/rocm-nightly-gfx1151/nfpm.yaml` now sets
  `deb.compression: zstd` / `rpm.compression: zstd` (nfpm
  2.49.2): measured on the 10.4.0a20261223 tree, deb 1.42 GB
  and rpm 1.52 GB, both payloads verified (deb
  `data.tar.zst`, rpm zstd payload via `rpm -qpi`/`rpm2cpio`).
  `stage-release-assets.sh` additionally refuses any staged
  asset >= 2 GiB by name before upload.
- **cosign keyless sign --yes (2026-12-24, issue #6):** nightly
  run 51478673794 built all six legs (crucible 72m) and uploaded
  release assets, then publish died at
  `sign-runners-json.sh --keyless`: cosign 3.1.7's interactive
  confirmation prompt declined on EOF stdin ("user declined the
  prompt"). `sign-blob` now passes `--yes` in both keyless and
  local harness paths (flag verified against the pinned cosign
  3.1.7 binary). Regression test fakes cosign and asserts
  `--yes` reaches `sign-blob`.
- **Immutable-release draft flow (2026-12-24, issue #6):**
  nightly run 51493487538 got through asset upload and keyless
  signing, then died attaching `runners.json.bundle`:
  HTTP 422 "Cannot upload assets to an immutable release".
  The dated release is now created as a draft, the bundle is
  attached while still draft, and a Publish step un-drafts it
  (`gh release edit --draft=false`) before the runners.json
  commit. Residual: a rerun after full publish still cannot
  clobber (immutable) — accepted; the commit step is last.
  The burned immutable release from 51493487538 was deleted;
  the next nightly is a fresh full run.
- **Nightly runners.json via bot PR (2026-12-24, issue #6):**
  run 51509016672 completed the draft-first publish (release +
  bundle live, immutable-safe) but the final direct push to
  `main` was rejected GH013: the `keep summer safe` ruleset
  requires changes through a pull request plus the
  `hygiene / No machine-local paths` status check (no approval
  required, no bypass actors). The publish job now pushes a
  `nightly/<tag>` bot branch, opens the PR, and enables
  auto-merge; the required hygiene check runs on that PR and
  the merge lands once green. Pages job stays gated on the
  publish job succeeding.
- **Publish job needs pull-requests: write (2026-12-24, issue
  #6):** run 51523471238 built all legs and published the
  release (draft-first + bundle attach clean), then the bot-PR
  step failed `Resource not accessible by integration
  (createPullRequest)` — the publish job granted only
  `contents: write` + `id-token: write`. Added
  `pull-requests: write` to the publish job permissions. The
  run's `nightly/<tag>` branch carries the updated
  runners.json; a fresh dispatch after merge supersedes it.
- **GHCR push retry (2026-12-24, issue #6):** nightly run
  51538760187 compiled crucible for ~65 min, then the image
  push died with `unknown blob` from GHCR mid-push — one
  transient registry error discarded the image, packages, and
  the publish. All engine `build.sh` scripts and
  `scripts/build-rocm-base.sh` now push via a `push_image`
  helper: 3 attempts, 10s/20s backoff, die only after the
  third failure. Guarded by `tests/test_push_retry.py`
  (no direct `$ENGINE push` outside the helper).
- **Protected-branch landing via GitHub App (2026-12-24, issue
  #6):** run 51551867267 got all legs green and the release
  published, then died at PR creation: "GitHub Actions is not
  permitted to create or approve pull requests". Root causes
  stack: (1) direct pushes to main are ruleset-rejected;
  (2) org setting blocks Actions PR creation; (3) PRs whose
  head commit is authored by the workflow token never trigger
  required checks (hygiene never ran on PR #44), so
  auto-merge stalls. Durable fix: `scripts/land-registry-change.sh`
  lands via bot branch + PR + auto-merge as a GitHub App
  (`actions/create-github-app-token`, SHA-pinned), used by both
  nightly publish and promote-verified. **Requirement:** an
  App with Contents+Pull-requests write installed on this repo;
  set repo variable `APP_ID` + secret `APP_PRIVATE_KEY`. Until
  provisioned the landing step fails loudly after pushing the
  branch (manual PR steps printed) — releases still publish.
  PR #44 (run 51551867267 branch) was opened manually; its
  hygiene check never runs (bot-authored head), so it needs a
  human-authored dummy commit or closure in favor of the next
  nightly. Same change fixes two CodeRabbit findings on #44:
  promote-verified no longer pushes to main directly, and the
  Pages job seeds unchanged packages from the latest nightly
  release so incremental builds retain them.
- **[skip ci] suppresses the required check (2026-12-24):**
  landing helper commits carried `[skip ci]` in the subject
  (belt-and-braces from the direct-push era). On a PR head
  that marker skips ALL workflow runs — including the required
  `hygiene / No machine-local paths` check — so nightly PRs
  #44/#46 sat BLOCKED with the check absent (not bot-author
  suppression: #44's human-opened PR also lacked runs).
  Marker removed from land-registry-change.sh; #46 unstuck
  with a human-authored empty retrigger commit (94a781e).
- **Pages decoupled from publish (2026-12-24, issue #6):**
  the Pages job needed the whole publish job, so a landing
  failure (missing App credentials) skipped APT/RPM
  publication for an already-published release (run
  51567206058; CodeRabbit finding on PR #46). Pages now needs
  `[changes, build]` directly; its latest-release seeding
  retains unchanged packages and recovers skipped runs.
  Also corrected: the recurring "[skip ci] suppresses
  checks" diagnosis — the literal marker token in a PR head
  commit SUBJECT (even mid-sentence, e.g. "drop [skip ci]
  from...") suppresses all Actions runs for that PR; bot
  authorship was a red herring (#44/#46/#47 all stalled on
  subjects containing the token).
- **Correction (2026-12-24):** the ci-skip suppression scans
  the full commit message (subject AND body) of PR commits —
  #48 stalled because a non-head commit body mentioned the
  token while documenting the fix; amending it out restored
  runs. Never write the literal marker in any PR commit
  message in this repo. Nightly channels populated on main
  via PR #46 (run 51567206058); issues #5/#6 closed.

## R4 follow-up — gufo XRT + Loom baked into the image (2026-12-24, issue #34)

- **XRT + amdxdna plugin stage** (`runners/gufo/Dockerfile` stage 1,
  `xrt-builder`): builds the same matched pair pinned by upstream
  gufo `.devops/nix/xrt/default.nix` — XRT
  `06c43a7f93fee129d32def1d372e17a8e69c05d2` and xdna-driver
  `010b7d2fbcb10b5412cdf829e0a53728f43de01d` (plugin 2.26.0) — from
  codeload tarballs whose SHA-256 (and every XRT submodule gitlink at
  its recorded commit: aiebu, ELFIO, cxxopts, zstd, GSL,
  dma_ip_drivers, Detours, XDP, aie-codegen, aie-regdb) is verified
  before extraction. Upstream's Nix patches are reproduced (Alveo
  driver/DKMS off, `-Werror` dropped, graphviz/wget spec stub,
  aie2ps spec generation skipped, OpenCL ICD inside the prefix) and
  the plugin uses `xdna-wrapper.CMakeLists.txt` with the
  `MAP_LOCKED`→`MAP_POPULATE` buffer patch. Prefix installs to
  `/opt/xilinx/xrt` and is copied into the final stage with
  `ldconfig` + `XILINX_XRT=/opt/xilinx/xrt`; `XRT_DIR`/`XRT_PREFIX`
  stay optional override build args.
- **Loom upstream stage** (`loom-builder`): gufo's own configure
  previously built hrx-system v0.3.0 (`e2c41a720363911c04606ce0f4417e2d55630352`)
  at build time (3600 steps) and failed on a rate-limited GitLab
  `libdrm` FetchContent. Stage 2 mirrors upstream
  `.devops/nix/hrx/loom-runtime.nix`: verifies the hrx-system tarball
  SHA-256, prefetches every locked dependency with
  `runners/gufo/loom/hrx-deps.py` (SHA-256 verified; libdrm headers
  come from Ubuntu `libdrm-dev` via
  `FETCHCONTENT_SOURCE_DIR_LIBDRM_HEADERS`), builds `loom_upstream`
  and exports the prefix via `loom/export_upstream.py`, passed as
  `GUFO_LOOM_UPSTREAM=/opt/gufo/loom-upstream` (gufo's runtime.cmake
  revision check rejects a mismatched export). Vendored scripts come
  from `gufo-org/gufo@3b440f2445c2901626220821dc0f0ebb7b6a52c1`.
- **Verification (local spike, 2026-12-24, base
  `ghcr.io/heretek-ai/strixd-rocm-nightly-gfx1151:10.4.0a20261223`,
  gufo upstream main `3b440f2445c2901626220821dc0f0ebb7b6a52c1`):**
  full OCI build exit 0; in-image configure/build installed `bin/gufo`
  + `lib/gufo/libgufo_npu_xrt.so` + `lib/gufo/libloom_text_embed.so`;
  `gufo --help` and `gufo --version` ran (14 extensions, provider
  `loom-text: available`); `ldd` on `libgufo_npu_xrt.so` and
  `libxrt_driver_xdna.so.2` reported no missing libraries; full
  `build.sh` packaging produced both
  `strixd-runner-gufo_0.0.0+spike_amd64.deb` (235 MB) and
  `strixd-runner-gufo-0.0.0+spike-1.x86_64.rpm` (237 MB). Full OCI
  image 15.8 GB (base 12.5 GB).
- **Registry onboarding (issue #34)**: `runners.json` cannot gain a
  null channel or change without a signature bundle minted by the
  trusted main workflow (the strict publication gate refuses a
  mixed null/populated set, and CI verifies the tracked bundle), so
  gufo was staged in `scripts/onboarding-runners.json`. The change
  matrix union-builds onboarding entries not yet in `runners.json`;
  the nightly publish job admits each built onboarding target
  (`scripts/admit-onboarding-runners.py`) before populating nightly,
  so the strict gate sees a complete manifest, signs the catalog, and
  lands the registry PR. Local checks:
  `check-runners-consistency.py` passes, `shellcheck` clean, Python
  tests 108 passed, `check-upstream-changes.sh` includes the onboarding
  target in its matrix.
- **CI verification (nightly runs 51670139087 + 51677627748, 2026-12-24):**
  run 51670139087 built both gufo (via onboarding) and libosmos green,
  then exposed two publish-step issues fixed in PR #53: the admission
  step passed `$RUNNER_TEMP/built.json` (outside the workspace) to
  `admit-onboarding-runners.py`, which enforces workspace-contained
  paths, and the Pages job's `upload-pages-artifact@v3` internally used
  an unpinned `actions/upload-artifact@v4` tag rejected under the org
  `sha_pinning_required` policy (re-pinned to v4.0.0; Pages enabled
  with workflow build type). Run 51677627748 then went green through
  both builds, release publication `nightly-20261224-51677627748`,
  `runners.json` admission/signing/verification, and Pages deployment
  (APT `InRelease`/`Release`/`Packages.gz` and RPM `repomd.xml` return
  200 at `https://heretek-ai.github.io/strixd-runners/`). The publish
  job's only failure was the expected loud manual-landing path (no
  `APP_ID`/`APP_PRIVATE_KEY` yet); the pushed branch landed as PR #54,
  restoring `gufo-rocm-gfx1151` with populated nightly `v0.45.0`
  (sha256 `bcf1e081…`, signed `runners.json.bundle` updated) and
  advancing libosmos to `v0.37.1`. `scripts/onboarding-runners.json`
  is now empty (gufo admitted); re-add an onboarding entry only for a
  future runner that cannot enter `runners.json` before its first
  green build.
- **App landing verification follow-up (run 51709693148, 2026-12-25,
  `targets=libosmos-rocm-gfx1151`):** single-target dispatch via the
  new `targets` input built libosmos green (~10 min), signed and
  published `nightly-20261225-51709693148`, and Page metadata steps
  materialized/used/removed the GPG signing key and signed the
  repository. The App token step failed with `Invalid keyData`: the
  v3.5.0 upgrade commit had accidentally emitted literal
  `${ vars.APP_ID }` / `${ secrets.APP_PRIVATE_KEY }` strings instead
  of `${{ ... }}` expressions (a template-escaping regression), so the
  action never received the key; additionally v3.5.0's
  `universal-github-app-jwt` requires PKCS#8 PEM while GitHub App
  downloads are typically PKCS#1 (`BEGIN RSA PRIVATE KEY`). Fixed by
  restoring the expressions and adding a `Normalize GitHub App private
  key (PKCS#8)` step (openssl `pkcs8 -topk8 -nocrypt` for PKCS#1,
  pass-through for PKCS#8) before `create-github-app-token` in both
  nightly and promote workflows; the normalized key is passed via
  step output and temp files are removed immediately.
- **Per-target Pages seeding (runs 51709693148 / 51711739760, 2026-12-25):**
  targeted incremental dispatches exposed a latent seeding bug: the
  Pages seed step downloaded only the single latest release, so when
  the latest release was itself incremental (only libosmos), all other
  targets vanished from the published APT/RPM repo. Fixed with
  `scripts/seed-pages-packages.py`: walks non-draft releases newest
  first, downloads the newest complete (`deb`+`rpm`) asset pair per
  target not in the current build matrix, skips drafts, and leaves
  never-published targets to the current build. Tests cover per-target
  selection, incomplete pairs, drafts, matrix skip, and no-prior target.
  Also verified signed Pages metadata (InRelease clearsigned, Release.gpg,
  repomd.xml.asc, strixd-nightly.asc) live with fingerprint
  `7F50FDB0…` and good signatures for all three files.
- **App landing verification (run 51688450079, 2026-12-25, `force_all`):**
  all seven build legs succeeded (rocm base, llama-cpp vulkan/rocm,
  libosmos, project-maya, crucible-strix-halo, gufo); publish completed
  update/gate/signing/verification and published
  `nightly-20261225-51688450079`. With `APP_ID=6385194` +
  `APP_PRIVATE_KEY` configured, **Mint landing token** succeeded, the
  App pushed `nightly/nightly-20261225-51688450079`, and opened PR #56
  as `app/strixd-runners-landing` with required CI checks running
  (proving App credentials, repo scope, and label permissions work).
  The only remaining failure was `gh pr merge --auto --merge`:
  `GraphQL: Auto merge is not allowed for this repository
  (enablePullRequestAutoMerge)` because repo setting `allow_auto_merge`
  was false. Enabled `allow_auto_merge=true` and documented it as a
  repository prerequisite in `docs/GITHUB_APP.md`; PR #56 then merged
  via auto-merge. Also upgraded the token action from v1.11.7 to
  v3.5.0 (`actions/create-github-app-token@acaece7d…`): v1.11.7 warned
  that `permission-contents`/`permission-pull-requests` are unsupported
  inputs, while removing them makes zizmor fail high-severity
  `dangerous use of GitHub App tokens` for an unscoped installation
  token (CI caught this on PR #57); v3.5.0 supports both scoped
  permission inputs, satisfying zizmor and minting a Contents:write +
  Pull-requests:write token.
- **End-to-end green verification (run 51714523909, 2026-12-25,
  `targets=libosmos-rocm-gfx1151`):** all jobs succeeded:
  `Normalize GitHub App private key (PKCS#8)` → `Mint landing token`
  (v3.5.0 scoped) → `Land runners.json via protected-branch PR`
  opened App-authored PR #63 which auto-merged; Pages seeded the
  newest complete package pair per target (six targets from release
  51688450079 + freshly built libosmos from 51714523909), restoring
  the full repository (APT Packages + RPM primary show all 7 packages:
  rocm base, crucible, gufo, libosmos, llama-cpp rocm/vulkan,
  project-maya) and deploying signed metadata (`InRelease`,
  `Release.gpg`, `repomd.xml.asc`, `strixd-nightly.asc`;
  `gpg --verify` reports Good signature for all three, fingerprint
  `7F50FDB068975D3AE939DD353A519E42A0332B16`). All six runner nightly
  pointers now target the newest release containing each target's
  build. Watchdog run 51717262512 passed with tracking issue #50
  closed. The `targets` dispatch input remains available for future
  single-target verification (must dispatch on `main` so keyless
  signing identity stays `refs/heads/main`).

## MB-09 — MBufo opt-in runner spike (2026-12-27)

Verified against dardeaw/MBufo pinned commit
`235c2736e5a3eb2a1a9e14245f09733e7db81d3b` (version.txt `1.9.2`, MIT
gufo fork) and `strixd-rocm-nightly-gfx1151` `10.4.0a20261226` on
LXC 156. Full record, security assessment and strixd adapter follow-ups:
`docs/MBUFO_RUNNER.md`.

- **Fork gates:** upstream `release-please.yml` and `devlab-smoke.yml`
  are gated to `gufo-org/gufo` and do not run on the fork; fork
  `mbufo-v*` tags are re-cut (`scripts/mbufo_self_update.sh` uses
  `git fetch --tags --force`). Build only from the pinned exact 40-hex
  commit; `runners/mbufo/build.sh` and the Dockerfile reject
  tags/branches and any other commit, and `build.sh` checks the staged
  `PROVENANCE.md` records the pin. No upstream
  deb/rpm/AppImage/Dockerfile/nfpm (Nix + gufo Toolboxes OCI only).
- **Security blocker:** upstream always mounts `/admin` +
  `/admin/update/apply` self-update and disables web auth by default;
  strixd gateway drops client Authorization.
  `runners/mbufo/patches/disable-admin.patch` adds `MBUFO_DISABLE_ADMIN`;
  with `-DMBUFO_DISABLE_ADMIN=ON` every `/`, `/admin*` route returns
  404 (verified live: 17 routes 404, while `/health` 200, `/ready` 503
  no-model, `/v1/models` 200); `LoadingResponder::serve` is patched to
  return 404 instead of serving admin UI HTML during model loading.
  `verify_admin_disabled.py` (run from the runner root, resolving
  `bin/mbufo` under it) runs in image build, OCI smoke and `--skip-oci`
  smoke; self-update script is removed/not packaged.
- **TheRock 10.4 build flags verified:** HIP compiler
  `/opt/strixd/rocm/current/lib/llvm/bin/clang++` with `PATH` containing
  `/opt/strixd/rocm/current/bin` (hipconfig); pass
  `--rocm-device-lib-path=/opt/strixd/rocm/current/lib/llvm/amdgcn/bitcode`
  via `CMAKE_HIP_FLAGS`; hipCUB/rocPRIM headers live under
  `include/hipccl` (`HIPCUB_INCLUDE_DIR`/`ROCPRIM_INCLUDE_DIR`), rocWMMA
  under `include`; set `CMAKE_INSTALL_PREFIX` at configure time so
  upstream's `mbufo-server` symlink does not land in `/usr/local/bin`.
  GCC 13.3 libstdc++ needs `std::fabs`/`std::rint` instead of
  `std::fabsf`/`std::rintf` in `blocked_kv_codec.hpp`
  (`patches/gcc13-cmath.patch`). Direct build succeeded (346 steps,
  609 MB unstripped binary); version output includes the full pinned
  commit.
- **Packaging verified on LXC 156 (`--skip-oci`, nfpm 2.49.2):**
  `.deb` 184 MiB / `.rpm` 187 MiB; depends/requires
  `strixd-rocm-nightly-gfx1151` plus per-packager runtime libraries
  declared by `render_nfpm.py` (deb ICU/curl/ssl/png/jpeg/webp/sndfile/
  libgomp; rpm libicu/libcurl/openssl-libs/libpng/libjpeg-turbo/
  libwebp/libsndfile/libgomp); installs `bin/mbufo`,
  `bin/mbufo-server -> mbufo`, `share/licenses/mbufo/`
  (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`, `PROVENANCE.md`,
  `third-party/`) and `share/mbufo/model_mapping.json`; no self-update
  script. Debian 1.9.2 install -> 1.9.3 update -> purge verified; RPM
  1.9.2 -> 1.9.3 update -> purge verified in a synthetic `rpm --root`
  (Debian host).
- **Not verified / follow-ups:** OCI Dockerfile not built (no
  docker/podman in LXC 156); NPU not packaged (FastFlow SDK
  `libhrx.so.0` + external `.xclbin` kernels absent from repo);
  benchmark not run (only GGUF is the live 95B NemoChonk already loaded
  in libosmos; other models are safetensors not loaded by MBufo GGUF
  encoders). `runners.json`/onboarding/nightly matrix registration is
  intentionally deferred until strixd adds `Engine::Mbufo` (closed enum)
  and `--served-model-name`/readiness/flags adapter; do not adopt
  `--multi-model` as default; `NpuDeviceLock` is per-process only so
  strixd must own cross-process NPU exclusivity.

## Packaging remediation 2026-12-28 — gufo bundled runtime libs (issue #242)

- **Root cause:** the native `.deb`/`.rpm` declared only
  `libgomp1`/`libgomp` and `ffmpeg`, while the Ubuntu 24.04-built
  `gufo` binary `NEEDED` `libicuuc.so.74`, `libicui18n.so.74`,
  `libwebp.so.7` and `libopus.so.0` (plus their closure, e.g.
  `libicudata.so.74`, `libsharpyuv.so.0`). On Ubuntu 26.04 (ICU 78)
  the installed runner failed at load time with exit 127.
- **Fix:** `runners/gufo/runtime_libs.py bundle` (run in Dockerfile
  final stage) copies the non-system, non-ROCm/XRT `ldd` closure of
  `bin/gufo`, `lib/gufo/*.so` and the XRT libs into
  `/opt/strixd/runners/gufo/lib/runtime`. The package ships that
  private directory, `/etc/ld.so.conf.d/strixd-runner-gufo.conf` and a
  postinstall `ldconfig`; it keeps the declared `libgomp1`/`libgomp`
  and `ffmpeg` runtime deps and does not pin a versioned ICU package
  (unavailable across Ubuntu 24.04/26.04). `build.sh --skip-oci`
  validates the supplied tree with `runtime_libs.py check` and fails
  closed on unbundled/private-path dependencies; the OCI staging copies
  `/opt/strixd/runners/gufo/lib/runtime/` as well as `bin/` and
  `lib/gufo/`.
- **Verified locally (2026-12-28):** packaged a supplied tree from the
  host-installed `gufo 0.45.0` plus Ubuntu 24.04 ICU 74/webp/opus
  libraries with nfpm 2.49.2 (`.deb` 240 MB, `.rpm` 242 MB); extracted
  in a clean `ubuntu:26.04` container with the ROCm base bind-mounted,
  postinstall `ldconfig` made `ldd /opt/strixd/runners/gufo/bin/gufo`
  resolve `libicuuc.so.74`, `libicui18n.so.74`, `libopus.so.0` and
  `libwebp.so.7` from `/opt/strixd/runners/gufo/lib/runtime/` and
  `gufo --version` exited 0. Full OCI build (XRT + gufo compile) was
  not run locally.

## Packaging remediation 2026-12-28 — gufo native XRT/xdna payload (issue #243)

- **Root cause:** the Dockerfile stage 1 built the pinned XRT +
  amdxdna plugin into `/opt/xilinx/xrt` and copied it only into the
  OCI image; `nfpm.yaml` packaged only `bin/` and `lib/gufo/`, so the
  installed NPU module `libgufo_npu_xrt.so` could not resolve
  `libxrt_coreutil.so.2` on native installs and no `ld.so` path existed
  for the plugin.
- **Fix:** `build.sh` now copies `/opt/xilinx/xrt/` out of the OCI
  image into the staged tree (`xrt/`), validates
  `libxrt_coreutil.so.2` and `libxrt_driver_xdna.so.2` (including the
  `--skip-oci` supplied-tree path and both `rocm-gfx1151` and
  `rocm-gfx1151-npu` configurations, failing closed on a missing
  payload), and the renderer maps `./build/gufo/xrt/` to
  `/opt/xilinx/xrt`. The package ships that prefix, ships
  `/etc/ld.so.conf.d/strixd-runner-gufo.conf` listing both
  `/opt/strixd/runners/gufo/lib/runtime` and `/opt/xilinx/xrt/lib`,
  and runs `ldconfig` in its postinstall script. The OCI smoke check
  also asserts the bundled runtime directory is non-empty.
- **Verified locally (2026-12-28):** rendered `.deb`/`.rpm` contain
  `/opt/xilinx/xrt/lib/{libxrt_coreutil.so.2,libxrt_driver_xdna.so.2}`,
  the ld.so conf and postinstall; clean `ubuntu:26.04` install with the
  ROCm base mounted resolved `libxrt_coreutil.so.2` from
  `/opt/xilinx/xrt/lib/` for `libgufo_npu_xrt.so` (host-built stub XRT
  libs) and `gufo --version` exited 0. Real XRT/amdxdna hardware NPU
  compute was not run; full OCI build was not run locally.

## Packaging remediation 2026-12-28 — project-maya maya.sh launcher + server tree (issue #235)

- **Root cause:** strixd's `project-maya` adapter execs `maya.sh`
  (`crates/strixd-runtime/src/adapters.rs`), but the Runner packaged
  only the compiled engines `maya`, `maya-ds4`, `maya-mm3` — no
  `maya.sh` and none of the Python server tree (`maya.py`, `setup.py`,
  `serve/`, `tools/`). Upstream `maya.sh` also creates its private
  `.venv` inside its own directory, which fails under a read-only
  `/opt` DynamicUser service.
- **Fix:** `runners/project-maya/maya.sh` is an adapted launcher (based
  on upstream `maya.sh` at pinned `mw00/project-maya@51748ca0ee99`):
  it resolves `../lib/project-maya`, requires Python >= 3.10, runs the
  shipped `maya.py` directly with system `python3` (exports `MAYA_SH=1`
  so maya.py does not re-exec maya.sh, `PYTHONDONTWRITEBYTECODE=1` so
  nothing writes `.pyc` under `/opt`, and provides a writable `HOME`
  fallback when the service's HOME is missing/unwritable). The
  Dockerfile installs the launcher at
  `/opt/strixd/runners/project-maya/bin/maya.sh`, ships the upstream
  Python tree (`maya.py`, `setup.py`, `VERSION`, `serve/`, `tools/`,
  `data/`, `third_party/`, MIT `LICENSE`) under
  `/opt/strixd/runners/project-maya/lib/project-maya/`, creates
  `build/` and `build-hip/` engine symlinks to `bin/{maya,maya-ds4,
  maya-mm3}` so upstream `maya.py` resolves its installed engines, and
  installs `python3-jinja2` (the server imports jinja2 at startup; the
  rest of the server is stdlib plus lazy optional vision modules).
  `nfpm.yaml` packages both `bin/` and `lib/project-maya/` and the
  renderer declares `python3` + `python3-jinja2` deps for deb and rpm
  (`python3-venv` is not needed). `build.sh --skip-oci` takes a tree
  root (`bin/` + `lib/project-maya/`), validates the launcher/tree
  files and runs `maya.sh --help` while asserting no `.venv` is
  created in the staged bin dir.
- **Verified locally (2026-12-28):** extracted the upstream pinned
  tree to a read-only bind mount with only `python3` + `python3-jinja2`
  installed in clean `ubuntu:24.04`; `bin/maya.sh --help` exited 0 and
  `import serve.server` succeeded with no `.venv` created. Packaged a
  real upstream tree + stub binaries with nfpm 2.49.2: `.deb`/`.rpm`
  contain `/opt/strixd/runners/project-maya/bin/maya.sh` (0755),
  `lib/project-maya/{maya.py,setup.py,VERSION,serve/,tools/,...}`, and
  deb/rpm dependencies `python3`, `python3-jinja2`; `build.sh
  --skip-oci` fails closed when the supplied tree lacks the launcher
  tree. Full OCI build/compile and a live model launch were not run
  locally. No strixd adapter change is required: native/container
  launches keep resolving `maya.sh` from the runner bin dir/PATH.


## #244 (2026-12-28) — verified promotion trust boundary (signed gate reports + direct-edit refusal)

- **Gate report authenticity:** `scripts/validate-gate-report.py`
  now refuses unsigned reports. It resolves `--bundle` (or
  `GATE_REPORT_BUNDLE`, default `<report>.bundle`), requires the
  bundle file inside the allowed roots, and runs argv-only
  `cosign verify-blob --bundle <bundle> --certificate-identity-regexp
  '^https://github[.]com/Heretek-AI/strixd-runners/[.]github/workflows/verified-gate[.]yml@refs/heads/main$'
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
  <report>` before parsing content fields. `--verify-key` /
  `GATE_REPORT_VERIFY_KEY` is an explicit local/offline seam (used by
  tests with local cosign keys; the promotion workflow never passes
  it), and `COSIGN_BIN` injects a fake/real cosign for tests. Missing
  bundle, missing cosign, wrong identity, and failed signature all
  exit 1. Freshness/evidence checks (`outcome`, correctness, digest,
  lane/device, workload, evaluated_at) remain unchanged after
  signature verification.
- **Trusted hardware gate workflow:** new
  `.github/workflows/verified-gate.yml` (workflow_dispatch on main
  only, `runs-on: [self-hosted, stx-halo, rocm, gfx1151]`, job
  permissions `contents: read` + `id-token: write`) runs
  `scripts/run-verified-gate.py`. That script requires `/dev/kfd` +
  a KFD topology node with nonzero `gfx_target_version`, derives the
  device (`110501` -> `gfx1151`), restricts `--api` to loopback
  (no credential leakage off-host), runs a real chat completion +
  correctness probe against the requested route, and emits a
  canonical `strixd.verified-gate.v1` document bound to the current
  nightly `version`/`url`/`sha256`. The workflow signs the report
  keyless (pinned `verified-gate.yml@refs/heads/main` identity,
  self-verified with `cosign verify-blob`) and uploads artifact
  `verified-gate-<runner_id>` containing exactly
  `gate-report.json` + `gate-report.json.bundle`.
- **Promotion workflow hardened:** `promote-verified.yml` no longer
  accepts `gate_report_url` and never curls evidence. Inputs are
  `runner_id` + numeric `gate_run_id`; it queries the workflow run
  via `gh api repos/<repo>/actions/runs/<id>`, requires `path ==
  .github/workflows/verified-gate.yml`, `event == workflow_dispatch`,
  `head_branch == main`, `status == completed`, `conclusion ==
  success`, and matching repository; downloads only artifact
  `verified-gate-<runner_id>` via `gh run download`; rejects extra
  files/symlinks; installs pinned cosign 3.1.7 before validation;
  passes `--report`/`--bundle` to the validator; updates
  `nightly -> verified`; signs `runners.json` with the promote
  identity; lands via App token. Job `GITHUB_TOKEN` is read-only
  (`actions: read`, `contents: read`, `id-token: write`) — registry
  writes use the scoped GitHub App token.
- **Direct verified edits refused:** new stdlib helper
  `scripts/verified_provenance.py` is imported by both
  `check-publication-gate.py` and `check-runners-consistency.py`.
  When any target has non-null `channels.verified`, the manifest path
  must have a sibling `<manifest>.bundle` regular file (no symlink)
  inside the check root and `cosign verify-blob` must verify it
  against the pinned catalog identity allowlist
  (`nightly-build|promote-verified @ refs/heads/main`) + GitHub
  Actions issuer. Missing/invalid bundle or missing cosign fails
  closed; tests can inject `COSIGN_BIN` or
  `STRIXD_CATALOG_VERIFY_KEY` (local key only). `ci.yml` installs
  cosign before the consistency/publication gates. The scratch-copy
  probe (`update-runners-json.py --channel verified` then gates)
  now fails publication gate (missing/invalid signed bundle) and
  consistency (verified provenance/path refusal), while a genuinely
  signed catalog passes.
- **Tests:** `test_validate_gate_report.py` adds unsigned-bundle,
  failed-signature, missing-cosign, pinned-identity argv, real
  local-key sign/verify/tamper; `test_check_publication_gate.py` and
  `test_check_runners_consistency.py` add direct-verified
  missing-bundle/invalid-signature/valid-signed + local-key
  roundtrip; `test_run_verified_gate.py` exercises the gate script
  against a loopback HTTP stub + fake KFD sysfs (pass, HTTP fail,
  missing hardware, device mismatch, non-loopback SSRF refusal,
  token confinement); `test_gate_promotion_wiring.py` pins workflow
  wiring/permissions/identity/CI ordering. All 8 `verified` channels
  remain `null` (no live hardware gate dispatch was fabricated;
  fail-closed until a real signed `verified-gate.yml` run).
- **#278 behavioral test coverage:**
  - N6: `test_install_script.py` now runs `scripts/install.sh` with
    stubbed PATH (`id`, `uname`, `curl`, `gpg`, `install`, `apt-get`,
    `strixd`) and temp fake `/etc/os-release` via
    `STRIXD_OS_RELEASE_FILE` test seam; wrong gpg fingerprint must
    fail before keyring/apt mutation (mutant `true || die` exits 0
    -> test fails), expected fingerprint completes end-to-end.
  - N7: `test_update_runners_json.py` injects `sitecustomize.py`
    failures into `os.replace` and `os.fsync` via `PYTHONPATH`; both
    must exit nonzero, preserve the original `runners.json` byte
    exactly, and leave no `.runners-json.*` temp leftovers (mutant
    `path.write_text` succeeds/rewrites -> tests fail).
  - N8: new `tests/test_resolve_rocm_nightly.py` runs the resolver
    with stubbed `curl` serving a fixture index with old/new
    matching tarballs, `-tests-` and wrong-arch decoys; asserts
    newest version/filename/url/mtime selected, and missing
    `const files`, empty list, tests-only, and curl failure all fail
    closed (mutant `candidates[0]` selects oldest -> test fails).
    Mutation proofs recorded in the P2 remediation report.

## Packaging remediation 2026-12-28 — llama-cpp prebuilt archives (issue #245)

- **Root cause:** `runners/llama-cpp/{Dockerfile,build.sh,nfpm.yaml}` was
  1,118 lines of bespoke source build (106+994+18), cloned llama.cpp,
  ran a ~65 min HIP compile for `rocm-gfx1151` (and a Vulkan source
  compile) against the shared ROCm base, and carried resolver/commit/
  renderer orchestration. Upstream `lemonade-sdk/llamacpp-rocm` now
  publishes MIT-licensed hardware-qualified gfx1151 archives with a
  bundled ROCm runtime and pinned qualification metadata.
- **Pinned upstream evidence (GitHub API/files verified 2026-12-28):**
  - `lemonade-sdk/llamacpp-rocm` release **`b1420`**
    (`2026-12-27T14:44:07Z`, main `24834bb28d43da9f2803a1c8e1aa5e1a77157675`,
    license **MIT**, `LICENSE` `Copyright (c) 2025 llamacpp-rocm`):
    `llama-b1420-ubuntu-rocm-gfx1151-x64.zip` is 742,880,671 bytes with
    `checksums.txt` SHA-256
    `c1bc3f1b37c4c4e012f48d9137014f409ce63d1c8eb32eebe3cf27fcc7ed6f20`
    and qualification JSON SHA-256
    `a6eb5e7c2ee8bb4c895a2f0ac264d362fdf7de4c14294fb82dca29c74b1c264e`.
    The downloaded archive matched `checksums.txt` and GitHub's API
    digest `2e51994e69139411fa1eb9c2c807018eaf1af25f015d120832f1a1775d92e4fd`.
    Zip listing: 419 entries = 412 files + 7 directories, flat at root
    (`LICENSE`, `llama-server`, `llama-cli`, helper binaries, `.so`
    libs, `rocblas/`, `hipblaslt/`, `.kpack/`); exact file list+sizes
    matched the qualification `bundle.manifest` (2,717,911,894 bytes
    unpacked, 2.6 GiB on disk). Qualification reports overall `pass`,
    `qualified`/`published` true, hardware validation on `gfx1151`,
    llama.cpp commit `3c13a6e30951f860e91391cc898ed1407daa3c73` (build
    13731), ROCm `10.4.0a20261227`, and Tier 0/Tier 1 17/17 checks
    passing (T0.1 contents, T0.4 self-contained no external ROCm libs,
    T0.7 flag surface, T0.10 archive integrity, T1.6 archive ROCm load,
    T1.7 gfx1151 detected). Extracted `llama-server --version`:
    `version: 1.2.0-dev (build 13731, commit 3c13a6e30)`; `ldd` closure
    resolved all non-base libraries from the archive directory.
  - `ggml-org/llama.cpp` release **`b13731`** (`2026-12-27T12:22:19Z`,
    MIT) publishes `llama-b13731-bin-ubuntu-vulkan-x64.tar.gz`
    (29,531,576 bytes, GitHub release asset digest
    `f0ee3292df6e2fcdf71dafc6469f0f7173689f60d0ded1b3454a0a70fa1510dd`),
    same llama.cpp build/commit (13731 / `3c13a6e30`). Listing: 63
    entries with topdir `llama-b13731/` (62 extracted files+symlinks);
    it links base-OS `libgomp`, OpenSSL, zlib, zstd and `libvulkan.so.1`.
    Keeping this prebuilt Vulkan archive removes the last source compile
    while preserving the existing `llama-cpp-vulkan` runner entry and
    signed `runners.json` (no manifest/bundle rewrite needed).
- **Fix:** `runners/llama-cpp/release.json` pins both releases, checksum
  and qualification digests, expected archive sizes/format/layout and
  required paths/executables. `fetch_release.py` downloads over HTTPS
  only (`--proto '=https' --proto-redir '=https'`), verifies pinned
  checksums/qualification (ROCm) and archive SHA-256/size, rejects
  missing/mismatched metadata, unsafe member names, symlinks outside the
  archive, special files, qualification-manifest mismatches, missing
  required files and non-executable binaries, extracts atomically
  (zip flat / tar strip topdir), and checks the final tree. `Dockerfile`
  is now 63 lines on `ubuntu:24.04` (no ROCm base layer, no compile)
  and runs `fetch_release.py`, ELF/ldd/`--version` smoke, and attribution
  checks; build context is the repo root so `THIRD_PARTY_NOTICES.md` and
  `licenses/` are copied into the image. `build.sh` is 294 lines (down
  from 994) and keeps the OCI/`--skip-oci`/`--bin-dir` flow, `push_image`
  retries, version sanitization and `/opt/strixd/runners/llama-cpp/bin`
  layout; `render_nfpm.py` (115 lines) replaces the ~370-line embedded
  renderer. `--configuration` accepts `rocm-gfx1151`/`vulkan` and
  rejects unknown/`rocm-gfx1150`. New build code totals 1,453 lines at
  the CI follow-up (verifier/renderer/smoke helpers expanded for path
  containment, mode validation and complexity); the old 1,118-line
  source-build scripts are gone.
- **Bundled ROCm tradeoff / package truth:** gfx1151 packages are
  self-contained because the archive bundles ROCm (no
  `strixd-rocm-nightly-gfx1151` dependency and no ROCm base image layer,
  saving the duplicate ~12.5 GB base install). Measured with nfpm 2.49.2
  (zstd) on the real extracted archive: `.deb` 603 MB / `.rpm` 637 MB
  (each well under the 2 GiB release-asset cap; installed 2.6 GiB),
  dependencies `libc6, libgcc-s1, libstdc++6` (deb) /
  `glibc, libgcc, libstdc++` (rpm). Vulkan package: `.deb` 23 MB /
  `.rpm` 25 MB, deps `libc6, libgcc-s1, libstdc++6, libgomp1,
  libssl3t64 | libssl3, zlib1g, libzstd1, libvulkan1` (deb) /
  `glibc, libgcc, libstdc++, libgomp, openssl-libs, zlib, libzstd,
  vulkan-loader` (rpm); symlink chain preserved in the package.
  Provenance/license copies: root `THIRD_PARTY_NOTICES.md`,
  `licenses/llama.cpp-MIT.txt`,
  `licenses/llamacpp-rocm-MIT.txt`, and
  `runners/llama-cpp/PROVENANCE.md` (staged under
  `/opt/strixd/runners/llama-cpp/share/licenses/llama-cpp/`; archive
  `LICENSE` also lands in `bin/`). No self-update surface is shipped.
- **Workflow coupling:** `.github/workflows/nightly-build.yml` skips
  the ROCm nightly base-tag wait and strips `--rocm-version`/
  `--upstream-ref` for `llama-cpp` (the pinned archive owns both; other
  engines unchanged). The `changes` job derives llama-cpp matrix
  `upstream_tag`/`upstream_sha` from `runners/llama-cpp/release.json`
  and normal runs only include a llama-cpp target when its pinned tag
  differs from the current nightly registry version (force_all/targets
  still overrides); `publish` `collect` reads the pinned tag again for
  llama-cpp ids so `runners.json` records `b1420`/`b13731` instead of a
  live upstream tag. `scripts/stage-release-assets.sh` comment updated
  from the historical ~2.2 GiB llama-cpp pair to the 2 GiB rule.
- **Verified locally (2026-12-28):**
  - `fetch_release.py` ran against the real downloaded b1420 archive +
    checksums + qualification (fake-curl fixture serving real files)
    and against the real b13731 Vulkan tar.gz: verified checksums,
    qualification, archive SHA-256/size; extracted 412 files (7 dirs)
    and 62 files+symlinks; `llama-server --version`/`ldd` clean.
  - Real nfpm 2.49.2 packaging through `build.sh --skip-oci` for both
    configurations produced packages with the metadata/deps/contents
    above (`dpkg-deb -I/-c`, `rpm -qpR/-qlp` inspected).
  - Full local OCI builds succeeded for both configurations (Docker
    29.10.2, `ubuntu:24.04` base): the Dockerfile fetched/verified the
    pinned archives inside the image, `smoke.sh` ran as the non-root
    `strixd` user (ELF + ldd + `llama-server`/`llama-cli --version` +
    attribution checks), `bin/` and `share/` were copied out, and nfpm
    produced the `.deb`/`.rpm` above. The first image smoke caught a real
    non-root packaging defect (fetch staging dir was `mkdtemp` 0700 and
    replaced the output dir); fixed by copying the executable helper's
    mode onto the staging dir before the atomic rename and covered by a
    mode assertion in the tests.
  - New `tests/test_llama_cpp_runner.py` (28 cases): pinned metadata,
    provenance/license files, removal of source-build tokens, workflow
    decoupling, CLI configuration/flag rejection, fake-curl good/bad
    SHA, missing assets, tampered checksums/qualification, manifest
    mismatch, unsafe zip/tar members, unsafe archive permissions,
    non-executable binary, symlink chain extraction, release/out/build
    path containment and symlink rejection, `--check-tree`, nfpm render
    deps for both configs, fake-nfpm packaging + attribution staging and
    missing-library rejection.
  - CI follow-up hardening (2026-12-28): validated archive member modes
    fail closed and are applied from archive metadata (no literal chmod
    masks); all CLI paths resolve under explicit trusted roots with
    absolute/no-dot/no-symlink checks and containment before open/replace;
    zip/tar writes and symlink creation assert constrained targets;
    qualification/checksum readers use O_NOFOLLOW regular-file helpers;
    `_download` no longer exposes command/output/filesystem oracle detail;
    shell tests use `[[ ... ]]`; Sonar complexity findings split into small
    helpers, regex uses `\d`/` {2}`, redundant exception subclass removed,
    and the Dockerfile ldd line is wrapped.
  - Not run locally: hardware GPU inference with a model (the archive's
    own qualification ran it on Strix Halo); a live GitHub nightly
    dispatch / GHCR push. No self-update surface is present in the
    archives or packages.
