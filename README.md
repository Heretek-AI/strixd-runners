# strixd-runners

Nightly ROCm (`TheRock gfx1151`) `.deb`, `.rpm`, and GHCR OCI **Runner** build factory and `runners.json` registry for [`Heretek-AI/strixd`](https://github.com/Heretek-AI/strixd).

## Engines & Configurations

| Engine | Upstream | Configurations |
| --- | --- | --- |
| `rocm-nightly-gfx1151` | `https://nightly.repo.amd.com/rocm/core/tarball/` | `rocm-gfx1151` (shared base package & OCI layer) |
| `libosmos` | `mrsirg97-rgb/libosmos` | `rocm-gfx1151` |
| `project-maya` | `mw00/project-maya` | `rocm-gfx1151` |
| `gufo` | `gufo-org/gufo` | `rocm-gfx1151` |
| `crucible-strix-halo` | `jaedync/crucible-strix-halo` | `rocm-gfx1151` |
| `llama-cpp` | `lemonade-sdk/llamacpp-rocm` `b1420` (gfx1151) + `ggml-org/llama.cpp` `b13731` (vulkan), pinned in `runners/llama-cpp/release.json` | `rocm-gfx1151`, `vulkan` |

See [GLOSSARY.md](./GLOSSARY.md) and [docs/IMPLEMENTATION_PROMPT.md](./docs/IMPLEMENTATION_PROMPT.md) for the milestone-by-milestone implementation guide.
