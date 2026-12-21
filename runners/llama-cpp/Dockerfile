ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# build.sh (--configuration) resolves BASE_IMAGE fully: the ROCm nightly
# base image for rocm-gfx1151, ubuntu:24.04 for vulkan. Docker cannot
# select FROM conditionally, so this file takes one resolved base image.
ARG CONFIGURATION=rocm-gfx1151
ARG UPSTREAM_REF=
ARG UPSTREAM_COMMIT=
ARG RUNNER_VERSION=

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/ggml-org/llama.cpp" \
      org.opencontainers.image.description="llama.cpp Runner (${CONFIGURATION}) for AMD Strix Halo (gfx1151)"

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    PATH=/opt/strixd/runners/llama-cpp/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/runners/llama-cpp/lib:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64

RUN set -eu; \
    case "$CONFIGURATION" in \
      rocm-gfx1151|vulkan) ;; \
      *) echo "ERROR: unknown CONFIGURATION=$CONFIGURATION (expected rocm-gfx1151 or vulkan)" >&2; exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake file git libgomp1 libssl-dev passwd python3; \
    if [ "$CONFIGURATION" = "vulkan" ]; then \
      apt-get install -y --no-install-recommends libvulkan1 libvulkan-dev; \
    fi; \
    rm -rf /var/lib/apt/lists/*

# UPSTREAM_COMMIT (resolved by build.sh via the GitHub API) pins the
# exact commit: changing it invalidates this layer while unchanged
# commits keep the cache. Without it the clone follows the ref/HEAD.
RUN set -eu; \
    if [ -n "$UPSTREAM_COMMIT" ]; then \
      git init /src/llama.cpp; \
      git -C /src/llama.cpp remote add origin https://github.com/ggml-org/llama.cpp; \
      git -C /src/llama.cpp fetch --depth 1 origin "$UPSTREAM_COMMIT"; \
      git -C /src/llama.cpp checkout FETCH_HEAD; \
    elif [ -n "$UPSTREAM_REF" ]; then \
      git clone --depth 1 --branch "$UPSTREAM_REF" \
        https://github.com/ggml-org/llama.cpp /src/llama.cpp; \
    else \
      git clone --depth 1 https://github.com/ggml-org/llama.cpp /src/llama.cpp; \
    fi

# Verified upstream flags (docs/NOTES.md, R2): HIP accepts both
# AMDGPU_TARGETS and GPU_TARGETS (ggml forwards the former to the
# latter); Vulkan needs the headers/loader development package above.
# BUILD_SHARED_LIBS=OFF keeps llama-server self-contained so the
# packaged /opt/strixd/runners/llama-cpp/bin needs no sibling libraries
# from this tree (external HIP/Vulkan loader libraries still apply).
RUN set -eu; \
    if [ "$CONFIGURATION" = "rocm-gfx1151" ]; then \
      HIPCXX="$(hipconfig -l)/clang" HIP_PATH="$(hipconfig -R)" \
        cmake -S /src/llama.cpp -B /src/llama.cpp/build \
          -DGGML_HIP=ON -DAMDGPU_TARGETS=gfx1151 -DGPU_TARGETS=gfx1151 \
          -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=OFF -DLLAMA_BUILD_TESTS=OFF \
          -DCMAKE_BUILD_TYPE=Release \
          -DCMAKE_INSTALL_PREFIX=/opt/strixd/runners/llama-cpp; \
    else \
      cmake -S /src/llama.cpp -B /src/llama.cpp/build \
        -DGGML_VULKAN=ON \
        -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=OFF -DLLAMA_BUILD_TESTS=OFF \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/opt/strixd/runners/llama-cpp; \
    fi; \
    cmake --build /src/llama.cpp/build --config Release -j"$(nproc)"; \
    cmake --install /src/llama.cpp/build; \
    if [ ! -x /opt/strixd/runners/llama-cpp/bin/llama-server ]; then \
      mkdir -p /opt/strixd/runners/llama-cpp/bin; \
      cp /src/llama.cpp/build/bin/llama-server /opt/strixd/runners/llama-cpp/bin/llama-server; \
    fi; \
    file_out="$(file /opt/strixd/runners/llama-cpp/bin/llama-server)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: llama-server is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/llama-cpp/bin/llama-server 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for llama-server" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    /opt/strixd/runners/llama-cpp/bin/llama-server --version; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi; \
    rm -rf /src/llama.cpp/build

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/llama-cpp/bin/llama-server", "--version"]
