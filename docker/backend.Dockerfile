# syntax=docker/dockerfile:1
# Backend: FastAPI + LangGraph agents

# ---- Build stage: install locked dependencies into a virtualenv ----
FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11.25 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Dependencies first, so this layer is cached until pyproject.toml/uv.lock change.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-default-groups --no-install-project

COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-default-groups --no-editable

# ---- Runtime stage: no build tools, no uv, non-root ----
FROM python:3.12-slim

RUN useradd --create-home --uid 10001 app

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
# Example data stays root-owned: the app opens it read-only.
COPY data/example_db/ ./data/example_db/
COPY data/example_file/ ./data/example_file/
RUN mkdir -p data/uploaded_files logs && chown app:app data/uploaded_files logs

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "ai_data_analysis_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
