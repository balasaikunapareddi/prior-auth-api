FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir .

COPY src/ ./src/
COPY scripts/ ./scripts/

# DATABASE_URL comes from docker-compose (or the environment). It is
# deliberately NOT baked into the image.
ENV PYTHONPATH=/app/src

EXPOSE 8000

# NOTE: seeding is a separate, one-off step — never part of container
# start. A start command that re-seeded would risk wiping live data.
#   docker compose run --rm api python scripts/seed.py
CMD ["uvicorn", "prior_auth.main:app", "--host", "0.0.0.0", "--port", "8000"]
