"""A tiny injectable clock.

Every date rule in the service ("is this date of service in the past?",
"is it more than a year out?") is answered from this clock instead of
calling ``datetime.now()`` directly. That keeps the rules deterministic in
tests: a test pins the clock and the answers stop depending on the day the
suite happens to run.

The clock is process-global and defaults to real time. ``set_fixed_now``
is test-only; production code never calls it.
"""

from datetime import datetime, timezone

_fixed_now: datetime | None = None


def now_utc() -> datetime:
    """Current time, timezone-aware UTC."""
    if _fixed_now is not None:
        return _fixed_now
    return datetime.now(timezone.utc)


def set_fixed_now(when: datetime) -> None:
    """Pin the clock (tests only). ``when`` must be timezone-aware."""
    global _fixed_now
    if when.tzinfo is None:
        raise ValueError("fixed now must be timezone-aware")
    _fixed_now = when


def clear_fixed_now() -> None:
    global _fixed_now
    _fixed_now = None
