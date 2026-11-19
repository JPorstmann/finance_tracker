FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-dev --python 3.14

COPY app.py ./
COPY alembic.ini ./
COPY migrations ./migrations
# Only include public example config; the active config is mounted at runtime.
COPY config/accounts.example.yaml ./config/accounts.example.yaml
COPY assets ./assets

EXPOSE 8501

CMD ["sh", "-c", "uv run --no-sync --python 3.14 alembic upgrade head && exec uv run --no-sync --python 3.14 streamlit run app.py --server.address=0.0.0.0 --server.port=8501 --server.headless=true"]
