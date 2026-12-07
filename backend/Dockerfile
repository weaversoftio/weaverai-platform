# Pinned by digest for reproducible builds (python:3.11-slim as of 2026-06)
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

WORKDIR /app

# helm/kubectl run as non-root (USER 1000); give them a writable HOME
ENV HOME=/app

# Pinned tool versions + checksums (kubectl matches cluster k8s v1.31)
ARG KUBECTL_VERSION=v1.31.14
ARG KUBECTL_SHA256=8791ec7c8966b61420d55103a5fb948de9f0ca3d7306d789734975ad9704bdb0
ARG HELM_VERSION=v3.21.1
ARG HELM_SHA256=a349c62d6ab2d5d11f044fc0d3afa6deed7d27cc7d5c351f536b169d9fc2cc1a
ARG TRIVY_VERSION=0.75.0
ARG TRIVY_SHA256=c6e65abddb348e25f10549df887045629cf28cc72453cd1c63acb717316b3f3f

# curl needed at build time to fetch pinned tools; skopeo used at runtime by registry_push
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates skopeo \
    && rm -rf /var/lib/apt/lists/*

# Install kubectl (pinned + checksum-verified)
RUN curl -fsSLO "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
    && echo "${KUBECTL_SHA256}  kubectl" | sha256sum -c - \
    && install -m 0755 kubectl /usr/local/bin/kubectl \
    && rm -f kubectl

# Install Helm (pinned tarball + checksum-verified; no curl|bash from main)
RUN curl -fsSLO "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz" \
    && echo "${HELM_SHA256}  helm-${HELM_VERSION}-linux-amd64.tar.gz" | sha256sum -c - \
    && tar -xzf "helm-${HELM_VERSION}-linux-amd64.tar.gz" \
    && install -m 0755 linux-amd64/helm /usr/local/bin/helm \
    && rm -rf "helm-${HELM_VERSION}-linux-amd64.tar.gz" linux-amd64

# Install trivy (pinned tarball + checksum-verified) -- used by the SBOM Security Center
# (/api/sbom) to generate CycloneDX SBOMs for registry images. Only the binary is kept.
RUN curl -fsSLO "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" \
    && echo "${TRIVY_SHA256}  trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" | sha256sum -c - \
    && mkdir trivy-extract \
    && tar -xzf "trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" -C trivy-extract trivy \
    && install -m 0755 trivy-extract/trivy /usr/local/bin/trivy \
    && rm -rf "trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" trivy-extract

# Build context is the REPO ROOT (not backend/), e.g.:
#   docker build -f backend/Dockerfile -t <tag> .
# Needed because requirements.txt installs the local `mcp/` package
# (`-e ../mcp`, resolved relative to WORKDIR /app) as an editable dependency
# for the Platform Assistant's in-process tool-catalog reuse — an editable
# install keeps referencing that source directory at import time, not just
# at install time, so it must be copied into the image at a matching path
# (/mcp, sibling of /app), not just present during the pip install step.
COPY backend/requirements.txt .
COPY mcp/ /mcp/
# Python deps install from prebuilt wheels (slim has no compiler) — no gcc in image
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY backend/ .

# Ensure the non-root user (uid 1000) owns the app and data dirs.
# Needed for generating component logos, updating values.yaml, and the SQLite DB.
RUN mkdir -p /app/data && chown -R 1000:1000 /app

# Create data directory for database and externalized app catalog (AppsBundle target)
ENV WEAVERAI_CATALOG_ROOT=/app/data/weaverai-catalog
RUN mkdir -p /app/data /app/data/weaverai-catalog && chown -R 1000:1000 /app/data

# Drop to non-root; root is never the default user
USER 1000

# Expose port
EXPOSE 9000

# Default (dev) command — hot reload. Production overrides via Helm backend.command
# (uvicorn ... --workers 4, no --reload). See backend/deploy/values.yaml.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "9000", "--reload", "--timeout-graceful-shutdown", "2"]
