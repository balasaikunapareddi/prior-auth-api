"""Time-ordered IDs (ULIDs).

A plain UUID is random, so ordering rows by ``(created_at, id)`` is
meaningless when several rows share a timestamp — and under the pinned
test clock, they always do. A ULID sorts lexicographically in creation
order, which makes ``ORDER BY created_at, id`` deterministic on both
Postgres and SQLite. That is what keeps the audit trail in the order
things actually happened.
"""

import os
import threading
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

_lock = threading.Lock()
_last_ms = 0
_last_rand = 0


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_ulid() -> str:
    """A 26-character ULID, monotonic within a millisecond."""
    global _last_ms, _last_rand
    with _lock:
        ms = int(time.time() * 1000)
        if ms == _last_ms:
            _last_rand = (_last_rand + 1) & ((1 << 80) - 1)
        else:
            _last_ms = ms
            _last_rand = int.from_bytes(os.urandom(10), "big")
        return _encode(_last_ms, 10) + _encode(_last_rand, 16)
