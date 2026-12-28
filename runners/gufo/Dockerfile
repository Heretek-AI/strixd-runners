# syntax=docker/dockerfile:1
ARG BASE_IMAGE=ubuntu:24.04
ARG XRT_BUILD_IMAGE=ubuntu:24.04

# --- Stage 1: pinned XRT + amdxdna plugin (issue #34) -------------------
# Gufo's CMake requires an XRT prefix (XRT::xrt_coreutil) and its NPU
# module (libgufo_npu_xrt.so) links xrt_coreutil at runtime. XRT has no
# distribution package; upstream builds it Nix-only and pins the matched
# XRT + xdna-driver pair in gufo-org/gufo .devops/nix/xrt/default.nix.
# This stage builds that same pair from checksum-verified source
# tarballs and installs the prefix at /opt/xilinx/xrt (copied into the
# Runner image below):
#   XRT          06c43a7f93fee129d32def1d372e17a8e69c05d2 (2.27.0)
#   xdna-driver  010b7d2fbcb10b5412cdf829e0a53728f43de01d (plugin 2.26.0)
# Every fetched tarball (top-level and pinned submodules) is SHA-256
# verified before extraction. The stage is cached on its own inputs, so
# nightly builds only rebuild it when these pins change.
FROM ${XRT_BUILD_IMAGE} AS xrt-builder
ENV DEBIAN_FRONTEND=noninteractive
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl file ninja-build passwd pkg-config python3 \
      python3-jinja2 python3-markdown python3-yaml pybind11-dev python3-pybind11 \
      libboost-all-dev rapidjson-dev libelf-dev libdrm-dev libsystemd-dev \
      libcurl4-openssl-dev libssl-dev uuid-dev libcrypt-dev libncurses-dev \
      systemtap-sdt-dev opencl-headers ocl-icd-opencl-dev ocl-icd-dev; \
    rm -rf /var/lib/apt/lists/*

# Checksum-verified source fetch (codeload tarballs at pinned commits).
# Submodule commits are the exact gitlinks recorded in XRT
# 06c43a7f93fee129d32def1d372e17a8e69c05d2; ELFIO appears twice at the
# same commit (common/elf and aiebu/src/cpp/ELFIO).
RUN set -eu; \
    fetch() { \
      repo="$1"; sha="$2"; sum="$3"; dest="$4"; \
      curl --proto '=https' --proto-redir '=https' --tlsv1.2 --max-time 300 -fsSL \
        "https://codeload.github.com/${repo}/tar.gz/${sha}" -o /tmp/src.tar.gz; \
      printf '%s  %s\n' "$sum" /tmp/src.tar.gz | sha256sum -c -; \
      mkdir -p "$dest"; \
      tar -xzf /tmp/src.tar.gz --strip-components=1 -C "$dest"; \
      rm -f /tmp/src.tar.gz; \
    }; \
    fetch Xilinx/XRT 06c43a7f93fee129d32def1d372e17a8e69c05d2 ef93e72d3b793fc02b75d619bc6bd41385478f76aa78101f9c2f9cbd24cf2d9e /src/xrt; \
    fetch amd/xdna-driver 010b7d2fbcb10b5412cdf829e0a53728f43de01d d6b6d8f3b91c3cb9c964d2982042b6b910338260ac00737dadedf4cad1ece2cf /src/xdna; \
    fetch Xilinx/aiebu 1b398e72a3ef1ad6e1af4d0f63997af523952e6a ef91617b32844bd287e82e8d416af8d565d2f5e81896e8095c4d0fac45f8a0ea /src/xrt/src/runtime_src/core/common/aiebu; \
    fetch serge1/ELFIO f849001fc229c2598f8557e0df22866af194ef98 681209e9798ce17336d87ac86a9a650647baad0a6867bb94802bc73d8a6b4b83 /src/xrt/src/runtime_src/core/common/aiebu/src/cpp/ELFIO; \
    fetch jarro2783/cxxopts 10a7a647791fa3a24ec4f572f2573a6e0aaa881b a1ddfaa90b687c08c9c012e06e1b57a3cb159797c67371d6b9c65452e98f7d0b /src/xrt/src/runtime_src/core/common/aiebu/src/cpp/cxxopts; \
    fetch facebook/zstd f8745da6ff1ad1e7bab384bd1f9d742439278e99 4b0bd1f0cfb25e61b9103c35f27395530ff5b4c0d2513a00fd745849e85ea52c /src/xrt/src/runtime_src/core/common/aiebu/src/cpp/zstd; \
    fetch serge1/ELFIO f849001fc229c2598f8557e0df22866af194ef98 681209e9798ce17336d87ac86a9a650647baad0a6867bb94802bc73d8a6b4b83 /src/xrt/src/runtime_src/core/common/elf; \
    fetch microsoft/GSL a3534567187d2edc428efd3f13466ff75fe5805c c0379cff645543d5076216bc5b22a3426de57796fc043527a24a6e494628d8a6 /src/xrt/src/runtime_src/core/common/gsl; \
    fetch Xilinx/dma_ip_drivers a918c5196a09f95756af244a607d543d9dce5bfb 61764a6166567b218fad1173d7bbc201d46e6b3f42ef83ac221aed1a898c78cb /src/xrt/src/runtime_src/core/pcie/driver/linux/xocl/lib/libqdma; \
    fetch microsoft/Detours 9764cebcb1a75940e68fa83d6730ffaf0f669401 6c4397d5eab3372af971b18f5a07d61ad7a61ab7abecbcded4ce5381058e8313 /src/xrt/src/runtime_src/core/tools/xbtracer/Detours; \
    fetch Xilinx/XDP 62034fcb5b6960526351ce6e17c5cd5deade73e8 df9dc5a8057dbbc5f551d68a88419dcb006aa28fe10c4f3724df63aaea4f1399 /src/xrt/src/runtime_src/xdp; \
    fetch Xilinx/aie-codegen c97d788845dde6e5a26182ee8b7b238b786e1049 d00ff51c4d6af600e3d6faf612d16b1dcd56e445e701a0500d30bdbaa8355060 /src/xrt/src/runtime_src/xdp/aie-codegen; \
    fetch Xilinx/aie-regdb 3faba137f02db4dd3f64331e3a74a9b5584df8b7 94b3306605ce4bc748e2644dc74be325b29e6c1f53a9b4d80043e3193ddc5ee0 /src/xrt/src/runtime_src/xdp/aie-codegen/aie-regdb

# Adapt upstream's Nix postPatch for the container build: drop Alveo
# driver/DKMS paths, -Werror, and the wget fetch of the graphviz
# markdown extension (spec generation is skipped). Install the OpenCL
# ICD inside the prefix instead of /etc/OpenCL/vendors.
RUN set -eu; \
    cd /src/xrt; \
    sed -i 's|add_subdirectory(runtime_src/core/pcie/driver)|#add_subdirectory(runtime_src/core/pcie/driver)|' src/CMakeLists.txt; \
    find . -name CMakeLists.txt -exec sed -i 's/-Werror//g' {} +; \
    printf '%s\n' \
      'from markdown.extensions import Extension' \
      '' \
      'class GraphvizBlocksExtension(Extension):' \
      '    def extendMarkdown(self, md):' \
      '        pass' \
      '' \
      'GraphvizExtension = GraphvizBlocksExtension' \
      '' \
      'def makeExtension(**kwargs):' \
      '    return GraphvizBlocksExtension(**kwargs)' \
      > src/runtime_src/core/common/aiebu/specification/markdown_graphviz_svg.py; \
    find . -name CMakeLists.txt -exec grep -l "wget" {} + | while read -r f; do \
      sed -i 's|COMMAND wget|COMMAND true # wget|g' "$f"; \
      sed -i 's|COMMAND powershell wget|COMMAND true # powershell wget|g' "$f"; \
    done; \
    printf '%s\n' \
      '# Disabled for the container build: spec generation skipped.' \
      'message(STATUS "Skipping aie2ps spec generation (container build)")' \
      > src/runtime_src/core/common/aiebu/specification/aie2ps/CMakeLists.txt; \
    sed -i 's|set(OCL_ICD_INSTALL_PREFIX "/etc/OpenCL/vendors")|set(OCL_ICD_INSTALL_PREFIX "${CMAKE_INSTALL_PREFIX}/etc/OpenCL/vendors")|' src/CMake/icd.cmake

RUN set -eu; \
    cmake -S /src/xrt -B /build/xrt -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DDISABLE_WERROR=ON \
      -DXRT_NPU=ON -DXRT_ALVEO=OFF \
      -DXRT_DKMS_DRIVER_SRC_BASE_DIR="" \
      -DXRT_DKMS_INSTALL_DIR=/opt/xilinx/xrt/share/xrt-dkms \
      -DXRT_UPSTREAM_DEBIAN=ON \
      -DCMAKE_INSTALL_PREFIX=/opt/xilinx/xrt \
      -DXRT_INSTALL_PREFIX=/opt/xilinx/xrt \
      -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_INSTALL_BINDIR=bin -DCMAKE_INSTALL_INCLUDEDIR=include \
      -DXRT_ENABLE_PYXRT=OFF; \
    cmake --build /build/xrt -j"$(nproc)"; \
    cmake --install /build/xrt; \
    test -f /opt/xilinx/xrt/share/cmake/XRT/xrt-config.cmake; \
    test -f /opt/xilinx/xrt/lib/libxrt_coreutil.so

# Build the matched amdxdna driver plugin against the XRT prefix. The
# MAP_LOCKED -> MAP_POPULATE patch mirrors gufo's xrt-plugin-amdxdna.nix
# (the 64 MiB device heap pins pages itself; MAP_LOCKED would need an
# unlimited memlock limit).
COPY xdna-wrapper.CMakeLists.txt /tmp/xdna-wrapper.CMakeLists.txt
RUN set -eu; \
    cd /src/xdna; \
    sed -i 's/MAP_SHARED | MAP_LOCKED | flags/MAP_SHARED | MAP_POPULATE | flags/' src/shim/buffer.cpp; \
    grep -q 'MAP_POPULATE' src/shim/buffer.cpp; \
    find . -name CMakeLists.txt -exec sed -i 's/-Werror//g' {} +; \
    sed -i '/install(TARGETS.*XRT_CORE_TARGET/d; /install(TARGETS.*XRT_COREUTIL_TARGET/d; /install(TARGETS.*XDNA_TARGET.*DESTINATION.*XDNA_BIN_DIR/d' src/shim/CMakeLists.txt; \
    cp /tmp/xdna-wrapper.CMakeLists.txt CMakeLists.txt; \
    cmake -S /src/xdna -B /build/xdna -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DXRT_VERSION_STRING=2.26.0 \
      -DXRT_INSTALL_DIR=/opt/xilinx/xrt \
      -DXRT_SOURCE_DIR=/src/xrt/src \
      -DCMAKE_INSTALL_PREFIX=/opt/xilinx/xrt; \
    cmake --build /build/xdna -j"$(nproc)"; \
    cmake --install /build/xdna; \
    test -e /opt/xilinx/xrt/lib/libxrt_driver_xdna.so.2; \
    rm -rf /src /build

# --- Stage 2: pinned Loom upstream runtime (hrx-system) -----------------
# The loom extension builds libloom_text_embed.so against HRX libraries
# exported from the hrx-system release pinned in gufo's
# src/models/loom/runtime.cmake (v0.3.0, revision e2c41a7...). Upstream
# normally builds those during gufo configure (3600 steps + network
# downloads, including a rate-limited GitLab libdrm fetch); doing it in
# this cached stage mirrors gufo's .devops/nix/hrx/loom-runtime.nix:
# every locked dependency is SHA-256 verified, libdrm headers come from
# Ubuntu libdrm-dev, and the exported prefix is passed via
# GUFO_LOOM_UPSTREAM (a gufo pickup of a different hrx-system revision
# fails the revision check in runtime.cmake instead of silently mixing
# versions).
FROM ${BASE_IMAGE} AS loom-builder
ENV DEBIAN_FRONTEND=noninteractive
ARG GUFO_LOOM_HRX_REVISION=e2c41a720363911c04606ce0f4417e2d55630352
ARG GUFO_LOOM_HRX_SHA256=3b02486d07d32d03901f41915605a21840211db4e93b040dfa55283d68d27fd8
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl git libdrm-dev ninja-build python3; \
    rm -rf /var/lib/apt/lists/*
COPY loom/hrx-deps.py /opt/gufo/loom-deps.py
COPY loom/loom_upstream.cmake /opt/gufo/loom_upstream.cmake
COPY loom/export_upstream.py /opt/gufo/export_upstream.py
RUN set -eu; \
    curl --proto '=https' --proto-redir '=https' --tlsv1.2 --max-time 300 -fsSL \
      "https://codeload.github.com/ROCm/hrx-system/tar.gz/${GUFO_LOOM_HRX_REVISION}" -o /tmp/hrx.tar.gz; \
    printf '%s  %s\n' "$GUFO_LOOM_HRX_SHA256" /tmp/hrx.tar.gz | sha256sum -c -; \
    mkdir -p /src/hrx; \
    tar -xzf /tmp/hrx.tar.gz --strip-components=1 -C /src/hrx; \
    rm -f /tmp/hrx.tar.gz; \
    python3 /opt/gufo/loom-deps.py fetch /src/hrx /opt/gufo/hrx-deps; \
    python3 /opt/gufo/loom-deps.py rewrite /src/hrx /opt/gufo/hrx-deps; \
    mkdir -p /opt/gufo/libdrm-headers/include/drm /opt/gufo/libdrm-headers/data /opt/gufo/libdrm-headers/LICENSES; \
    cp /usr/include/libdrm/drm.h /usr/include/libdrm/drm_mode.h /usr/include/libdrm/amdgpu_drm.h /opt/gufo/libdrm-headers/include/drm/; \
    cp /usr/share/libdrm/amdgpu.ids /opt/gufo/libdrm-headers/data/; \
    cp /usr/share/doc/libdrm-dev/copyright /opt/gufo/libdrm-headers/LICENSES/MIT.txt
RUN set -eu; \
    cmake -S /src/hrx -B /build -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
      -DIREE_ENABLE_POSITION_INDEPENDENT_CODE=ON \
      -DIREE_BUILD_TESTS=OFF \
      -DIREE_ENABLE_WERROR_FLAG=OFF \
      -DLIBHRX_BUILD=OFF \
      -DIREE_HAL_DRIVER_AMD_XDNA=OFF \
      -DLOOM_TARGET_ALL_AMD_GPU=ON \
      -DLOOM_IMPORT_CXX=ON \
      -DIREE_CMAKE_TRY_FILE=/opt/gufo/loom_upstream.cmake \
      -DFETCHCONTENT_SOURCE_DIR_LIBDRM_HEADERS=/opt/gufo/libdrm-headers; \
    cmake --build /build --target loom_upstream -- -d keeprsp -j"$(nproc)"; \
    python3 /opt/gufo/export_upstream.py /src/hrx /build /opt/gufo/loom-upstream "$GUFO_LOOM_HRX_REVISION"; \
    test -f /opt/gufo/loom-upstream/loom_upstream.cmake; \
    rm -rf /src /build /opt/gufo/hrx-deps

# --- Stage 3: gufo Runner -------------------------------------------------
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
    XILINX_XRT=/opt/xilinx/xrt \
    AMDGPU_TARGETS=gfx1151 \
    PATH=/opt/strixd/runners/gufo/bin:/opt/xilinx/xrt/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

COPY runtime_libs.py /opt/gufo/runtime_libs.py
# Pinned XRT + amdxdna plugin prefix built in stage 1.
COPY --from=xrt-builder /opt/xilinx/xrt /opt/xilinx/xrt
# Pinned Loom upstream (hrx-system) export built in stage 2.
COPY --from=loom-builder /opt/gufo/loom-upstream /opt/gufo/loom-upstream

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl ffmpeg file git ninja-build passwd pkg-config python3; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /opt/strixd/runners/gufo/lib/runtime; \
    printf '%s\n' /opt/xilinx/xrt/lib /opt/strixd/runners/gufo/lib/runtime > /etc/ld.so.conf.d/strixd-runner-gufo.conf; \
    ldconfig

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
# the NPU module gufo_npu_xrt links XRT::xrt_coreutil). XRT is baked
# into this image from the pinned source pair in stage 1 (override
# with XRT_DIR/XRT_PREFIX only for a custom prebuilt prefix).
# Extensions: GUFO_EXTENSIONS_FROM_LOCK=ON selects the shipped
# extensions.lock set (as releases do, docs/install/source.md:35-37)
# instead of discovery; embedding_gemma2/minimax_h3 additionally need
# the FFmpeg dev libraries (their extension.json `packages`).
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
    else xrt_cmake_args="-DXRT_DIR=/opt/xilinx/xrt/share/cmake/XRT"; \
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
      -DGUFO_LOOM_UPSTREAM=/opt/gufo/loom-upstream \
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
    python3 /opt/gufo/runtime_libs.py bundle \
      --out-dir /opt/strixd/runners/gufo/lib/runtime \
      /opt/strixd/runners/gufo/bin/gufo \
      /opt/strixd/runners/gufo/lib/gufo/libgufo_npu_xrt.so \
      /opt/strixd/runners/gufo/lib/gufo/libloom_text_embed.so \
      /opt/xilinx/xrt/lib/libxrt_coreutil.so.2 \
      /opt/xilinx/xrt/lib/libxrt_driver_xdna.so.2; \
    test -n "$(find /opt/strixd/runners/gufo/lib/runtime -maxdepth 1 -type f -name '*.so*' -print -quit)"; \
    ldconfig; \
    cp /src/gufo/LICENSE /opt/strixd/runners/gufo/bin/LICENSE; \
    file_out="$(file /opt/strixd/runners/gufo/bin/gufo)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: gufo is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(LD_LIBRARY_PATH=/opt/strixd/runners/gufo/lib/runtime:/opt/strixd/runners/gufo/lib/gufo:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64 \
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
    module_ldd="$(ldd /opt/strixd/runners/gufo/lib/gufo/libgufo_npu_xrt.so 2>&1 || true)"; \
    printf '%s\n' "$module_ldd"; \
    case "$module_ldd" in \
      *"not found"*) echo "ERROR: libgufo_npu_xrt.so has unresolved libraries (XRT prefix missing from loader path)" >&2; exit 1 ;; \
      *) ;; \
    esac; \
    plugin_ldd="$(ldd /opt/xilinx/xrt/lib/libxrt_driver_xdna.so.2 2>&1 || true)"; \
    printf '%s\n' "$plugin_ldd"; \
    case "$plugin_ldd" in \
      *"not found"*) echo "ERROR: libxrt_driver_xdna.so.2 has unresolved libraries" >&2; exit 1 ;; \
      *) ;; \
    esac; \
    timeout 30 /opt/strixd/runners/gufo/bin/gufo --help; \
    timeout 30 /opt/strixd/runners/gufo/bin/gufo --version; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    chgrp -R strixd /opt/strixd/runners/gufo/lib/runtime; \
    chmod 0750 /opt/strixd/runners/gufo/lib/runtime; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi; \
    rm -rf /src/gufo /opt/gufo "$HOME/.rustup" "$HOME/.cargo"

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/gufo/bin/gufo", "--help"]
