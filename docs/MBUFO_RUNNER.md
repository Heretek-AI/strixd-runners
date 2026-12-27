# MBufo Runner Evaluation, Security Gate and Packaging Scaffold

Status: **opt-in runner scaffold only (2026-12-27).** MBufo is not yet
registered in `runners.json` or `scripts/onboarding-runners.json`, and
is not built by the nightly matrix. Registration is gated on the strixd
`Engine::Mbufo` adapter (the core `Engine` enum is closed; publishing
`engine: "mbufo"` before core support would fail `RunnerManifest`
deserialization) and on a measured advantage over the existing
`gufo`/`libosmos` runners. Do not replace `gufo` with this fork.

## Provenance and license gate

- **Upstream:** MBufo (`dardeaw/MBufo`), an MIT-licensed fork of gufo
  (`gufo-org/gufo`). `README.md` records the gufo lineage; `LICENSE` is
  MIT ("Copyright (c) 2026 gufo contributors"); `NOTICE` still carries
  the Gufo/third-party attribution.
- **Pinned commit:** `235c2736e5a3eb2a1a9e14245f09733e7db81d3b`
  (`version.txt`: `1.9.2`). `runners/mbufo/build.sh` and the Dockerfile
  enforce this exact 40-hex commit and reject branch/tag refs and any
  other commit; moving the pin requires updating `PROVENANCE.md`,
  the Dockerfile, `build.sh` and the tests together. `build.sh` also
  checks the staged `PROVENANCE.md` records the pin. MBufo's fork
  self-update script re-cuts `mbufo-v*` tags with
  `git fetch --tags --force`, so fork tags are mutable. Fork
  `release-please.yml` and `devlab-smoke.yml` are gated to
  `github.repository == 'gufo-org/gufo'` and do not run on the fork;
  fork release CI cannot be treated as a provenance or quality gate.
- **Attribution carried into the package:** upstream `LICENSE`, `NOTICE`,
  `THIRD_PARTY_NOTICES.md`, `licenses/` (installed as `third-party/`)
  and `src/models/deepseek_v4_flash/LICENSE.ds4` are installed intact
  under `/opt/strixd/runners/mbufo/share/licenses/mbufo/`, alongside
  `runners/mbufo/PROVENANCE.md` (packaged as `PROVENANCE.md`). The package
  metadata/license is MIT.
- **Restore/adapt gate if adding an upstream tarball build:** upstream
  has no `.deb`/`.rpm`/AppImage and no Dockerfile/nfpm; its official
  artifacts are Nix builds and gufo Toolboxes OCI images. If strixd
  later wants to consume an upstream release artifact instead of
  building from the pinned commit, MBufo's fork release automation and
  Strix Halo functional CI must first be restored/adapted (and the tag
  mutability/self-update behavior eliminated); until then only the
  pinned source build with strixd-owned security/smoke checks is
  acceptable.
- **No weights and no GPL FFmpeg:** model weights are not included or
  downloaded; FFmpeg is not installed in the runner image (media paths
  that shell out to `ffmpeg`/`ffprobe` are out of initial scope, and
  upstream's Nix build enables GPL components).

## Security blocker (must-fix before exposure)

Upstream MBufo always mounts its admin surface on the same serving port
as inference:

- `src/cli/serve/http_server.cpp:2741-2766` dispatches `/admin/npu/status`,
  `/admin`, `/admin/*`, and `GET /` to `ModelAdminService`; web auth is
  off by default (`ServerConfig::web_auth_enabled{false}` in
  `src/cli/serve/admin_ops.hpp`).
- `POST /admin/update/apply` (`model_admin_api.cpp:683-684`) calls
  `HandleUpdateApply` (`admin_ops.cpp:2836`), which launches
  `/bin/bash scripts/mbufo_self_update.sh` (git fetch/force, rebuild,
  binary swap, server restart). `/admin/download`, `/admin/load`,
  `/admin/settings`, `/admin/server/restart`, `/admin/mcp/*` are also
  reachable when web auth is disabled.
- strixd's gateway forwards the request body to upstream engines but
  never forwards client `Authorization` toward upstream
  (`strixd-gateway`); passing `--api-key` to MBufo behind the gateway
  would make every gateway request 401, while omitting it leaves
  `/admin` unauthenticated on loopback. `--api-key` also gates every
  route in MBufo, including health probes.

**Fix in this scaffold (fail-closed):**

1. `runners/mbufo/patches/disable-admin.patch` adds a
   `MBUFO_DISABLE_ADMIN` CMake option and wraps admin/UI dispatch in
   `HttpServer::handle_request` and the loading-time admin UI in
   `LoadingResponder::serve`: under `-DMBUFO_DISABLE_ADMIN=ON`, after
   CLI API-key authorization, GET/HEAD/POST requests to `/`, `/admin`,
   or `/admin/*` (including `/admin/update/apply`, `/admin/download`,
   `/admin/npu/status`) return HTTP 404
   `{"error":{"code":"not_found",...}}` before admin dispatch.
   `LoadingResponder` likewise returns 404 instead of the admin UI HTML
   while a model is loading. Inference routes, `/health`, `/ready`,
   `/v1/models` and `/v1/*` remain unaffected.
2. The Dockerfile applies the patch with `git apply --check` first
   (build fails closed if the patch does not apply), builds with
   `-DMBUFO_DISABLE_ADMIN=ON`, and removes
   `scripts/mbufo_self_update.sh` from the source tree. The final image
   and package contain no self-update script (`build.sh` also rejects a
   staged tree containing `mbufo_self_update.sh`).
3. `runners/mbufo/verify_admin_disabled.py` is run from the runner root
   (containing `bin/mbufo`) at image build time, in the OCI smoke step,
   and by `build.sh --skip-oci`. It resolves `bin/mbufo` under the
   current runner root, starts it on an ephemeral `127.0.0.1` port with
   no model/config (the CLI has only `--startup-timeout`, no host or
   binary path arguments), and asserts 17 routes (`/`, `/admin`,
   `/admin/update/apply` etc.) return HTTP 404 while `/health`,
   `/v1/models` and `/ready` remain healthy. `tests/test_mbufo_runner.py`
   also verifies the checker rejects missing/escaping binaries and fails
   if any admin route returns a non-404 status.

**Residual / adapter requirements (strixd side):** the gateway still
does not inject upstream auth, so the MBufo adapter must keep the
runner on loopback, never pass `--api-key` unless upstream-auth support
is added, never pass `--config`, and scrub `MBUFO_CONFIG_FILE`,
`MBUFO_HOST`, `MBUFO_PORT`, `HOST` and `PORT` from the launch
environment (the config file can override port/startup models). strixd
owns signed runner updates; no self-update route is exposed.

## Runner packaging scaffold

Files (`runners/mbufo/`):

- `Dockerfile` — layers on the `strixd-rocm-nightly-gfx1151` base image,
  fetches the pinned commit, applies `patches/disable-admin.patch` and
  `patches/gcc13-cmath.patch`, builds upstream's `release`-equivalent
  HIP configuration (`RelWithDebInfo`, `ENGINE_ENABLE_HIP=ON`,
  `CMAKE_HIP_ARCHITECTURES=gfx1151`, `GPU_TARGETS=gfx1151`), installs to
  `/opt/strixd/runners/mbufo`, verifies ELF/ldd/`--help`/`--version`
  (must report the pinned commit), license files and the admin-disabled
  check, creates the non-root `strixd` user, and removes the source
  tree/patches.
- `nfpm.yaml` + `render_nfpm.py` + `build.sh` — builds `.deb`/`.rpm`
  (`strixd-runner-mbufo`, installed under `/opt/strixd/runners/mbufo/`)
  depending on `strixd-rocm-nightly-gfx1151` (pinned `deb: (>= v)` /
  `rpm: >= v` when a ROCm version is resolved), enforces the 2 GiB
  release-asset cap, and supports `--skip-oci --bin-dir` for local
  packaging/tests. `build.sh` keeps the repository's bounded-retry
  `push_image` helper; it does not use the GitHub API because it only
  accepts an explicit 40-hex commit/pin (no tag resolution).
- `PROVENANCE.md`, `patches/disable-admin.patch`,
  `patches/gcc13-cmath.patch`, `verify_admin_disabled.py`.

The GPU runner is intentionally **GPU-only**. The NPU `linux-npu`
preset needs `FASTFLOW_SDK_DIR`: FastFlow SDK headers plus
`libhrx.so.0` and external `.xclbin` kernel assets
(`MBUFO_NPU_KERNELS_DIR` / default external path) which are **not in the
MBufo repository**; FastFlow SDK redistribution and `.xclbin` packaging
are unresolved. Do not add `MBUFO_ENABLE_NPU=ON` or an NPU runner entry
until those assets and an accel-support floor are available.

### TheRock ROCm 10.4 compatibility notes (verified in spike)

The `strixd-rocm-nightly-gfx1151` 10.4.0a tarball layout differs from
upstream's ROCm 7.2.3 instructions; the Dockerfile passes these
verified flags:

- `CMAKE_HIP_COMPILER=/opt/strixd/rocm/current/lib/llvm/bin/clang++`
  and `PATH` including `/opt/strixd/rocm/current/bin` so CMake's HIP
  probe finds `hipconfig`.
- `CMAKE_HIP_FLAGS=--rocm-device-lib-path=/opt/strixd/rocm/current/lib/llvm/amdgcn/bitcode`
  (without it the HIP compiler test fails: `cannot find ROCm device
  library`).
- `HIPCUB_INCLUDE_DIR` and `ROCPRIM_INCLUDE_DIR` =
  `/opt/strixd/rocm/current/include/hipccl` (the tarball ships hipCUB
  and rocPRIM under `include/hipccl/`), and `ROCWMMA_INCLUDE_DIR` =
  `/opt/strixd/rocm/current/include`.
- `-DCMAKE_INSTALL_PREFIX=/opt/strixd/runners/mbufo` at configure time:
  upstream's `install(CODE ...)` creates the `mbufo-server` symlink using
  the configure-time prefix; with only `cmake --install --prefix` it
  creates `/usr/local/bin/mbufo-server` instead.
- Build dependencies found by CMake: ICU, Threads, libcurl, PNG, JPEG,
  pkg-config `libwebp`, OpenSSL Crypto, pkg-config `sndfile`, OpenMP;
  the runtime `ldd` also needs those system libraries. The OCI image
  installs them, and `render_nfpm.py` emits per-packager `overrides`
  dependencies alongside the ROCm base: deb `libicu74 | libicu76`,
  `libcurl4t64 | libcurl4`, `libssl3t64 | libssl3`,
  `libpng16-16t64 | libpng16-16`, `libjpeg-turbo8 | libjpeg8`,
  `libwebp7`, `libsndfile1`, `libgomp1`; rpm `libicu`, `libcurl`,
  `openssl-libs`, `libpng`, `libjpeg-turbo`, `libwebp`, `libsndfile`,
  `libgomp`. The binary's `libjpeg.so.8` ABI matches Ubuntu 24.04
  `libjpeg-turbo8`; verify the Debian runtime ABI before registry
  promotion.

## LXC 156 build / security / packaging spike (2026-12-27)

Environment: LXC 156 Ubuntu 24.04.5, 16 vCPU, 96 GiB RAM, 132 GiB free
root disk; `strixd-rocm-nightly-gfx1151` `10.4.0a20261226`
(`hipcc` HIP `7.19.26514-0000000`, amdclang `24.0.0git`); GCC 13.3.0,
CMake 3.28.3, Ninja 1.11.1. No docker/podman in LXC 156, so the OCI
Dockerfile was not smoke-built here; the direct host-ROCm build, package
build and install tests were run. `nfpm` 2.49.2 was downloaded with the
pinned SHA-256 from the nightly workflow.

1. **Bounded direct build:** copied the pinned MBufo source into
   `/opt/strixd-dev/spike-mbufo`, applied both patches, configured with
   the flags above (`MBUFO_DISABLE_ADMIN=ON`,
   `MBUFO_REVISION=235c2736...`), and ran
   `cmake --build build --target mbufo -j 16`.
   - First attempt failed in 35.8 s on GCC 13 libstdc++:
     `blocked_kv_codec.hpp:180:26: error: 'fabsf' is not a member of
     'std'` (and `std::rintf` uses). Added `patches/gcc13-cmath.patch`
     (`std::fabs`/`std::rint` standard overloads).
   - Successful build: exit 0, linked `mbufo` (346 Ninja steps); binary
     609,323,920 bytes (unstripped RelWithDebInfo).
   - `mbufo --version`: `mbufo version 1.9.2 (235c2736e5a3eb2a1a9e14245f09733e7db81d3b)`.
   - `ldd` (using `/opt/strixd/rocm/current/lib`): no `not found`
     entries; links ROCm HIP/hipBLAS/rocBLAS/hipBLASLt, ICU, libcurl,
     OpenSSL, PNG/JPEG/WebP, libsndfile, libgomp, libstdc++/glibc.
2. **Patched admin exposure check (live):** started the binary with
   `serve llm --host 127.0.0.1 --port 19555 --sessions 1` (no model).
   - `GET /health` -> 200 `{"status":"ok"}`
   - `GET /ready` -> 503 `not_ready` (no model loaded)
   - `GET /v1/models` -> 200 `{"object":"list","data":[]}`
   - `GET /` -> 404; `GET /admin` -> 404;
     `GET /admin/update/check` -> 404; `GET /admin/npu/status` -> 404;
     `POST /admin/update/apply` -> 404, all
     `{"error":{"message":"admin API is disabled in this build",...,
     "code":"not_found"}}`.
   - `(cd <runner-root> && verify_admin_disabled.py)`:
     `MBufo admin-disabled check OK: 17 admin/UI/self-update routes
     returned 404; inference surface healthy`.
   - Loading-window check with a FIFO-blocked `--model` (before guard:
     `GET /admin` -> 200 with 233,870-byte admin UI HTML; after guard:
     `GET /admin`, `/admin/`, `/admin/ui`, `/admin?x=1` -> 404 while
     other routes return loading 503).
3. **Package build / install / update / purge (GPU-free, `--skip-oci`):**
   staged the installed tree (binary + licenses + `PROVENANCE.md`) and
   ran `./runners/mbufo/build.sh --skip-oci --bin-dir ... --runner-version
   1.9.2 --pin-rocm-version 10.4.0a20261226`.
   - Produced `strixd-runner-mbufo_1.9.2_amd64.deb` (184 MiB) and
     `strixd-runner-mbufo-1.9.2-1.x86_64.rpm` (187 MiB), both below the
     2 GiB cap.
   - Package contents verified: `/opt/strixd/runners/mbufo/bin/mbufo`,
     `bin/mbufo-server -> mbufo`, `share/licenses/mbufo/{LICENSE,NOTICE,
     THIRD_PARTY_NOTICES.md,PROVENANCE.md,third-party/}` and
     `share/mbufo/model_mapping.json`; no `mbufo_self_update.sh` or
     admin script; deb `Depends: strixd-rocm-nightly-gfx1151 (>= 10.4.0a20261226)`
     plus the runtime libraries above; rpm `Requires:
     strixd-rocm-nightly-gfx1151 >= 10.4.0a20261226` plus the runtime
     libraries above.
   - Debian test (LXC 156): `dpkg -i` 1.9.2 -> `dpkg-query` installed;
     `mbufo --version` and `verify_admin_disabled.py` (run from the
     installed runner root) pass on the installed binary; `dpkg -i`
     1.9.3 updates in place; `dpkg --purge`
     removes `strixd-runner-mbufo` and `/opt/strixd/runners/mbufo`.
   - RPM test (synthetic `--root /tmp/rpmroot`, `--nodeps --noscripts`
     because the host is Debian): `rpm -ivh` 1.9.2 -> `-Uvh` 1.9.3 ->
     `-e` purge all succeeded and `/opt/strixd/runners/mbufo` is gone.
4. **Not run / not verified in this spike:**
   - No OCI `docker build` (docker/podman unavailable in LXC 156); the
     Dockerfile is unbuilt here and remains for nightly/CI. The in-image
     smoke and package build use the same checks verified directly.
   - No model-load or side-by-side benchmark: the only GGUF model on
     LXC 156 is `NemoChonk-Nano-95B` split IQ1_M (~31 GB), already
     loaded in the live `libosmos` strixd slot (23 GB RSS + ~14.7 GB
     GTT in use); loading a second 95B copy risked memory/GPU contention
     on the dev host with live services. The other models
     (`embeddinggemma-2`, `qwen3-reranker-0.6b`) are safetensors, which
     MBufo's GGUF encoders do not load. Benchmark and live chat/embedding
     parity remain required before promotion (measure against the
     existing `gufo`/`libosmos` runners on the same model/quant).
   - NPU (`MBUFO_ENABLE_NPU=ON`, FastFlow SDK `libhrx.so.0`, `.xclbin`
     kernels) not built/tested; NPU assets are not in the repository.

## Limit notes / upstream behavior (do not inherit silently)

- **`--multi-model`:** accepted as a compatibility no-op; MBufo's model
  registry and admin loader are always on for `serve llm`. Use one
  MBufo process per strixd slot (slot-per-model); never pass
  `--multi-model`, `--config` or `MBUFO_CONFIG_FILE`, and do not use
  `/admin/load` (disabled in this runner anyway).
- **NPU co-residency and locking:** NPU GGUF is limited to
  embed/rerank architectures (e.g. bge-m3, bge-reranker-v2-m3,
  EmbeddingGemma 2, Qwen3 Embedding/Reranker); NPU cannot be selected
  from the `serve llm` CLI (config/admin only), and VLM/OCR use the
  main process `/v1/vision` path while ASR/TTS/image/video are
  multi-process sidecars on fixed loopback ports. `NpuDeviceLock` is
  **per process only** (`src/core/compute/npu/npu_device.hpp`), so
  MBufo sidecars do not serialize across OS processes; strixd must own
  cross-process NPU exclusivity (#205) and keep NPU to a single
  supervised slot until the sidecar/per-process lock question is
  resolved. Audio/image/video tasks are outside strixd's current
  `RecipeTask` model (#198).
- **NPU playbook docs:** upstream
  `docs/NPU_HETEROGENEOUS_PLAYBOOK.md` and
  `docs/NEW_NPU_ENGINE_GUIDE.md` (Traditional Chinese, includes XDNA2
  work-placement rules, 6-BO limit, accuracy bans, cache hygiene) are
  useful port targets with MIT attribution; translating them into a
  strixd NPU checklist is a follow-up, not copied here.
- **Admin/auth upstream refs:** `http_server.cpp` admin dispatch,
  `admin_ops.cpp` self-update/download handlers, and
  `docs/server/security-and-lifecycle.md` (note upstream docs claim
  `--api-key` covers health, while code exempts health under
  config-based auth — do not copy those docs as truth).

## strixd adapter follow-ups (not implemented in this PR)

The primary deliverable here is the strixd-runners scaffold. The strixd
repo needs a separate PR before `runners.json` registration:

- Add `Engine::Mbufo` (kebab `mbufo`) to the closed core enum and every
  exhaustive match; update `scripts/check-drift.py` `PINNED_ENGINES`
  and generated/mirrored recipe schemas + `strixd-recipes`
  `validate-recipes.py`/schema.
- Add `MbufoAdapter` using `mbufo serve llm` for **all** RecipeTasks
  (llm/embedding/rerank; MBufo has no `serve embedding`/`serve rerank`),
  with `--served-model-name` set from the strixd assignment/route name
  (plumb the assignment name into `LaunchRequest`; raw-body gateway
  requests carry `model=<assignment>` and MBufo 404s unknown model
  ids). Add `--context` only for LLM tasks. Screen managed flags
  (`--model/-m`, `--host/-i`, `--port/-p`, `--context/-c`,
  `--sessions/-j`, `--api-key`, `--config`, `--multi-model`,
  `--kv-quant`, `--speculative`, cache flags) and map per-engine tune
  flags (MBufo uses `--speculative dflash2`/`--kv-quant`, not gufo's
  `--dflash2`; gufo 0.45 rejects `--kv-quant`/`--dflash2`).
- Readiness/model discovery: `/ready` (503 until model ready; note
  loading responder) and `/v1/models` nonempty; use
  `ReadinessProbeKind::ModelsNonEmpty`. Device-loss exit code 75 /
  503 `device_lost` handling and optional `--stall-timeout-ms` are
  strixd-runtime deltas (#205). `supports_native_anthropic` can be
  enabled only after gateway `/v1/messages` + `count_tokens` parity
  tests pass (MBufo implements both natively).
- The runner manifest/onboarding/nightly matrix changes are follow-ups:
  when registering, add `mbufo` engine dispatch in
  `.github/workflows/nightly-build.yml`, ensure change detection for
  `dardeaw/MBufo` compares pinned commit SHA only (never fork tags),
  and gate publication on the adapter tests plus measured comparison vs
  `gufo`/`libosmos`. Do not merge a `runners.json` entry before core
  `Engine::Mbufo` exists.

## Reproduction / verification commands

From a repo checkout with the worktree on branch
`feat/mbufo-mb09-runner-spike`:

```sh
python3 -m pytest tests/test_mbufo_runner.py
python3 -m unittest discover -s tests           # CI form
python3 scripts/check-runners-consistency.py
./runners/mbufo/build.sh --help
# Packaging smoke with a built runner tree:
./runners/mbufo/build.sh --skip-oci --bin-dir <tree-with-bin-and-share> \
  --output-dir dist --runner-version 1.9.2 --pin-rocm-version <rocm-version>
```

MIT attribution: MBufo and its upstream gufo lineage are Copyright (c)
2026 gufo contributors, MIT License; upstream `LICENSE`, `NOTICE`,
`THIRD_PARTY_NOTICES.md` and `licenses/` are preserved in the package.
