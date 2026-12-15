"""All producers must share this host monotonic clock domain."""

import time


def now_ns() -> int:
    return time.monotonic_ns()
