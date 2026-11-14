# syntax=docker/dockerfile:1.7
#
# One image, two processes:
#   Next.js UI      0.0.0.0:3000    the only published port; it also proxies /api/* to the backend
#   FastAPI backend 127.0.0.1:8000  not reachable from outside the container
#
# Multi-stage, ordered so a rebuild reuses everything above the first changed layer:
#   web-deps   node_modules   rebuilt only when package.json / pnpm-lock.yaml change
#   web-build  next build     rebuilt when frontend source changes
#   api-deps   Python venv    rebuilt only when requirements.lock changes
#   runtime    the image      slim Python base + the node binary + the three results above
# The cache mounts keep the pnpm store, the Next.js build cache and the pip cache between local builds;
# in CI the layers themselves are cached (see .github/workflows).

ARG NODE_VERSION=22
ARG PYTHON_VERSION=3.12
ARG PNPM_VERSION=10.28.2

# ---------------------------------------------------------------- frontend: dependencies
FROM node:${NODE_VERSION}-bookworm-slim AS web-deps
ARG PNPM_VERSION
ENV NEXT_TELEMETRY_DISABLED=1 CI=1
RUN npm install -g pnpm@${PNPM_VERSION} && pnpm config set store-dir /pnpm/store
WORKDIR /web
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store \
    pnpm install --frozen-lockfile

# ---------------------------------------------------------------- frontend: build
FROM web-deps AS web-build
# The /api proxy target is fixed at build time: the backend in this same container.
ENV BACKEND_URL=http://127.0.0.1:8000 NEXT_OUTPUT=standalone
COPY frontend/ ./
RUN --mount=type=cache,id=next-cache,target=/web/.next/cache \
    pnpm build

# ---------------------------------------------------------------- backend: dependencies
FROM python:${PYTHON_VERSION}-slim-bookworm AS api-deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY backend/requirements.lock /tmp/requirements.lock
RUN --mount=type=cache,id=pip-cache,target=/root/.cache/pip \
    /opt/venv/bin/pip install -r /tmp/requirements.lock

# ---------------------------------------------------------------- node binary for the runtime image
FROM node:${NODE_VERSION}-bookworm-slim AS node-runtime

# ---------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
ARG APP_VERSION=dev
ARG VCS_REF=unknown
LABEL org.opencontainers.image.title="Zain support pipeline" \
      org.opencontainers.image.description="Support-ticket triage for an Iraqi mobile wallet: Next.js UI and FastAPI backend in one container" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}"

# tini: forwards signals to both processes and reaps zombies. The app runs as an unprivileged user.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --home-dir /app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data /app \
    && chown app:app /data /app

COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=api-deps /opt/venv /opt/venv
COPY --chown=app:app backend/app /app/backend/app
COPY --from=web-build --chown=app:app /web/.next/standalone /app/web
COPY --from=web-build --chown=app:app /web/.next/static /app/web/.next/static
COPY --from=web-build --chown=app:app /web/public /app/web/public
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/zsp-entrypoint

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    APP_ENV=production \
    APP_VERSION=${APP_VERSION} \
    JWT_SECRET_FILE=/data/jwt_secret \
    DATA_DIR=/data/dataset

USER app
WORKDIR /app
# /data: the generated JWT secret, the downloaded test split, and the SQLite file when no PostgreSQL is set.
VOLUME ["/data"]
EXPOSE 3000

# Through the UI port, so it proves the whole chain: Next.js -> proxy -> FastAPI -> database.
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --start-interval=3s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||3000)+'/api/health').then(r=>r.json()).then(b=>process.exit(b.status==='ok'?0:1)).catch(()=>process.exit(1))"

ENTRYPOINT ["tini", "--", "zsp-entrypoint"]
