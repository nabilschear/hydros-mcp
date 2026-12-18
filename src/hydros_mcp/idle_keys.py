"""Switching off device keys that nobody uses.

Off unless the owner sets KEY_IDLE_DAYS (default 0, keys are kept until
deleted). With it set, a saved device key that goes that many days without
being used is deleted from the server. The person stays on the allow-list:
they can save a key again on the app page any time. It doesn't lower what
CoralVue counts (only keys that make a request in a quarter count, so an
unused key never does); it keeps fewer stored keys and frees places under
MAX_DEVICE_KEYS.

What counts as use, each of which starts the days again:

* a tool call with the key (the usage record's last use for that key),
* saving the key on the app page,
* signing in to the app page with that Google account ("keep it on"). The
  link in the warning email goes there, so only the person who saved the key
  can keep it on: a forwarded email gets anyone else only their own page.

When mail is on (mailer.py), the person gets one email WARN_DAYS before the
key is switched off, with a link to the app page, and one when it is switched
off. With mail off, the key is switched off all the same.

Nothing runs on a timer of its own. The check runs as the server is used: on
each tool call for the caller's own key, on each visit to the app page, and
for everyone at most every few hours (`sweep`), started by any tool call or
the admin page. A key past its date is switched off the moment anyone uses it,
so a late check never leaves a key working past its date.

What is kept, all inside records that are already encrypted: on the saved key
record, when the warning was sent ("warnedAt") and when the person last kept
it on from the app page ("keptAt"); on the usage record, when a key was last
switched off ("switchedOffAt"). The usage record keeps the key's fingerprint
for the quarter, as for any deleted key, so CoralVue's count stays right.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import logs

log = logging.getLogger(__name__)

DAY = 86400
WARN_DAYS = 5
SWEEP_EVERY = 6 * 3600


def day_text(ts: float, tz: str = "UTC", year: bool = False, fmt: str | None = None) -> str:
    """A date as people read it, like "Jan 16" (or "Jan 16, 2027"), in the server's display time zone."""
    try:
        zone = ZoneInfo(tz)
    except Exception:  # noqa: BLE001 - a bad DISPLAY_TZ shouldn't break a page or a mail
        zone = UTC
    return datetime.fromtimestamp(int(ts), zone).strftime(fmt or ("%b %-d, %Y" if year else "%b %-d"))


class IdleKeys:
    """Warns about and switches off saved device keys that go unused."""

    def __init__(self, keys: Any, usage: Any, access: Any, mailer: Any | None, days: int,
                 tz: str = "UTC", clock: Callable[[], float] = time.time) -> None:
        self.keys = keys
        self.usage = usage
        self.access = access
        self.mailer = mailer
        self.days = days
        self.tz = tz
        self._clock = clock
        self._last_sweep = 0.0
        self._sweeping = asyncio.Lock()
        self._task: asyncio.Task | None = None

    @property
    def on(self) -> bool:
        return self.days > 0 and self.keys is not None

    @property
    def idle_seconds(self) -> int:
        return self.days * DAY

    @property
    def warn_seconds(self) -> int:
        # Five days ahead, or halfway for a very short setting.
        return self.idle_seconds - min(WARN_DAYS, self.days // 2) * DAY

    async def status(self, email: str, saved: dict[str, Any] | None) -> dict[str, int] | None:
        """For a saved key: when it was last used or kept on ("since"), the date it
        switches off ("off_at"), and "warned_at"/"kept_at" when those happened.
        None when there is no key, the feature is off, or nothing is known."""
        if not self.on or not (saved or {}).get("deviceKey"):
            return None
        used = await self.usage.key_last_used(email, saved)
        kept = int(saved.get("keptAt") or 0)
        since = max(int(saved.get("savedAt") or 0), int(used or 0), kept)
        if not since:
            return None
        found = {"since": since, "off_at": since + self.idle_seconds}
        warned = int(saved.get("warnedAt") or 0)
        if warned >= since:
            found["warned_at"] = warned
        if kept:
            found["kept_at"] = kept
        return found

    async def _quick_ok(self, saved: dict[str, Any]) -> bool:
        """True when the saved record alone shows the key is far from its warning,
        so no usage read is needed."""
        recent = max(int(saved.get("savedAt") or 0), int(saved.get("keptAt") or 0))
        return bool(recent) and self._clock() - recent < self.warn_seconds

    async def check(self, email: str, saved: dict[str, Any] | None = None, *, mail: bool = True) -> str:
        """Check one person's key. Returns "none", "ok", "warned" or "off"."""
        if not self.on:
            return "ok"
        if saved is None:
            saved = await self.keys.get(email)
        if not (saved or {}).get("deviceKey"):
            return "none"
        if await self._quick_ok(saved):
            return "ok"
        found = await self.status(email, saved)
        if found is None:
            return "ok"
        now = self._clock()
        if now >= found["off_at"]:
            await self._switch_off(email, saved, mail=mail)
            return "off"
        if now >= found["since"] + self.warn_seconds and "warned_at" not in found and mail:
            if await self._warn(email, saved, found["off_at"]):
                return "warned"
        return "ok"

    async def _warn(self, email: str, saved: dict[str, Any], off_at: int) -> bool:
        if not (self.mailer and self.mailer.on):
            return False
        # The date as the person reads it: in the zone their browser last gave, else the server's.
        zone = await self.usage.zone(email) or self.tz
        sent = await self.mailer.key_warning(email, day_text(off_at, zone), self.days)
        if sent != "sent":
            return False  # tried again at the next check
        await self.keys.mark(email, str(saved["deviceKey"]), warnedAt=int(self._clock()))
        logs.event(log, logging.INFO, "key_warned", days=self.days)
        return True

    async def _switch_off(self, email: str, saved: dict[str, Any], *, mail: bool) -> None:
        current = await self.keys.get(email)
        if not current or current.get("deviceKey") != saved.get("deviceKey"):
            return  # replaced or deleted in the meantime
        # Keep the key's use for this quarter before the key goes, as for any delete.
        await self.usage.keep(email, current)
        await self.keys.delete(email)
        await self.usage.note_switched_off(email)
        logs.event(log, logs.NOTICE, "key_switched_off", days=self.days)
        if mail and self.mailer and self.mailer.on:
            await self.mailer.key_off(email, self.days)

    async def keep_on(self, email: str) -> str:
        """The person signed in to the app page: their key stays on for another
        stretch, unless it is already past its date. Returns what `check` does."""
        if not self.on:
            return "ok"
        saved = await self.keys.get(email)
        if not (saved or {}).get("deviceKey"):
            return "none"
        found = await self.status(email, saved)
        if found and self._clock() >= found["off_at"]:
            await self._switch_off(email, saved, mail=True)
            return "off"
        await self.keys.mark(email, str(saved["deviceKey"]), keptAt=int(self._clock()))
        return "ok"

    async def sweep(self, force: bool = False) -> None:
        """Check everyone on the list, at most every SWEEP_EVERY seconds."""
        if not self.on or self.access is None:
            return
        if not force and self._clock() - self._last_sweep < SWEEP_EVERY:
            return
        if self._sweeping.locked():
            return
        async with self._sweeping:
            if not force and self._clock() - self._last_sweep < SWEEP_EVERY:
                return
            self._last_sweep = self._clock()
            for email in await self.access.everyone():
                try:
                    await self.check(email)
                except Exception:  # noqa: BLE001 - one person's record mustn't stop the rest
                    logs.problem(log, "key_check_failed")

    def sweep_soon(self) -> None:
        """Start a sweep without waiting for it, if one is due."""
        if not self.on or self._clock() - self._last_sweep < SWEEP_EVERY:
            return
        if self._task is not None and not self._task.done():
            return
        try:
            self._task = asyncio.get_running_loop().create_task(self.sweep())
        except RuntimeError:
            pass
