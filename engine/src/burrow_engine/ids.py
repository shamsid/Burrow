"""UUIDv7 ids (sortable by creation time) and millisecond timestamps."""

from __future__ import annotations

import os
import time
import uuid


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def uuid7() -> str:
    """A version 7 UUID as text: 48-bit Unix ms time, then random bits."""
    ms = now_ms() & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    rand_a = rand >> 68 & 0xFFF  # 12 bits
    rand_b = rand & ((1 << 62) - 1)  # 62 bits
    value = (ms << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return str(uuid.UUID(int=value))


def uuid7_floor() -> str:
    """The lowest UUIDv7 for this millisecond.

    Every id made from now on sorts at or above it, which a random uuid7()
    made in the same millisecond doesn't promise.
    """
    ms = now_ms() & ((1 << 48) - 1)
    return str(uuid.UUID(int=(ms << 80) | (0x7 << 76) | (0b10 << 62)))
