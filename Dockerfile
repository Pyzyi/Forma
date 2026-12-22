# syntax=docker/dockerfile:1.7
#
# Forma – self-hosted health & training dashboard.
# Multi-stage build: the final image contains only the Python runtime, the
# pinned (hash-verified) dependencies, the application code and the compiled
# frontend. No compilers, no package caches, no Node.js.

# Base images are pinned by digest directly in each FROM line, so Dependabot
# can propose updates (it does not rewrite ARG-based FROM references).

# ---------------------------------------------------------------- frontend
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
# Optional: behind a TLS-inspecting proxy pass its CA as a build secret
#   docker build --secret id=build_ca,src=/path/ca.crt ...
# It is mounted for this step only and never ends up in an image layer.
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi; \
    npm ci --ignore-scripts --no-audit --no-fund --no-update-notifier
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------- python deps
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN python -m venv /opt/venv
COPY backend/requirements.lock /tmp/requirements.lock
# --require-hashes: every wheel must match the hash recorded in the lock file.
# A failed install must fail the build; only the clean-up may be skipped.
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    /opt/venv/bin/pip install --require-hashes --only-binary=:all: -r /tmp/requirements.lock \
 && { /opt/venv/bin/pip uninstall -y pip setuptools wheel 2>/dev/null || true; }

# ---------------------------------------------------------------- runtime
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS runtime

LABEL org.opencontainers.image.title="Forma" \
      org.opencontainers.image.description="Self-hosted health and training dashboard for Garmin and Hevy with an optional Mistral coach" \
      org.opencontainers.image.source="https://github.com/Pyzyi/Forma" \
      org.opencontainers.image.licenses="MIT"

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=random \
    MALLOC_ARENA_MAX=2 \
    TZ=Europe/Berlin \
    FORMA_DATA_DIR=/data \
    FORMA_KEY_FILE=/keys/master.key \
    FORMA_STATIC_DIR=/app/static \
    FORMA_HOST=0.0.0.0 \
    FORMA_PORT=8080

# Unprivileged, fixed IDs so volume permissions are predictable. The base
# image's pip is removed: nothing is installed at runtime.
RUN rm -rf /usr/local/lib/python3.13/site-packages/pip* /usr/local/lib/python3.13/ensurepip /usr/local/bin/pip* \
 && groupadd --system --gid 10001 forma \
 && useradd --system --uid 10001 --gid forma --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin forma \
 && mkdir -p /data /keys \
 && chown forma:forma /data /keys \
 && chmod 0700 /data /keys

COPY --from=deps /opt/venv /opt/venv
WORKDIR /app
COPY --chown=root:root backend/app ./app
COPY --from=frontend --chown=root:root /src/dist ./static
COPY --chown=root:root LICENSE THIRD_PARTY_NOTICES.md ./
# Pre-compile bytecode: the container runs with a read-only root filesystem.
RUN python -m compileall -q /app/app /opt/venv/lib \
 && find /app -type d -exec chmod 0755 {} + \
 && find /app -type f -exec chmod 0644 {} +

USER forma:forma
VOLUME ["/data", "/keys"]
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"]

CMD ["python", "-m", "app"]
