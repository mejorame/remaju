FROM ghcr.io/astral-sh/uv:0.9.28 AS uv
FROM python:3.14-slim
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app
COPY src/solver/pyproject.toml src/solver/uv.lock ./src/solver/
RUN cd src/solver && uv sync --locked
COPY src/collector/utils ./src/collector/utils
COPY src/solver ./src/solver
ENV PATH="/app/src/solver/.venv/bin:$PATH"
ENV PYTHONPATH="/app/src/solver:/app/src/collector"
RUN cd /app/src/solver && uv run --no-sync playwright install --with-deps chromium
WORKDIR /app/src/solver
ENTRYPOINT ["python", "solver.py"]
