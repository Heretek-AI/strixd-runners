ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# build.sh (--configuration is fixed rocm-gfx1151) resolves BASE_IMAGE
# fully to the ROCm nightly base image; Docker cannot select FROM
# conditionally, so this file takes one resolved base image. Gufo has
# no Vulkan path upstream (grep of CMakeLists.txt finds no Vulkan):
# ENGINE_ENABLE_HIP=OFF builds a CPU-only binary for host checks,
# which is not a gfx1151 Runner configuration, so this file always
# builds the HIP configuration.
ARG UPSTREAM_REF=
ARG UPSTREAM_COMMIT=
ARG RUNNER_VERSION=
ARG RUST_TOOLCHAIN=
ARG XRT_DIR=
ARG XRT_PREFIX=

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/gufo-org/gufo" \
      org.opencontainers.image.description="gufo Runner (rocm-gfx1151) for AMD Strix Halo (gfx1151)"

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    AMDGPU_TARGETS=gfx1151 \
    PATH=/opt/strixd/runners/gufo/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl ffmpeg file git ninja-build passwd pkg-config python3; \
    rm -rf /var/lib/apt/lists/*

# gufo is a CMake+Cargo build: `cmake --preset release`
# (RelWithDebInfo, BUILD_TESTING=OFF, ENGINE_ENABLE_HIP=ON) is the
# shipped configuration (CMakePresets.json "release"; the Nix
# package; docs/install/source.md). UPSTREAM_COMMIT (resolved by
# build.sh via the GitHub API) pins the exact commit: changing it
# invalidates this layer while unchanged commits keep the cache.
# Without it the clone follows the ref/HEAD.
RUN set -eu; \
    if [ -n "$UPSTREAM_COMMIT" ]; then \
      git init /src/gufo; \
      git -C /src/gufo remote add origin https://github.com/gufo-org/gufo; \
      git -C /src/gufo fetch --depth 1 origin "$UPSTREAM_COMMIT"; \
      git -C /src/gufo checkout FETCH_HEAD; \
    elif [ -n "$UPSTREAM_REF" ]; then \
      git clone --depth 1 --branch "$UPSTREAM_REF" \
        https://github.com/gufo-org/gufo /src/gufo; \
    else \
      git clone --depth 1 https://github.com/gufo-org/gufo /src/gufo; \
    fi

# Verified upstream build (docs/NOTES.md, R4): the Rust components
# link into a static library (src/platform/ffi/rust_bundle runs
# `cargo build --locked`); rust-toolchain.toml pins the toolchain
# (channel, profile minimal -- only rustc/cargo are needed to build;
# the rustfmt/clippy components are for upstream CI checks). Install
# rustup with that channel. Configure-time REQUIRED deps (CMakeLists
# + rust_bundle): ICU (libicu-dev), PkgConfig libwebp (libwebp-dev),
# libopus (libopus-dev), uuid (uuid-dev), hip/hipblas/hipblaslt/
# rocblas/hipcub/rocprim/rocwmma from ROCM_PATH, and XRT headers +
# library (CMakeLists.txt:92-93, REQUIRED on every configuration:
# the NPU module gufo_npu_xrt links XRT::xrt_coreutil). XRT has no
# distribution package (docs/install/source.md:39-42): XRT_DIR must
# name a prebuilt XRT prefix (e.g. /opt/xilinx/xrt from the pinned
# XRT + xdna-driver plugin pair, .devops/nix/xrt/default.nix) baked
# into the base image or provided by the caller; building XRT from
# source in this image is a Nix-only upstream build and is not
# reproduced here. Extensions: GUFO_EXTENSIONS_FROM_LOCK=ON selects
# the shipped extensions.lock set (as releases do,
# docs/install/source.md:35-37) instead of discovery;
# embedding_gemma2/minimax_h3 additionally need the FFmpeg dev
# libraries (their extension.json `packages`).
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      libavcodec-dev libavformat-dev libavutil-dev libicu-dev libopus-dev \
      libswscale-dev libwebp-dev uuid-dev; \
    rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    if [ -z "$RUST_TOOLCHAIN" ]; then \
      RUST_TOOLCHAIN="$(sed -n 's/^channel = "\(.*\)"/\1/p' /src/gufo/rust-toolchain.toml)"; \
    fi; \
    test -n "$RUST_TOOLCHAIN" || { echo "ERROR: could not determine the Rust toolchain channel" >&2; exit 1; }; \
    case "$RUST_TOOLCHAIN" in \
      *[!A-Za-z0-9._-]*|*..*) echo "ERROR: invalid RUST_TOOLCHAIN: $RUST_TOOLCHAIN" >&2; exit 1 ;; \
      *) ;; \
    esac; \
    curl --proto '=https' --proto-redir '=https' --tlsv1.2 --max-time 120 -fsSL https://sh.rustup.rs -o /tmp/rustup-init.sh; \
    printf '%s  %s\n' "ebecdaf415e016c8f33721c5f8fddcd6bfb50e35a571113ff581baa9de4283a1" "/tmp/rustup-init.sh" | sha256sum -c -; \
    sh /tmp/rustup-init.sh -y --no-modify-path --profile minimal --default-toolchain "$RUST_TOOLCHAIN"; \
    rm -f /tmp/rustup-init.sh; \
    rm -rf "$HOME/.cargo/registry"

# Build gufo from the pinned source. The C++ compiler is hipcc via
# CMAKE_HIP_COMPILER, as the Nix build passes clang from ROCm
# (package.nix). gufo_core links ICU, libwebp, Threads, gufo_rust
# (which links libopus) and OpenMP when found (CMakeLists.txt:527-554
# find_package(OpenMP) -- no REQUIRED, so libgomp is declared only
# when the build machine's compiler finds it; see docs/NOTES.md).
# gufo itself does not link XRT: the NPU module
# (lib/gufo/libgufo_npu_xrt.so) is dlopen'd on first NPU use
# (src/platform/npu/probe.cpp) and links XRT::xrt_coreutil there.
RUN set -eu; \
    export PATH="$HOME/.cargo/bin:$PATH"; \
    if [ -n "$XRT_DIR" ]; then xrt_cmake_args="-DXRT_DIR=$XRT_DIR"; \
    elif [ -n "$XRT_PREFIX" ]; then xrt_cmake_args="-DXRT_DIR=$XRT_PREFIX/share/cmake/XRT"; \
    else \
      echo "ERROR: XRT_DIR (or XRT_PREFIX) must name a prebuilt XRT CMake config dir; XRT has no distribution package" >&2; \
      exit 1; \
    fi; \
    cmake -S /src/gufo -B /src/gufo/build -G Ninja \
      -DCMAKE_BUILD_TYPE=RelWithDebInfo \
      -DBUILD_TESTING=OFF -DGUFO_BUILD_TOOLS=OFF \
      -DENGINE_ENABLE_HIP=ON \
      -DCMAKE_HIP_ARCHITECTURES=gfx1151 \
      -DCMAKE_HIP_COMPILER=/opt/strixd/rocm/current/llvm/bin/clang++ \
      -DCMAKE_PREFIX_PATH=/opt/strixd/rocm/current \
      -DCMAKE_SYSTEM_PREFIX_PATH=/opt/strixd/rocm/current \
      -DGUFO_EXTENSIONS_FROM_LOCK=ON \
      -DGUFO_RELEASE_VERSION="$RUNNER_VERSION" \
      "$xrt_cmake_args"; \
    cmake --build /src/gufo/build --target gufo -j"$(nproc)"; \
    cmake --install /src/gufo/build --prefix /opt/strixd/runners/gufo; \
    test -x /opt/strixd/runners/gufo/bin/gufo || { echo "ERROR: gufo binary missing after install" >&2; exit 1; }; \
    mkdir -p /opt/strixd/runners/gufo/lib/gufo; \
    if [ -f /opt/strixd/runners/gufo/lib/gufo/libgufo_npu_xrt.so ]; then \
      echo "gufo NPU XRT module installed"; \
    else \
      echo "ERROR: libgufo_npu_xrt.so missing from install tree" >&2; exit 1; \
    fi; \
    if [ -f /opt/strixd/runners/gufo/lib/gufo/libloom_text_embed.so ]; then \
      echo "loom runtime installed"; \
    else \
      echo "ERROR: libloom_text_embed.so missing from install tree" >&2; exit 1; \
    fi; \
    cp /src/gufo/LICENSE /opt/strixd/runners/gufo/bin/LICENSE; \
    file_out="$(file /opt/strixd/runners/gufo/bin/gufo)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: gufo is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(LD_LIBRARY_PATH=/opt/strixd/runners/gufo/lib/gufo:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64 \
      ldd /opt/strixd/runners/gufo/bin/gufo 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for gufo" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    timeout 30 /opt/strixd/runners/gufo/bin/gufo --help; \
    timeout 30 /opt/strixd/runners/gufo/bin/gufo --version; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi; \
    rm -rf /src/gufo "$HOME/.rustup" "$HOME/.cargo"

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/gufo/bin/gufo", "--help"]
