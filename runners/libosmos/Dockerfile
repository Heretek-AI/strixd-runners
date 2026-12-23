ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# build.sh (--configuration is fixed rocm-gfx1151) resolves BASE_IMAGE
# fully to the ROCm nightly base image; Docker cannot select FROM
# conditionally, so this file takes one resolved base image.
ARG UPSTREAM_REF=
ARG UPSTREAM_COMMIT=
ARG RUNNER_VERSION=

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/mrsirg97-rgb/libosmos" \
      org.opencontainers.image.description="libosmos Runner (rocm-gfx1151) for AMD Strix Halo (gfx1151)"

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    AMDGPU_TARGETS=gfx1151 \
    PATH=/opt/strixd/runners/libosmos/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/runners/libosmos/lib:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates file git passwd python3; \
    rm -rf /var/lib/apt/lists/*

# libosmos is a git-submodule build (third_party/libevt): a plain
# clone leaves the submodule empty, so init it explicitly afterwards.
# UPSTREAM_COMMIT (resolved by build.sh via the GitHub API) pins the
# exact commit: changing it invalidates this layer while unchanged
# commits keep the cache. Without it the clone follows the ref/HEAD.
RUN set -eu; \
    if [ -n "$UPSTREAM_COMMIT" ]; then \
      git init /src/libosmos; \
      git -C /src/libosmos remote add origin https://github.com/mrsirg97-rgb/libosmos; \
      git -C /src/libosmos fetch --depth 1 origin "$UPSTREAM_COMMIT"; \
      git -C /src/libosmos checkout FETCH_HEAD; \
    elif [ -n "$UPSTREAM_REF" ]; then \
      git clone --depth 1 --branch "$UPSTREAM_REF" \
        https://github.com/mrsirg97-rgb/libosmos /src/libosmos; \
    else \
      git clone --depth 1 https://github.com/mrsirg97-rgb/libosmos /src/libosmos; \
    fi; \
    git -C /src/libosmos submodule update --init

# Verified upstream build (docs/NOTES.md, R3): the Makefile routes the
# HIP arch through HIP_ARCH (default gfx1151) into --offload-arch and
# the ROCm location through ROCM (default /opt/rocm) into
# ROCM/bin/hipcc and the binary RUNPATH. The prompt's AMDGPU_TARGETS
# is not read by this Makefile, so HIP_ARCH is the load-bearing knob
# (AMDGPU_TARGETS is still exported above for any tool that reads it).
# `make serve` builds the HIP child osmos-serve; `make api` builds the
# host-only frontend osmos-api, which execs the child sitting next to
# it at serving time -- both binaries ship in the Runner. No cmake:
# upstream builds with GNU make + hipcc only.
# Compat demotion (2026-12-23 nightly): current ROCm nightly
# clang deprecates __hip_atomic_load and upstream HIPCC lines
# build with -Werror, so kernels/port.h fails the build.
# Demote only that deprecation to a warning on HIPCC lines
# only (host cc1 does not know HIP warning groups); every
# other -Werror check stays.
RUN set -eu; \
    sed -i '/HIPCC/s/-Werror/-Werror -Wno-error=hip-deprecated-builtins/g' \
      /src/libosmos/Makefile; \
    make -C /src/libosmos -j"$(nproc)" \
      ROCM=/opt/strixd/rocm/current HIP_ARCH=gfx1151 serve api; \
    mkdir -p /opt/strixd/runners/libosmos/bin; \
    cp /src/libosmos/bin/osmos-serve /src/libosmos/bin/osmos-api \
      /opt/strixd/runners/libosmos/bin/; \
    cp /src/libosmos/LICENSE /opt/strixd/runners/libosmos/bin/LICENSE; \
    file_out="$(file /opt/strixd/runners/libosmos/bin/osmos-api)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: osmos-api is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/libosmos/bin/osmos-api 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for osmos-api" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    file_out="$(file /opt/strixd/runners/libosmos/bin/osmos-serve)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: osmos-serve is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/libosmos/bin/osmos-serve 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for osmos-serve" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    timeout 30 /opt/strixd/runners/libosmos/bin/osmos-api --help; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi; \
    rm -rf /src/libosmos

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/libosmos/bin/osmos-api", "--help"]
