# syntax=docker/dockerfile:1
# Multi-stage build for the Task API sample service.
# The service is Python standard library only, so the runtime image carries
# no pip installs at all: small surface, fast pulls, nothing to break.

# ---- build stage: byte-compile the source so syntax errors fail the build
FROM python:3.12-slim AS build
WORKDIR /build
COPY app/ ./app/
RUN python -m compileall -q app

# ---- runtime stage
FROM python:3.12-slim AS runtime

# Non-root user with a fixed UID. The Kubernetes securityContext pins the
# same UID (10001), so file ownership and the pod spec agree.
RUN groupadd --gid 10001 appgroup \
 && useradd --uid 10001 --gid appgroup --no-create-home --shell /usr/sbin/nologin appuser

WORKDIR /srv
COPY --from=build --chown=appuser:appgroup /build/app ./app

ENV PORT=8080 \
    APP_NAME=task-api \
    APP_ENV=production \
    LOG_LEVEL=info \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 10001:10001
EXPOSE 8080

# Healthcheck hits the same route the Kubernetes liveness probe uses.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=2)"

CMD ["python", "-m", "app.server"]
