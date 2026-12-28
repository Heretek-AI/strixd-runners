ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# build.sh (--configuration is fixed rocm-gfx1151) resolves BASE_IMAGE
# fully to the ROCm nightly base image; Docker cannot select FROM
# conditionally, so this file takes one resolved base image.
ARG UPSTREAM_REF=
ARG UPSTREAM_COMMIT=
ARG RUNNER_VERSION=
ARG LLAMA_CPP_COMMIT=

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/mw00/project-maya" \
      org.opencontainers.image.description="project-maya Runner (rocm-gfx1151) for AMD Strix Halo (gfx1151)"

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    AMDGPU_TARGETS=gfx1151 \
    PATH=/opt/strixd/runners/project-maya/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/runners/project-maya/lib:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl file git ninja-build passwd python3 python3-jinja2 unzip; \
    rm -rf /var/lib/apt/lists/*

# Read-only-/opt-safe launcher: runs the shipped maya.py with the
# system Python (3.10+) and never creates a .venv inside /opt.
COPY maya.sh /opt/strixd/runners/project-maya/bin/maya.sh

# project-maya is a CMake build: the engines (maya, maya-ds4, maya-mm3)
# are the targets upstream's own docker/Dockerfile builds, compiled
# for HIP. UPSTREAM_COMMIT (resolved by build.sh via the GitHub API)
# pins the exact commit: changing it invalidates this layer while
# unchanged commits keep the cache. Without it the clone follows the
# ref/HEAD.
RUN set -eu; \
    if [ -n "$UPSTREAM_COMMIT" ]; then \
      git init /src/project-maya; \
      git -C /src/project-maya remote add origin https://github.com/mw00/project-maya; \
      git -C /src/project-maya fetch --depth 1 origin "$UPSTREAM_COMMIT"; \
      git -C /src/project-maya checkout FETCH_HEAD; \
    elif [ -n "$UPSTREAM_REF" ]; then \
      git clone --depth 1 --branch "$UPSTREAM_REF" \
        https://github.com/mw00/project-maya /src/project-maya; \
    else \
      git clone --depth 1 https://github.com/mw00/project-maya /src/project-maya; \
    fi

# Verified upstream build (docs/NOTES.md, R4): maya.py's HIP setup
# (compile_engine_hip) configures -DMAYA_ENABLE_HIP=ON
# -DMAYA_ENABLE_CUDA=OFF -DMAYA_PREFILL_MMQ=ON -DMAYA_NATIVE_EXPERTS=ON
# -DMAYA_BUILD_TESTS=OFF -DCMAKE_HIP_ARCHITECTURES=gfx1151
# -DCMAKE_HIP_COMPILER=<ROCM>/llvm/bin/clang++
# -DCMAKE_PREFIX_PATH=<ROCM> -DMAYA_GGML_DIR=<llama.cpp checkout>.
# cmake/hip_backend.cmake validates gfx1151 and requires the hip and
# hipblas CMake packages from ROCM_PATH; hipblaslt is optional (QUIET).
# ggml comes from the llama.cpp commit setup.py pins (LLAMA_CPP_COMMIT,
# or the CMakeLists FetchContent pin 3cf03257...): fetch it explicitly
# like upstream's docker/Dockerfile does, so the build needs no network
# at configure time. There is no Vulkan path upstream (grep of
# CMakeLists.txt finds no Vulkan), so this Runner is rocm-gfx1151 only.
RUN set -eu; \
    if [ -z "$LLAMA_CPP_COMMIT" ]; then \
      LLAMA_CPP_COMMIT="$(sed -n 's/^LLAMA_CPP_COMMIT = "\([0-9a-f]*\)"/\1/p' /src/project-maya/setup.py)"; \
    fi; \
    test -n "$LLAMA_CPP_COMMIT" || { echo "ERROR: could not determine the pinned llama.cpp commit" >&2; exit 1; }; \
    case "$LLAMA_CPP_COMMIT" in \
      *[!0-9a-f]*|?????????????????????????????????????????*) echo "ERROR: invalid LLAMA_CPP_COMMIT: $LLAMA_CPP_COMMIT" >&2; exit 1 ;; \
      *) ;; \
    esac; \
    curl --proto '=https' --proto-redir '=https' --max-time 120 -fsSL -o /tmp/llama.zip \
      "https://github.com/ggml-org/llama.cpp/archive/${LLAMA_CPP_COMMIT}.zip"; \
    unzip -q /tmp/llama.zip -d /tmp; \
    mv "/tmp/llama.cpp-${LLAMA_CPP_COMMIT}" /llama.cpp; \
    rm /tmp/llama.zip; \
    cmake -S /src/project-maya -B /src/project-maya/build -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DMAYA_ENABLE_HIP=ON -DMAYA_ENABLE_CUDA=OFF \
      -DMAYA_PREFILL_MMQ=ON -DMAYA_NATIVE_EXPERTS=ON -DMAYA_BUILD_TESTS=OFF \
      -DCMAKE_HIP_ARCHITECTURES=gfx1151 \
      -DCMAKE_HIP_COMPILER=/opt/strixd/rocm/current/llvm/bin/clang++ \
      -DCMAKE_PREFIX_PATH=/opt/strixd/rocm/current \
      -DMAYA_GGML_DIR=/llama.cpp; \
    cmake --build /src/project-maya/build --target maya maya-ds4 maya-mm3 -j"$(nproc)"; \
    mkdir -p /opt/strixd/runners/project-maya/bin; \
    cp /src/project-maya/build/maya /src/project-maya/build/maya-ds4 \
      /src/project-maya/build/maya-mm3 /opt/strixd/runners/project-maya/bin/; \
    mkdir -p /opt/strixd/runners/project-maya/lib/project-maya/build-hip \
      /opt/strixd/runners/project-maya/lib/project-maya/build; \
    cp /src/project-maya/maya.py /src/project-maya/setup.py /src/project-maya/VERSION \
      /opt/strixd/runners/project-maya/lib/project-maya/; \
    cp -a /src/project-maya/serve /src/project-maya/tools /src/project-maya/data \
      /src/project-maya/third_party /opt/strixd/runners/project-maya/lib/project-maya/; \
    ln -sfn ../../../bin/maya /opt/strixd/runners/project-maya/lib/project-maya/build-hip/maya; \
    ln -sfn ../../../bin/maya-ds4 /opt/strixd/runners/project-maya/lib/project-maya/build-hip/maya-ds4; \
    ln -sfn ../../../bin/maya-mm3 /opt/strixd/runners/project-maya/lib/project-maya/build-hip/maya-mm3; \
    ln -sfn ../../../bin/maya /opt/strixd/runners/project-maya/lib/project-maya/build/maya; \
    ln -sfn ../../../bin/maya-ds4 /opt/strixd/runners/project-maya/lib/project-maya/build/maya-ds4; \
    ln -sfn ../../../bin/maya-mm3 /opt/strixd/runners/project-maya/lib/project-maya/build/maya-mm3; \
    chmod 0755 /opt/strixd/runners/project-maya/bin/maya.sh; \
    test -x /opt/strixd/runners/project-maya/bin/maya.sh; \
    test -f /opt/strixd/runners/project-maya/lib/project-maya/maya.py; \
    test -f /opt/strixd/runners/project-maya/lib/project-maya/serve/server.py; \
    test -f /opt/strixd/runners/project-maya/lib/project-maya/tools/maya_names.py; \
    test -f /opt/strixd/runners/project-maya/lib/project-maya/tools/maya_quants.py; \
    cp /src/project-maya/LICENSE /opt/strixd/runners/project-maya/bin/LICENSE; \
    file_out="$(file /opt/strixd/runners/project-maya/bin/maya)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: maya is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/project-maya/bin/maya 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for maya" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    file_out="$(file /opt/strixd/runners/project-maya/bin/maya-ds4)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: maya-ds4 is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/project-maya/bin/maya-ds4 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for maya-ds4" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    file_out="$(file /opt/strixd/runners/project-maya/bin/maya-mm3)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: maya-mm3 is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/project-maya/bin/maya-mm3 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for maya-mm3" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    timeout 30 /opt/strixd/runners/project-maya/bin/maya --help; \
    timeout 30 /opt/strixd/runners/project-maya/bin/maya-ds4 --version; \
    timeout 30 /opt/strixd/runners/project-maya/bin/maya.sh --help; \
    test ! -e /opt/strixd/runners/project-maya/bin/.venv; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi; \
    rm -rf /src/project-maya /llama.cpp

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/project-maya/bin/maya", "--help"]
