# MBufo Runner Provenance and Attribution

This runner packages **MBufo**, an MIT-licensed fork of gufo:

- **Upstream project:** MBufo — <https://github.com/dardeaw/MBufo>
- **Upstream lineage:** fork of gufo — <https://github.com/gufo-org/gufo>
- **Pinned upstream commit:** `235c2736e5a3eb2a1a9e14245f09733e7db81d3b`
  (upstream `version.txt`: `1.9.2`)
- **Upstream license:** MIT — Copyright (c) 2026 gufo contributors
  (`LICENSE`; upstream `NOTICE` still carries the Gufo attribution)

The upstream `LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md`, `licenses/`
directory (installed as `third-party/`) and
`src/models/deepseek_v4_flash/LICENSE.ds4` are preserved verbatim in the
runner package under `/opt/strixd/runners/mbufo/share/licenses/mbufo/`.
This file (`PROVENANCE.md`) records the strixd packaging provenance and
accompanies them; it does not replace or relicense any upstream or
third-party notice.

## Build provenance and patches

The runner is built from the exact commit above (never from a branch or
fork tag). Two reproducible patches are applied during the build:

- `patches/disable-admin.patch` — adds the `MBUFO_DISABLE_ADMIN` CMake
  option and makes `HttpServer::handle_request` return HTTP 404 for `/`,
  `/admin`, `/admin/*` (including `/admin/update/apply`,
  `/admin/update/check`, `/admin/download`, `/admin/load`,
  `/admin/eject`, `/admin/settings`, `/admin/npu/status` and the admin
  auth endpoints), and makes `LoadingResponder::serve` return 404
  instead of the admin UI HTML while a model is loading. The runner
  build passes `-DMBUFO_DISABLE_ADMIN=ON`
  and does not install `scripts/mbufo_self_update.sh`. strixd owns
  signed updates; the unauthenticated admin/self-update surface must
  never be exposed.
- `patches/gcc13-cmath.patch` — uses the standard C++ overloads
  `std::fabs`/`std::rint` in `blocked_kv_codec.hpp`, which build with
  the Ubuntu 24.04 GCC 13 libstdc++ used by the `strixd-rocm-nightly-gfx1151`
  base image (upstream recommends GCC 15.3).

No upstream algorithm, model-kernel behavior or model weight is changed
or added by these patches. The patches are offered under the upstream
MIT license.

## Fork CI/release gate status

At the pinned commit MBufo's `.github/workflows/release-please.yml`
(`if: github.repository == 'gufo-org/gufo'`) and
`.github/workflows/devlab-smoke.yml` (`if: github.repository ==
'gufo-org/gufo' && ...`) are disabled on the fork. There is no upstream
`.deb`/`.rpm`/AppImage artifact, no Dockerfile and no nfpm manifest;
upstream's official path is Nix plus gufo Toolboxes OCI images. Fork
tags can be re-cut (`scripts/mbufo_self_update.sh` fetches with
`--tags --force`), so strixd-runners ignores fork tags and pins the
commit above. If an upstream tarball build is added, the fork release
and live smoke/CI gates must be restored/adapted first; until then the
strixd-owned pinned build plus `verify_admin_disabled.py` and package
smoke checks are the release gate.

## Packaging boundary

- GPU-only `rocm-gfx1151` build (`ENGINE_ENABLE_HIP=ON`,
  `CMAKE_HIP_ARCHITECTURES=gfx1151`). NPU is not packaged: the
  `linux-npu` preset requires the FastFlow SDK (`libhrx.so.0` and
  headers) and external `.xclbin` kernel assets that are not in the
  repository.
- No model weights are included or downloaded.
- FFmpeg is not bundled; media modalities that shell out to
  `ffmpeg`/`ffprobe` are outside the initial text/embedding/rerank
  runner scope (upstream notes warn FFmpeg's Nix build enables GPL
  components).
- Runtime packages: `strixd-rocm-nightly-gfx1151` plus the Ubuntu 24.04
  shared libraries linked by the binary (ICU, libcurl, OpenSSL, libpng,
  libjpeg, libwebp, libsndfile, OpenMP), declared per packager in the
  rendered nfpm config; the OCI image installs them. See
  `docs/MBUFO_RUNNER.md` for the pinned build/spike record.
