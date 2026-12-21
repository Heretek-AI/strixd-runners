ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# build.sh (--configuration is fixed rocm-gfx1151) resolves BASE_IMAGE
# fully to the ROCm nightly base image; Docker cannot select FROM
# conditionally, so this file takes one resolved base image.
ARG UPSTREAM_REF=
ARG UPSTREAM_COMMIT=
ARG RUNNER_VERSION=
ARG RUST_TOOLCHAIN=
ARG BUILD_JOBS=1

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/jaedync/crucible-strix-halo" \
      org.opencontainers.image.description="crucible-strix-halo Runner (rocm-gfx1151) for AMD Strix Halo (gfx1151)"

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    AMDGPU_TARGETS=gfx1151 \
    PATH=/opt/strixd/runners/crucible-strix-halo/bin:/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/runners/crucible-strix-halo/lib/crucible:/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      build-essential ca-certificates cmake curl file git ninja-build passwd pkg-config python3; \
    rm -rf /var/lib/apt/lists/*

# crucible-strix-halo is a CMake (C++/HIP plugins) + Rust workspace
# build with no git submodules (.gitmodules absent upstream; the
# recorded third_party/ tree is committed in-tree). UPSTREAM_COMMIT
# (resolved by build.sh via the GitHub API) pins the exact commit:
# changing it invalidates this layer while unchanged commits keep
# the cache. Without it the clone follows the ref/HEAD.
RUN set -eu; \
    if [ -n "$UPSTREAM_COMMIT" ]; then \
      git init /src/crucible-strix-halo; \
      git -C /src/crucible-strix-halo remote add origin https://github.com/jaedync/crucible-strix-halo; \
      git -C /src/crucible-strix-halo fetch --depth 1 origin "$UPSTREAM_COMMIT"; \
      git -C /src/crucible-strix-halo checkout FETCH_HEAD; \
    elif [ -n "$UPSTREAM_REF" ]; then \
      git clone --depth 1 --branch "$UPSTREAM_REF" \
        https://github.com/jaedync/crucible-strix-halo /src/crucible-strix-halo; \
    else \
      git clone --depth 1 https://github.com/jaedync/crucible-strix-halo /src/crucible-strix-halo; \
    fi

# Verified upstream build (docs/NOTES.md, R5): the CMake character is
# GPU_ARCH/ROCM_PATH (CMakeLists.txt:12-14), not AMDGPU_TARGETS
# (unread upstream; still exported above for any tool that reads
# it), with HIPCC defaulting to $ROCM_PATH/bin/hipcc. Upstream's own
# Dockerfile builds two CMake configurations (Qwen4 geometry ON in
# build/qwen4 for libcrucible_qwen4.so; OFF in build/flashnext for
# the flashnext/glm5next/inkling2/deepseekv41/nemochonk plugins)
# with CRUCIBLE_EMBED_RPATH=OFF, then builds the Rust crucible
# binary (cargo --release -p crucible-server --bin crucible) with
# CRUCIBLE_STATIC_CODECS=1: the image codec libraries (libjpeg/
# zlib/libwebp) link statically (crucible-server build.rs), so no
# codec runtime packages are needed. The Rust workspace declares
# rust-version = "1.91" (rust/Cargo.toml) and ships no
# rust-toolchain file, so the rustup channel falls back to that
# version when no rust-toolchain*.toml is present. Install rustup
# with the pinned-channel pattern from runners/gufo (verified
# SHA-256 before execution; minimal profile).
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      libjpeg-turbo8-dev libsharpyuv-dev libwebp-dev zlib1g-dev; \
    rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    if [ -z "$RUST_TOOLCHAIN" ]; then \
      if [ -f /src/crucible-strix-halo/rust-toolchain.toml ]; then \
        RUST_TOOLCHAIN="$(sed -n 's/^channel = "\(.*\)"/\1/p' /src/crucible-strix-halo/rust-toolchain.toml)"; \
      elif [ -f /src/crucible-strix-halo/rust-toolchain ]; then \
        RUST_TOOLCHAIN="$(head -n 1 /src/crucible-strix-halo/rust-toolchain)"; \
      else \
        RUST_TOOLCHAIN="$(sed -n 's/^rust-version = "\(.*\)"/\1/p' /src/crucible-strix-halo/rust/Cargo.toml | head -n 1)"; \
      fi; \
    fi; \
    test -n "$RUST_TOOLCHAIN" || { echo "ERROR: could not determine the Rust toolchain channel" >&2; exit 1; }; \
    case "$RUST_TOOLCHAIN" in \
      *[!A-Za-z0-9._-]*|*..*) \
        echo "ERROR: invalid RUST_TOOLCHAIN: $RUST_TOOLCHAIN" >&2; exit 1 ;; \
      *) ;; \
    esac; \
    curl --proto '=https' --proto-redir '=https' --tlsv1.2 --max-time 120 -fsSL \
      https://sh.rustup.rs -o /tmp/rustup-init.sh; \
    printf '%s  %s\n' "ebecdaf415e016c8f33721c5f8fddcd6bfb50e35a571113ff581baa9de4283a1" "/tmp/rustup-init.sh" | sha256sum -c -; \
    sh /tmp/rustup-init.sh -y --no-modify-path --profile minimal --default-toolchain "$RUST_TOOLCHAIN"; \
    rm -f /tmp/rustup-init.sh; \
    rm -rf "$HOME/.cargo/registry"

# Build the six HIP plugins and the Rust binary from the pinned
# source. BUILD_JOBS defaults to 1 (upstream Dockerfile: each HIP
# compile needs several GB of RAM); raise it only on larger hosts.
RUN set -eu; \
    export PATH="$HOME/.cargo/bin:$PATH"; \
    cmake -S /src/crucible-strix-halo -B /src/crucible-strix-halo/build/qwen4 -G Ninja \
      -DGPU_ARCH=gfx1151 -DROCM_PATH=/opt/strixd/rocm/current \
      -DQWEN4_MODEL_TARGET=ON -DCRUCIBLE_EMBED_RPATH=OFF \
      && ninja -C /src/crucible-strix-halo/build/qwen4 -j "${BUILD_JOBS}" crucible_plugin \
      && cmake -S /src/crucible-strix-halo -B /src/crucible-strix-halo/build/flashnext -G Ninja \
      -DGPU_ARCH=gfx1151 -DROCM_PATH=/opt/strixd/rocm/current \
      -DQWEN4_MODEL_TARGET=OFF -DCRUCIBLE_EMBED_RPATH=OFF \
      && ninja -C /src/crucible-strix-halo/build/flashnext -j "${BUILD_JOBS}" crucible_plugin \
        crucible_plugin_glm5next crucible_plugin_inkling2 \
        crucible_plugin_deepseekv41 crucible_plugin_nemochonk \
      && CRUCIBLE_STATIC_CODECS=1 cargo build --locked --manifest-path /src/crucible-strix-halo/rust/Cargo.toml \
        --release -p crucible-server --bin crucible \
      && mkdir -p /opt/strixd/runners/crucible-strix-halo/bin \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible \
      && cp /src/crucible-strix-halo/build/qwen4/lib/libcrucible_qwen4.so \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_qwen4.so \
      && cp /src/crucible-strix-halo/build/flashnext/lib/libcrucible_flashnext.so \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_flashnext.so \
      && cp /src/crucible-strix-halo/build/flashnext/lib/libcrucible_glm5next.so \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_glm5next.so \
      && cp /src/crucible-strix-halo/build/flashnext/lib/libcrucible_inkling2.so \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_inkling2.so \
      && cp /src/crucible-strix-halo/build/flashnext/lib/libcrucible_deepseekv41.so \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_deepseekv41.so \
      && cp /src/crucible-strix-halo/build/flashnext/lib/libcrucible_nemochonk.so \
        /opt/strixd/runners/crucible-strix-halo/lib/crucible/libcrucible_nemochonk.so \
      && cp /src/crucible-strix-halo/rust/target/release/crucible \
        /opt/strixd/runners/crucible-strix-halo/bin/crucible \
      && cp /src/crucible-strix-halo/LICENSE \
        /opt/strixd/runners/crucible-strix-halo/bin/LICENSE; \
    test -x /opt/strixd/runners/crucible-strix-halo/bin/crucible || { echo "ERROR: crucible binary missing after build" >&2; exit 1; }; \
    for plugin in libcrucible_qwen4.so libcrucible_flashnext.so \
        libcrucible_glm5next.so libcrucible_inkling2.so \
        libcrucible_deepseekv41.so libcrucible_nemochonk.so; do \
      if [ ! -f "/opt/strixd/runners/crucible-strix-halo/lib/crucible/$plugin" ]; then \
        echo "ERROR: $plugin missing from build tree" >&2; exit 1; \
      fi; \
    done; \
    file_out="$(file /opt/strixd/runners/crucible-strix-halo/bin/crucible)"; \
    printf '%s\n' "$file_out"; \
    case "$file_out" in \
      *ELF*) ;; \
      *) echo "ERROR: crucible is not an ELF executable" >&2; exit 1 ;; \
    esac; \
    if ! ldd_out="$(ldd /opt/strixd/runners/crucible-strix-halo/bin/crucible 2>&1)"; then \
      case "$ldd_out" in \
        *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
        *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for crucible" >&2; exit 1 ;; \
      esac; \
    else \
      printf '%s\n' "$ldd_out"; \
      case "$ldd_out" in \
        *"not found"*) echo "ERROR: ldd reports missing libraries" >&2; exit 1 ;; \
        *) ;; \
      esac; \
    fi; \
    for plugin in libcrucible_qwen4.so libcrucible_flashnext.so \
        libcrucible_glm5next.so libcrucible_inkling2.so \
        libcrucible_deepseekv41.so libcrucible_nemochonk.so; do \
      plugin_path="/opt/strixd/runners/crucible-strix-halo/lib/crucible/$plugin"; \
      file_out="$(file "$plugin_path")"; \
      printf '%s\n' "$file_out"; \
      case "$file_out" in \
        *ELF*) ;; \
        *) echo "ERROR: $plugin is not an ELF module" >&2; exit 1 ;; \
      esac; \
      if ! ldd_out="$(ldd "$plugin_path" 2>&1)"; then \
        case "$ldd_out" in \
          *"not a dynamic executable"*) printf '%s\n' "$ldd_out" ;; \
          *) printf '%s\n' "$ldd_out"; echo "ERROR: ldd failed for $plugin" >&2; exit 1 ;; \
        esac; \
      else \
        case "$ldd_out" in \
          *"not found"*) echo "ERROR: ldd reports missing libraries for $plugin" >&2; exit 1 ;; \
          *) ;; \
        esac; \
      fi; \
    done; \
    timeout 30 /opt/strixd/runners/crucible-strix-halo/bin/crucible --help; \
    timeout 30 /opt/strixd/runners/crucible-strix-halo/bin/crucible --version; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi; \
    rm -rf /src/crucible-strix-halo "$HOME/.rustup" "$HOME/.cargo"

# Run the Runner as a non-root system user (a supervisor may override
# with its own --user / group mapping for GPU device access).
USER strixd

CMD ["/opt/strixd/runners/crucible-strix-halo/bin/crucible", "--help"]
