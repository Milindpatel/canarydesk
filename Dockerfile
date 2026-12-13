# syntax=docker/dockerfile:1
# BASE_IMAGE is overridable so the same file builds from a registry mirror.
ARG BASE_IMAGE=python:3.13-slim
FROM ${BASE_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8080
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --create-home --uid 10001 canarydesk
# Content and prompts ship inside the image, so an image tag pins code, help center and prompts.
COPY helpcenter ./helpcenter
COPY prompts ./prompts
COPY evals ./evals
USER canarydesk

# Set at build time so /version can say which commit is running.
ARG GIT_SHA=dev
ENV CANARYDESK_IMAGE=${GIT_SHA}

EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ['PORT'])" || exit 1
# Cloud Run sets PORT; the default above covers docker run.
CMD ["sh", "-c", "exec uvicorn canarydesk.api:create_app --factory --host 0.0.0.0 --port ${PORT}"]
