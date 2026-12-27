# syntax=docker/dockerfile:1
ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# MBufo (dardeaw/MBufo) is an MIT-licensed gufo fork. See
# runners/mbufo/PROVENANCE.md and docs/MBUFO_RUNNER.md. This build is
# pinned to an exact 40-hex commit (never a fork tag/branch) and applies
# patches/disable-admin.patch so the runner never exposes /admin* or the
# /admin/update/apply self-update route. NPU is not built: FastFlow SDK
# libhrx.so.0 and external .xclbin kernels are not in the repository.
ARG PINNED_UPSTREAM_COMMIT=235c2736e5a3eb2a1a9e14245f09733e7db81d3b
ARG UPSTREAM_COMMIT=235c2736e5a3eb2a1a9e14245f09733e7db81d3b
ARG RUNNER_VERSION=0.1.0
ARG BUILD_JOBS=2

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/dardeaw/MBufo" \
      org.opencontainers.image.revision="${UPSTREAM_COMMIT}" \
      org.opencontainers.image.description="MBufo (MIT gufo fork) Runner (rocm-gfx1151) for AMD Strix Halo (gfx1151); admin/self-update disabled"

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    AMDGPU_TARGETS=gfx1151 \
    GPU_TARGETS=gfx1151 \
    PATH=/opt/strixd/runners/mbufo/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/runners/mbufo/bin:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl file git ninja-build passwd pkg-config python3 \
      libicu-dev libcurl4-openssl-dev libssl-dev libpng-dev libjpeg-dev libwebp-dev libsndfile1-dev; \
    rm -rf /var/lib/apt/lists/*

# Fetch the exact pinned commit. Fork tags (mbufo-v*) are mutable, so
# never use UPSTREAM_REF/tag branch cloning here.
RUN set -eu; \
    test "$UPSTREAM_COMMIT" = "$PINNED_UPSTREAM_COMMIT" || { \
      echo "ERROR: MBufo Runner is pinned to $PINNED_UPSTREAM_COMMIT, got $UPSTREAM_COMMIT; update PROVENANCE.md, Dockerfile, build.sh and tests together" >&2; \
      exit 1; \
    }; \
    git init /src/mbufo; \
    git -C /src/mbufo remote add origin https://github.com/dardeaw/MBufo; \
    git -C /src/mbufo fetch --depth 1 origin "$UPSTREAM_COMMIT"; \
    git -C /src/mbufo checkout --detach FETCH_HEAD; \
    actual="$(git -C /src/mbufo rev-parse HEAD)"; \
    test "$actual" = "$UPSTREAM_COMMIT" || { \
      echo "ERROR: MBufo checkout mismatch: got $actual, expected $UPSTREAM_COMMIT" >&2; \
      exit 1; \
    }

# Security blocker: disable /admin*, the browser admin UI at GET /
# (including LoadingResponder while a model loads), and the
# /admin/update/apply self-update surface. Apply both the security patch
# and the GCC 13 libstdc++ math-overload compatibility patch; fail the
# build closed if either does not apply cleanly.
COPY patches/disable-admin.patch patches/gcc13-cmath.patch /tmp/mbufo-patches/
COPY PROVENANCE.md /tmp/mbufo-patches/PROVENANCE.md
COPY verify_admin_disabled.py /tmp/mbufo-patches/verify_admin_disabled.py
RUN set -eu; \
    git -C /src/mbufo apply --check /tmp/mbufo-patches/disable-admin.patch; \
    git -C /src/mbufo apply --check /tmp/mbufo-patches/gcc13-cmath.patch; \
    git -C /src/mbufo apply /tmp/mbufo-patches/disable-admin.patch; \
    git -C /src/mbufo apply /tmp/mbufo-patches/gcc13-cmath.patch; \
    grep -q 'MBUFO_DISABLE_ADMIN' /src/mbufo/CMakeLists.txt; \
    grep -q 'MBUFO_DISABLE_ADMIN' /src/mbufo/src/cli/serve/http_server.cpp; \
    rm -f /src/mbufo/scripts/mbufo_self_update.sh

# Build the GPU-only release binary against the pinned ROCm nightly base.
# TheRock 10.4 nightly layout notes (docs/NOTES.md, MBufo section):
#   - hipconfig lives in $ROCM_PATH/bin (add to PATH for CMake's HIP probe)
#   - ROCm device bitcode is under lib/llvm/amdgcn/bitcode, not the
#     default --rocm-path lookup for this tarball layout
#   - hipCUB/rocPRIM headers ship under include/hipccl (TheRock packaging)
#   - CMAKE_INSTALL_PREFIX is set at configure time so upstream's
#     mbufo-server symlink targets the runner bin dir, not /usr/local
RUN set -eu; \
    export PATH="/opt/strixd/rocm/current/bin:$PATH"; \
    cmake -S /src/mbufo -B /src/mbufo/build -G Ninja \
      -DCMAKE_BUILD_TYPE=RelWithDebInfo \
      -DBUILD_TESTING=OFF \
      -DMBUFO_BUILD_TOOLS=OFF \
      -DENGINE_ENABLE_HIP=ON \
      -DCMAKE_HIP_ARCHITECTURES=gfx1151 \
      -DGPU_TARGETS=gfx1151 \
      -DCMAKE_HIP_COMPILER=/opt/strixd/rocm/current/lib/llvm/bin/clang++ \
      -DCMAKE_HIP_FLAGS="--rocm-device-lib-path=/opt/strixd/rocm/current/lib/llvm/amdgcn/bitcode" \
      -DCMAKE_PREFIX_PATH=/opt/strixd/rocm/current \
      -DCMAKE_SYSTEM_PREFIX_PATH=/opt/strixd/rocm/current \
      -DHIPCUB_INCLUDE_DIR=/opt/strixd/rocm/current/include/hipccl \
      -DROCPRIM_INCLUDE_DIR=/opt/strixd/rocm/current/include/hipccl \
      -DROCWMMA_INCLUDE_DIR=/opt/strixd/rocm/current/include \
      -DCMAKE_INSTALL_PREFIX=/opt/strixd/runners/mbufo \
      -DMBUFO_DISABLE_ADMIN=ON \
      -DMBUFO_REVISION="$UPSTREAM_COMMIT"; \
    cmake --build /src/mbufo/build --target mbufo -j "$BUILD_JOBS"; \
    cmake --install /src/mbufo/build; \
    cp /tmp/mbufo-patches/PROVENANCE.md \
      /opt/strixd/runners/mbufo/share/licenses/mbufo/PROVENANCE.md; \
    test -x /opt/strixd/runners/mbufo/bin/mbufo; \
    test -e /opt/strixd/runners/mbufo/bin/mbufo-server; \
    for f in LICENSE NOTICE THIRD_PARTY_NOTICES.md PROVENANCE.md; do \
      test -f "/opt/strixd/runners/mbufo/share/licenses/mbufo/$f" || { \
        echo "ERROR: missing attribution file $f" >&2; exit 1; }; \
    done; \
    test -d /opt/strixd/runners/mbufo/share/licenses/mbufo/third-party; \
    grep -q "$UPSTREAM_COMMIT" /opt/strixd/runners/mbufo/share/licenses/mbufo/PROVENANCE.md; \
    file_out="$(file /opt/strixd/runners/mbufo/bin/mbufo)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: mbufo is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/mbufo/bin/mbufo 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for mbufo" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    timeout 30 /opt/strixd/runners/mbufo/bin/mbufo --help >/dev/null; \
    version_out="$(timeout 30 /opt/strixd/runners/mbufo/bin/mbufo --version)"; \
    printf '%s\n' "$version_out"; \
    case "$version_out" in \
      *"$UPSTREAM_COMMIT"*) ;; \
      *) echo "ERROR: mbufo --version does not report pinned commit $UPSTREAM_COMMIT" >&2; exit 1 ;; \
    esac; \
    (cd /opt/strixd/runners/mbufo && \
      python3 /tmp/mbufo-patches/verify_admin_disabled.py --startup-timeout 30); \
    rm -rf /tmp/mbufo-patches /src/mbufo /src/mbufo/build; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/mbufo/bin/mbufo", "--help"]
