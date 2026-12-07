"""Bounded process-local cache for integrity-verified reads; no persistent writes."""
from collections import OrderedDict
from concurrent.futures import Future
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
        self._pending = {}
        self._generation = 0

    def get(self, key: tuple, load: Callable, *, deadline=None):
        with self._lock:
            found = self._values.get(key)
            if found is not None:
                expires, value = found
                if self.clock() < expires:
                    self._values.move_to_end(key)
                    return deepcopy(value)
                del self._values[key]
            future = self._pending.get(key)
            leader = future is None
            if leader:
                if len(self._pending) >= self.max_entries:
                    raise RuntimeError("VERIFIED_READ_CACHE_BUSY")
                future = Future()
                self._pending[key] = future
                generation = self._generation
        if not leader:
            return deepcopy(future.result(timeout=max(0, deadline - monotonic()) if deadline is not None else 10))
        try:
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError("SOURCE_READ_DEADLINE")
            saved = deepcopy(load())
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError("SOURCE_READ_DEADLINE")
            with self._lock:
                if generation == self._generation:
                    self._values[key] = (self.clock() + self.ttl_seconds, saved)
                    self._values.move_to_end(key)
                    while len(self._values) > self.max_entries:
                        self._values.popitem(last=False)
                future.set_result(saved)
            return deepcopy(saved)
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                if self._pending.get(key) is future:
                    del self._pending[key]

    def clear(self):
        with self._lock:
            self._values.clear()
            self._generation += 1
            self._pending.clear()
