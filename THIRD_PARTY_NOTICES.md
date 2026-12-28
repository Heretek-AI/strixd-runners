# Third-Party Notices — strixd-runners

This repository builds runner packages from upstream projects. The
`llama-cpp` runner (issue #245) consumes pinned prebuilt upstream archives
instead of compiling llama.cpp from source. All bundled upstreams below
are MIT-licensed.

## llama.cpp

- **Upstream:** `ggml-org/llama.cpp` — <https://github.com/ggml-org/llama.cpp>
- **Pinned commit/build:** `3c13a6e30951f860e91391cc898ed1407daa3c73` (build 13731)
- **License:** MIT — Copyright (c) 2023-2026 The ggml authors
- **License text:** [`licenses/llama.cpp-MIT.txt`](licenses/llama.cpp-MIT.txt)
- **Packaged via:** `llama-b13731-bin-ubuntu-vulkan-x64.tar.gz`
  (ggml-org/llama.cpp release `b13731`, SHA-256
  `f0ee3292df6e2fcdf71dafc6469f0f7173689f60d0ded1b3454a0a70fa1510dd`) and,
  for the ROCm archive below, llama.cpp built by `lemonade-sdk/llamacpp-rocm`.
- The archive includes `LICENSE` in the runner bin directory.

## llamacpp-rocm

- **Upstream:** `lemonade-sdk/llamacpp-rocm` — <https://github.com/lemonade-sdk/llamacpp-rocm>
- **Pinned release:** `b1420` (`2026-12-27T14:44:07Z`; verified repository
  main commit `24834bb28d43da9f2803a1c8e1aa5e1a77157675`)
- **License:** MIT — Copyright (c) 2025 llamacpp-rocm
- **License text:** [`licenses/llamacpp-rocm-MIT.txt`](licenses/llamacpp-rocm-MIT.txt)
- **Packaged asset:** `llama-b1420-ubuntu-rocm-gfx1151-x64.zip` (SHA-256
  `2e51994e69139411fa1eb9c2c807018eaf1af25f015d120832f1a1775d92e4fd`,
  742,880,671 bytes; upstream `checksums.txt` SHA-256
  `c1bc3f1b37c4c4e012f48d9137014f409ce63d1c8eb32eebe3cf27fcc7ed6f20` and
  qualification JSON SHA-256
  `a6eb5e7c2ee8bb4c895a2f0ac264d362fdf7de4c14294fb82dca29c74b1c264e`).
- The gfx1151 archive bundles its own ROCm `10.4.0a20261227` runtime
  libraries (MIT-licensed ROCm/TheRock components; upstream
  qualification T0.4/T1.6 verified they load from the archive itself).
  Because of that bundled ROCm runtime the `rocm-gfx1151` runner package is
  self-contained and does not depend on `strixd-rocm-nightly-gfx1151`.

## Other runners

Other runner recipes (`libosmos`, `project-maya`, `gufo`, `crucible-strix-halo`,
`rocm-nightly-gfx1151`, `mbufo`) declare their upstream licenses in their
`nfpm.yaml` manifests and build from their own pinned upstream sources; see
`docs/NOTES.md` and `docs/MBUFO_RUNNER.md` for their provenance records.
