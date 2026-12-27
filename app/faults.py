"""Fault injection controller for Toko IF-5 pull & reconcile testing."""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass

VALID_MODES = {
    "normal",
    "pause_pickup",
    "pickup_only_no_report",
    "missing_rows",
    "duplicate_rows",
    "corrupt_sha256",
}


@dataclass
class FaultRule:
    mode: str = "normal"
    delta: int = 0
    target_dataset: str | None = None
    remaining_times: int | None = None  # None = sticky until cleared

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class FaultInjector:
    """Thread-safe active fault rule for the PullWorker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rule = FaultRule()

    def current(self) -> dict[str, object]:
        with self._lock:
            return self._rule.to_dict()

    def set_rule(
        self,
        mode: str,
        delta: int = 0,
        target_dataset: str | None = None,
        times: int | None = None,
    ) -> dict[str, object]:
        if mode not in VALID_MODES:
            raise ValueError(f"Unsupported fault mode: {mode}. Allowed: {sorted(VALID_MODES)}")
        if delta < 0:
            raise ValueError("delta must be >= 0")
        with self._lock:
            self._rule = FaultRule(
                mode=mode,
                delta=delta,
                target_dataset=target_dataset or None,
                remaining_times=times,
            )
            return self._rule.to_dict()

    def clear(self) -> dict[str, object]:
        with self._lock:
            self._rule = FaultRule()
            return self._rule.to_dict()

    def is_paused(self) -> bool:
        with self._lock:
            return self._rule.mode == "pause_pickup"

    def consume_for(self, dataset: str) -> FaultRule:
        with self._lock:
            r = self._rule
            if r.mode == "normal":
                return FaultRule()
            if r.target_dataset and r.target_dataset != dataset:
                return FaultRule()
            applied = FaultRule(
                mode=r.mode,
                delta=r.delta,
                target_dataset=r.target_dataset,
                remaining_times=r.remaining_times,
            )
            if r.remaining_times is not None:
                left = r.remaining_times - 1
                if left <= 0:
                    self._rule = FaultRule()
                else:
                    r.remaining_times = left
            return applied
