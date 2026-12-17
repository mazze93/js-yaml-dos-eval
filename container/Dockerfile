# syntax=docker/dockerfile:1.7
#
# Runner image for the js-yaml-dos-eval Inspect task.
#
# Follows the posture of mazze93/secure-container-template: a non-root USER, no extra tools, and
# CI checks that the built image really runs as non-root. Built from the repo root:
#
#   docker build -f container/Dockerfile -t js-yaml-dos-eval:local .
#
# What runs where:
#   - Everything is installed at build time, as root, from the lockfiles (harness/package-lock.json
#     and uv.lock). The code, the harness and both installs end up owned by root and read-only to
#     the eval user, so the process that parses model-written YAML cannot change the scorer.
#   - At run time the eval user (uid 10001) can write only to /out (mounted by the caller), its
#     home and /tmp. scripts/register-runs.zsh reads REGISTER_* from the environment set below.

# uv is copied in as a static binary from its official image, pinned to a release.
FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM node:26-bookworm-slim

# ---- OS packages: Python for the eval, zsh for the run script, CA certificates for model APIs ----
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 zsh ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/

# ---- Non-root user (same uid/gid as the template) ----
RUN groupadd --gid 10001 evaluser \
 && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin evaluser

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON=/usr/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_CACHE_DIR=/tmp/uv-cache

WORKDIR /eval

# ---- Installs first (cached layers), then the code ----
COPY harness/package.json harness/package-lock.json harness/
RUN cd harness && npm ci --no-audit --no-fund

COPY pyproject.toml uv.lock ./
COPY js_yaml_dos_eval/ js_yaml_dos_eval/
RUN uv sync --locked --extra test --extra anthropic

COPY . .
RUN rm -rf /tmp/uv-cache

# ---- Run-time settings ----
# UV_NO_SYNC: `uv run` uses the baked environment and never touches the network to install.
# REGISTER_PREINSTALLED: register-runs.zsh skips `npm ci` and `uv sync`.
# REGISTER_OUT / REGISTER_SUMMARY_DIR: all writes go to the /out mount.
# JSY_TEST_LOG_DIR: the pipeline tests write their scratch logs to /tmp, not the read-only code.
ENV PATH=/eval/.venv/bin:$PATH \
    UV_NO_SYNC=1 \
    REGISTER_PREINSTALLED=1 \
    REGISTER_OUT=/out/register \
    REGISTER_SUMMARY_DIR=/out/results \
    JSY_TEST_LOG_DIR=/tmp/jsy-test-logs \
    INSPECT_DISPLAY=plain

USER evaluser

# Default: prove the image works (harness self-test) without calling any model.
CMD ["zsh", "-c", "cd harness && node test.js"]
