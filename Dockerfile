FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir .

COPY src/ ./src/
COPY scripts/ ./scripts/

ENV DATABASE_URL=postgresql+psycopg://prior_auth:prior_auth@db:5432/prior_auth
ENV PYTHONPATH=/app/src

EXPOSE 8000

CMD ["sh", "-c", "python scripts/seed.py && uvicorn prior_auth.main:app --host 0.0.0.0 --port 8000"]
