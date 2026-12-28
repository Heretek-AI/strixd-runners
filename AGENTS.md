# Agent Instructions — Heretek-AI/strixd-runners

1. Read [GLOSSARY.md](./GLOSSARY.md) and [docs/IMPLEMENTATION_PROMPT.md](./docs/IMPLEMENTATION_PROMPT.md) before editing build scripts, Dockerfiles, or `nfpm.yaml` manifests.
2. For source-built ROCm engines always target `https://nightly.repo.amd.com/rocm/core/tarball/` (`therock-dist-linux-gfx1151-*.tar.gz`, excluding `-tests-`) via `scripts/resolve-rocm-nightly.sh`. Self-contained upstream archives (e.g. `llama-cpp` from pinned `lemonade-sdk/llamacpp-rocm` / `ggml-org/llama.cpp` releases) pin their own bundled runtime/checksums in `release.json` instead.
3. Every `.deb` and `.rpm` must be generated via `nfpm` and declare its runtime dependencies. Source-built ROCm engines depend on `strixd-rocm-nightly-gfx1151` (installed under `/opt/strixd/rocm/<version>`); self-contained archive runners (currently `llama-cpp`) bundle their own ROCm runtime and must declare only their documented base-OS/loader dependencies rather than duplicating the shared base.
4. Pin every third-party GitHub Action to a full 40-hex commit SHA and validate all workflows with `actionlint` and shell scripts with `shellcheck`.
5. Work one milestone (one GitHub issue) per topic branch and PR. Stage explicit paths and sign off commits (`git commit --signoff`).
