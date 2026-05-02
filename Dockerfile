FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PATH=/root/.local/bin:/usr/local/.venv/bin:$PATH
ENV UV_PROJECT_ENVIRONMENT=/usr/local/.venv

WORKDIR /app

# System deps for psycopg
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates gnupg git build-essential libpq-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Install uv
RUN curl -LsSf https://astral.sh/uv/install.sh | sh

# Prepare app deps with layer caching
COPY pyproject.toml ./pyproject.toml
COPY uv.lock ./uv.lock
RUN [ -f README.md ] || touch README.md
ENV UV_LINK_MODE=copy
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=cache,target=/root/.cache/pip \
    uv sync --frozen

# Copy application code
COPY . .
RUN python manage.py collectstatic --noinput
