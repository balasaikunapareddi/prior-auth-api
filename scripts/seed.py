#!/usr/bin/env python3
"""Seed the database with synthetic data. Safe to re-run: it wipes and
re-seeds from scratch.

Usage:
    python scripts/seed.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from prior_auth.database import SessionLocal, engine  # noqa: E402
from prior_auth.models import Base  # noqa: E402
from prior_auth.seed_data import seed  # noqa: E402


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        result = seed(session)
    print(f"Seeded {len(result['practices'])} practices, {len(result['patients'])} patients, "
          f"{len(result['users'])} users.")
    print("Try: curl -H 'Authorization: Bearer office-harbor:provider_office' "
          "http://localhost:8000/requests")


if __name__ == "__main__":
    main()
