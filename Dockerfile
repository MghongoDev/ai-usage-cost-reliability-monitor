FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

# Install deps first for layer caching
COPY pyproject.toml uv.lock README.md .python-version ./
RUN uv sync --locked --no-dev --no-install-project

COPY src/ src/
# The scenarios the simulator injects (#38, ADR-0010).
COPY scenarios.yaml ./
RUN uv sync --locked --no-dev

# The simulator only reads its files, so it needs no root rights (#48).
RUN useradd --system --no-create-home simulator
USER simulator

EXPOSE 8001

# Run from the venv: `uv run` would install the development tools at each start.
CMD [".venv/bin/uvicorn", "monitor.simulator.app:app", "--host", "0.0.0.0", "--port", "8001"]
