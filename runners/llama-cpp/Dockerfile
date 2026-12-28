# syntax=docker/dockerfile:1
ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# Pinned prebuilt llama.cpp archives (issue #245): no source compile and
# no ROCm base layer. fetch_release.py verifies release.json pins before
# unpacking. Build context is the repository root (see build.sh).
ARG CONFIGURATION=rocm-gfx1151
ARG RUNNER_VERSION=

LABEL org.opencontainers.image.version="${RUNNER_VERSION}" \
      org.opencontainers.image.source="https://github.com/lemonade-sdk/llamacpp-rocm" \
      org.opencontainers.image.description="llama.cpp Runner (${CONFIGURATION}) for AMD Strix Halo (gfx1151) from pinned prebuilt upstream archives"

ENV DEBIAN_FRONTEND=noninteractive \
    PATH=/opt/strixd/runners/llama-cpp/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/runners/llama-cpp/bin

COPY runners/llama-cpp/release.json runners/llama-cpp/fetch_release.py /tmp/llama-cpp/
COPY runners/llama-cpp/PROVENANCE.md THIRD_PARTY_NOTICES.md /opt/strixd/runners/llama-cpp/share/licenses/llama-cpp/
COPY licenses/ /opt/strixd/runners/llama-cpp/share/licenses/llama-cpp/licenses/

RUN set -eu; \
    case "$CONFIGURATION" in \
      rocm-gfx1151) runtime_pkgs="libc6 libgcc-s1 libstdc++6" ;; \
      vulkan) runtime_pkgs="libc6 libgcc-s1 libstdc++6 libgomp1 libssl3t64 libzstd1 zlib1g libvulkan1" ;; \
      *) echo "ERROR: unknown CONFIGURATION=$CONFIGURATION (expected rocm-gfx1151 or vulkan)" >&2; exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl file passwd python3 $runtime_pkgs; \
    rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    python3 /tmp/llama-cpp/fetch_release.py --configuration "$CONFIGURATION" \
      --release /tmp/llama-cpp/release.json --out /opt/strixd/runners/llama-cpp/bin; \
    rm -rf /tmp/llama-cpp; \
    bin=/opt/strixd/runners/llama-cpp/bin; \
    share=/opt/strixd/runners/llama-cpp/share/licenses/llama-cpp; \
    test -x "$bin/llama-server"; test -x "$bin/llama-cli"; test -f "$bin/LICENSE"; \
    for f in PROVENANCE.md THIRD_PARTY_NOTICES.md licenses/llama.cpp-MIT.txt licenses/llamacpp-rocm-MIT.txt; do \
      test -f "$share/$f" || { echo "ERROR: missing attribution file $f" >&2; exit 1; }; \
    done; \
    for b in llama-server llama-cli; do \
      file_out="$(file "$bin/$b")"; printf '%s\n' "$file_out"; \
      case "$file_out" in *ELF*) ;; *) echo "ERROR: $b is not an ELF executable" >&2; exit 1 ;; esac; \
      ldd_out="$(ldd "$bin/$b" 2>&1 || true)"; \
      case "$ldd_out" in \
        *"not found"*) \
          echo "ERROR: ldd reports missing libraries for $b" >&2; \
          printf '%s\n' "$ldd_out" >&2; \
          exit 1 ;; \
        *) ;; \
      esac; \
      "$bin/$b" --version; \
    done; \
    getent group strixd >/dev/null || groupadd --system strixd; \
    getent passwd strixd >/dev/null || useradd --system --no-create-home -g strixd -s /usr/sbin/nologin strixd; \
    if getent group render >/dev/null; then usermod -aG render strixd; fi; \
    if getent group video >/dev/null; then usermod -aG video strixd; fi

USER strixd

CMD ["/opt/strixd/runners/llama-cpp/bin/llama-server", "--version"]
