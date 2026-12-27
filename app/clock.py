"""Controllable JST (+09:00) virtual clock for deterministic Toko emulator tests."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9), name="JST")


class VirtualClock:
    """Tracks either wall-clock JST or a pinned offset controlled via /_control/clock."""

    def __init__(self, pinned_iso: str | None = None) -> None:
        self._lock = threading.Lock()
        self._pinned: datetime | None = None
        if pinned_iso:
            self.set_iso(pinned_iso)

    def now_jst(self) -> datetime:
        with self._lock:
            if self._pinned is not None:
                return self._pinned
            return datetime.now(JST)

    def now_utc(self) -> datetime:
        return self.now_jst().astimezone(timezone.utc)

    def now_iso_jst(self) -> str:
        return self.now_jst().isoformat(timespec="seconds")

    def now_compact_date(self) -> str:
        return self.now_jst().strftime("%Y%m%d")

    def set_iso(self, raw: str) -> str:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        else:
            dt = dt.astimezone(JST)
        with self._lock:
            self._pinned = dt
            return dt.isoformat(timespec="seconds")

    def advance(self, seconds: int) -> str:
        with self._lock:
            base = self._pinned if self._pinned is not None else datetime.now(JST)
            self._pinned = base + timedelta(seconds=seconds)
            return self._pinned.isoformat(timespec="seconds")

    def reset_to_live(self) -> None:
        with self._lock:
            self._pinned = None
