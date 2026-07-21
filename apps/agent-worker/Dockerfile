FROM python:3.12.11-slim-bookworm AS builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple \
    UV_INDEX_STRATEGY=first-index \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
WORKDIR /workspace
RUN python -m pip install --no-cache-dir uv==0.11.28
COPY pyproject.toml uv.lock ./
COPY apps/agent-api/pyproject.toml apps/agent-api/pyproject.toml
COPY apps/agent-worker/pyproject.toml apps/agent-worker/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-workspace
COPY apps/agent-api apps/agent-api
COPY apps/agent-worker apps/agent-worker
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --package tagent-agent-worker --no-editable

FROM python:3.12.11-slim-bookworm AS runtime
ENV PATH=/workspace/.venv/bin:$PATH PYTHONUNBUFFERED=1
RUN groupadd --system tagent && useradd --system --gid tagent --home /nonexistent tagent
WORKDIR /workspace
COPY --from=builder --chown=tagent:tagent /workspace/.venv .venv
USER tagent
CMD ["celery", "-A", "tagent_agent_worker.tasks:celery_app", "worker", "--loglevel=INFO", "--concurrency=2"]
