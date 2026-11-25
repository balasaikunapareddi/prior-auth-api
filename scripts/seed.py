#!/usr/bin/env python3
"""Seed the database with synthetic data.

Safe to re-run: rows are inserted only when absent, and nothing else
in the database is touched. Run it once after the first boot (the API
logs a warning and ``/ready`` answers 503 until the seed users exist).

A full reset is available, but it deletes everything — including the
audit trail — so it needs both a flag and an environment confirmation:

    PRIOR_AUTH_ALLOW_WIPE=1 python scripts/seed.py --wipe

Usage:
    python scripts/seed.py [--wipe]
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from prior_auth.database import SessionLocal, engine  # noqa: E402
from prior_auth.models import Base  # noqa: E402
from prior_auth.seed_data import seed  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wipe",
        action="store_true",
        help="Delete ALL rows first (including the audit trail), then re-seed. "
        "Requires PRIOR_AUTH_ALLOW_WIPE=1.",
    )
    args = parser.parse_args()
    wipe = args.wipe
    if wipe and os.environ.get("PRIOR_AUTH_ALLOW_WIPE") != "1":
        print(
            "Refusing to wipe: --wipe deletes every row, including the audit "
            "trail. Set PRIOR_AUTH_ALLOW_WIPE=1 to confirm."
        )
        raise SystemExit(2)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        result = seed(session, wipe=wipe)
    print(f"Seeded {len(result['practices'])} practices, {len(result['patients'])} patients, "
          f"{len(result['users'])} users.")
    print("Try: curl -H 'Authorization: Bearer office-harbor:provider_office' "
          "http://localhost:8000/requests")


if __name__ == "__main__":
    main()
