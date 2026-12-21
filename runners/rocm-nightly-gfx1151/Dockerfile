ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

ARG ROCM_TARBALL_URL
ARG ROCM_VERSION

ENV DEBIAN_FRONTEND=noninteractive \
    ROCM_PATH=/opt/strixd/rocm/current \
    PATH=/opt/strixd/rocm/current/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LD_LIBRARY_PATH=/opt/strixd/rocm/current/lib:/opt/strixd/rocm/current/lib64

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl libdrm2 libdrm-amdgpu1 libnuma1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p "/opt/strixd/rocm/${ROCM_VERSION}" \
    && curl --proto '=https' --proto-redir '=https' -fsSL "${ROCM_TARBALL_URL}" | tar -xz -C "/opt/strixd/rocm/${ROCM_VERSION}" --strip-components=1 \
    && ln -sfn "/opt/strixd/rocm/${ROCM_VERSION}" /opt/strixd/rocm/current
