"""Small, process-local cache for already integrity-verified R2 season reads.

No SQL / R2 writes, no permanent storage, no caching of exceptions.
Cached values may be up to 30 seconds old; callers MUST keep expiry bounded.
"""
from collections import OrderedDict
from copy import deepcopy
from threading import RLock
from time import monotonic
from typing import Callable


class VerifiedReadCache:
    def __init__(self, ttl_seconds=30.0, max_entries=12, *, clock=monotonic):
        if not (0 < ttl_seconds <= 60) or not (1 <= max_entries <= 64):
            raise ValueError("INVALID_READ_CACHE_BOUNDS")
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self.clock = clock
        self._lock = RLock()
        self._values = OrderedDict()

    def get(self, key: tuple[str, str, str], load: Callable[[], list[dict]]) -> list[dict]:
        now = self.clock()
        with self._lock:
            found = self._values.get(key)
            if found is not None:
                expires, value = found
                if now < expires:
                    self._values.move_to_end(key)
                    return deepcopy(value)
                del self._values[key]
        # Do not hold the process lock during remote R2 reads.
        # Failed or partially verified source reads MUST never be cached.
        verified = load()
        saved = deepcopy(verified)
        with self._lock:
            self._values[key] = (self.clock() + self.ttl_seconds, saved)
            self._values.move_to_end(key)
            while len(self._values) > self.max_entries:
                self._values.popitem(last=False)
        return deepcopy(saved)

    def clear(self):
        with self._lock:
            self._values.clear()
