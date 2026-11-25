"""Application configuration.

DATABASE_URL defaults to a local SQLite file so the API runs with zero
setup. docker-compose overrides it with PostgreSQL, which is the real
database for this service. The models are written against SQLAlchemy 2.0
and run unchanged on both.
"""

import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./prior_auth.db")
