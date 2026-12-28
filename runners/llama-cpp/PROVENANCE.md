# llama.cpp Runner Provenance and Attribution

This runner packages prebuilt **llama.cpp** binaries from two MIT-licensed
upstream archives pinned in `runners/llama-cpp/release.json`. No llama.cpp
source code is compiled by this repository. Both archives carry the same
llama.cpp commit `3c13a6e30951f860e91391cc898ed1407daa3c73` (build 13731):

| Configuration | Upstream release | Archive | SHA-256 |
| --- | --- | --- | --- |
| `rocm-gfx1151` | `lemonade-sdk/llamacpp-rocm` `b1420` (`2026-12-27T14:44:07Z`, main `24834bb28d43da9f2803a1c8e1aa5e1a77157675`) | `llama-b1420-ubuntu-rocm-gfx1151-x64.zip` (742,880,671 bytes, flat zip) | `2e51994e69139411fa1eb9c2c807018eaf1af25f015d120832f1a1775d92e4fd` |
| `vulkan` | `ggml-org/llama.cpp` `b13731` (`2026-12-27T12:22:19Z`) | `llama-b13731-bin-ubuntu-vulkan-x64.tar.gz` (29,531,576 bytes, tar.gz, topdir `llama-b13731/`) | `f0ee3292df6e2fcdf71dafc6469f0f7173689f60d0ded1b3454a0a70fa1510dd` |

Repository-level notices are in [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md)
with license texts under `licenses/llama.cpp-MIT.txt` and
`licenses/llamacpp-rocm-MIT.txt` (staged into the runner package under
`/opt/strixd/runners/llama-cpp/share/licenses/llama-cpp/`). The unpacked
archive also carries its own upstream `LICENSE` at
`/opt/strixd/runners/llama-cpp/bin/LICENSE`. This file records the strixd
packaging provenance; it does not replace or relicense any upstream notice.

## Upstream verification (2026-12-27/28)

- `lemonade-sdk/llamacpp-rocm` release `b1420` (published
  `2026-12-27T14:44:07Z`, license **MIT**) publishes
  `llama-b1420-ubuntu-rocm-gfx1151-x64.zip` with
  `checksums.txt` SHA-256 `c1bc3f1b37c4c4e012f48d9137014f409ce63d1c8eb32eebe3cf27fcc7ed6f20`
  and
  `qualification-llama-b1420-ubuntu-rocm-gfx1151-x64.json` SHA-256
  `a6eb5e7c2ee8bb4c895a2f0ac264d362fdf7de4c14294fb82dca29c74b1c264e`.
  The qualification record reports overall `pass`, `qualified: true`,
  `published: true`, hardware validation on `gfx1151`, llama.cpp commit
  `3c13a6e30951f860e91391cc898ed1407daa3c73` (build 13731), ROCm
  `10.4.0a20261227`, 412 files / 2,717,911,894 unpacked bytes, and
  Tier 0/Tier 1 checks (17/17) passing. The archive SHA-256 matches both
  `checksums.txt` and the qualification T0.10 record.
- The archive layout is flat at the extraction root (`LICENSE`,
  `llama-server`, `llama-cli`, helper binaries, shared libraries,
  `rocblas/`, `hipblaslt/`, `.kpack/`) and bundles its own ROCm runtime;
  every non-base-OS library resolves from the archive directory.
  `llama-server --version` reports `version: 1.2.0-dev (build 13731,
  commit 3c13a6e30)`.
- `ggml-org/llama.cpp` release `b13731` publishes
  `llama-b13731-bin-ubuntu-vulkan-x64.tar.gz` with GitHub release asset
  digest `sha256:f0ee3292df6e2fcdf71dafc6469f0f7173689f60d0ded1b3454a0a70fa1510dd`.
  Its `llama-server --version` reports the same build/commit; it links
  the system Vulkan loader and OpenSSL/zlib/zstd/OpenMP runtimes declared
  in `release.json`.

## Packaging boundary and bundled ROCm tradeoff

- `rocm-gfx1151` is self-contained: its `.deb`/`.rpm` does not depend on
  `strixd-rocm-nightly-gfx1151` and its OCI image is based on
  `ubuntu:24.04`, avoiding a duplicate 12.5 GB ROCm base install. The
  cost is package size: the unpacked bin tree is ~2.7 GB (743 MB
  compressed archive); packages use zstd compression and are checked
  against the 2 GiB release-asset cap. The runtime dependency set is
  limited to base OS libraries (`libc6`, `libgcc-s1`, `libstdc++6` deb;
  `glibc`, `libgcc`, `libstdc++` rpm).
- `vulkan` declares the Vulkan loader and libraries its prebuilt binaries
  link (`libgomp1`, `libssl3t64 | libssl3`, `zlib1g`, `libzstd1`,
  `libvulkan1` deb; `libgomp`, `openssl-libs`, `zlib`, `libzstd`,
  `vulkan-loader` rpm).
- No model weights are included or downloaded. The archives contain no self-update surface; strixd owns signed runner updates.
- Runtime contracts stay unchanged: binaries live under
  `/opt/strixd/runners/llama-cpp/bin/`, the entrypoint is `llama-server`,
  and the package remains `strixd-runner-llama-cpp` (MIT).

## Updating the pins

Update `runners/llama-cpp/release.json`, this file, the license copies
(if changed), and `tests/test_llama_cpp_runner.py` together. The build
fails closed on any missing asset, checksum mismatch, failed
qualification, unexpected archive member, or missing required path;
there is no unverified download-and-execute path.
