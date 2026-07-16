FROM python:3.12.11-slim-bookworm AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.8.3 /uv /uvx /bin/
WORKDIR /workspace
COPY pyproject.toml uv.lock* ./
COPY apps/agent-api/pyproject.toml apps/agent-api/pyproject.toml
COPY apps/agent-worker/pyproject.toml apps/agent-worker/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-workspace
COPY apps/agent-api apps/agent-api
COPY apps/agent-worker apps/agent-worker
RUN uv sync --frozen --no-dev --package tagent-agent-worker --no-editable

FROM python:3.12.11-slim-bookworm AS runtime
ENV PATH=/workspace/.venv/bin:$PATH PYTHONUNBUFFERED=1
RUN groupadd --system tagent && useradd --system --gid tagent --home /nonexistent tagent
WORKDIR /workspace
COPY --from=builder --chown=tagent:tagent /workspace/.venv .venv
USER tagent
CMD ["celery", "-A", "tagent_agent_worker.tasks:celery_app", "worker", "--loglevel=INFO", "--concurrency=2"]
