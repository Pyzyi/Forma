"""Generation counters that keep late writes from undoing an erase or a disconnect.

Some work runs long after the request that started it: a coach answer is
stored when the model has finished streaming, a briefing when the model
returns, a connection key once the provider has validated it, sync data while
the provider is still being paged. If the user erases their data or
disconnects a source in the meantime, that late write must be dropped –
otherwise erased health data would reappear, or a key/cursor of the previous
account would survive "Alles löschen".

Each area ("data", "garmin", "hevy", "openrouter") has a counter. Work takes a
token at its start; every write checks the token and writes under the same
lock that changes bump the counter with, so check and write are atomic.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

DATA = "data"
GARMIN = "garmin"
HEVY = "hevy"
OPENROUTER = "openrouter"
COACH = "coach"  # chat history cleared
ALL_SCOPES = (DATA, GARMIN, HEVY, OPENROUTER, COACH)

Token = tuple[int, ...]


class WriteGuard:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._gen: dict[str, int] = dict.fromkeys(ALL_SCOPES, 0)

    def token(self, *scopes: str) -> Token:
        """Lock-free, so requests never wait for a change in progress. Counters
        rise only after the change: a token read during it is already stale."""
        return tuple(self._gen[s] for s in scopes)

    def is_current(self, scopes: tuple[str, ...], token: Token) -> bool:
        return self.token(*scopes) == token

    @contextmanager
    def change(self, *scopes: str) -> Iterator[None]:
        """Run a destructive change (erase, connect, disconnect) and invalidate
        every token taken for these scopes before it."""
        with self._lock:
            try:
                yield
            finally:
                for s in scopes:
                    self._gen[s] += 1

    @contextmanager
    def current(self, scopes: tuple[str, ...], token: Token) -> Iterator[bool]:
        """Hold the lock while writing; yields False if a change happened since ``token``."""
        with self._lock:
            yield self.token(*scopes) == token
