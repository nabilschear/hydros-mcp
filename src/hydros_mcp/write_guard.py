"""A ceiling on how many changes one person can send in a short time.

The write tools act on equipment that keeps animals alive, and an AI assistant
that gets stuck in a loop could switch an output on and off far faster than
any person would. This keeps a small count per person, in memory, and refuses
a change once the count for the last minute or the last hour is used up.

What it does not limit: clearing an override. Clearing hands an output back to
its own schedule, which is the way out of trouble, so it is never refused.

The counts live in this process. The service runs as a single instance
(`--max-instances=1`), so that is one count per person; with more instances
each would keep its own, and the real ceiling would be that many times higher.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Callable

_MINUTE = 60.0
_HOUR = 3600.0
# Far more people than a server may hold; past this the oldest idle counts go.
_MAX_PEOPLE = 500


class WriteLimiter:
    """Counts the changes each person sent in the last minute and hour."""

    def __init__(self, per_minute: int, per_hour: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = max(0, int(per_minute))  # 0 = no limit
        self.per_hour = max(0, int(per_hour))
        self._clock = clock
        self._sent: dict[str, deque[float]] = {}

    def take(self, who: str) -> float | None:
        """Count one change for `who`, or return how many seconds they must wait.

        The change is counted here, before it is sent, so several requests
        arriving together cannot all slip under the limit."""
        now = self._clock()
        sent = self._sent.get(who)
        if sent is None:
            sent = self._sent[who] = deque()
            self._forget_idle(now)
        while sent and now - sent[0] >= _HOUR:
            sent.popleft()
        wait = 0.0
        if self.per_hour and len(sent) >= self.per_hour:
            wait = max(wait, sent[-self.per_hour] + _HOUR - now)
        if self.per_minute:
            recent = [t for t in sent if now - t < _MINUTE]
            if len(recent) >= self.per_minute:
                wait = max(wait, recent[-self.per_minute] + _MINUTE - now)
        if wait > 0:
            return wait
        sent.append(now)
        return None

    def give_back(self, who: str) -> None:
        """Uncount the newest change for `who`: it was refused before anything was sent."""
        sent = self._sent.get(who)
        if sent:
            sent.pop()

    def _forget_idle(self, now: float) -> None:
        if len(self._sent) <= _MAX_PEOPLE:
            return
        for who in [w for w, sent in self._sent.items() if not sent or now - sent[-1] >= _HOUR]:
            del self._sent[who]


def wait_words(seconds: float) -> str:
    """'about 40 seconds' or 'about 12 minutes', for a message a person reads."""
    if seconds < 90:
        return f"about {max(1, int(seconds + 0.999))} seconds"
    return f"about {int(seconds / 60 + 0.999)} minutes"
