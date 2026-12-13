"""Thread-safe multi-key OCR pool with per-key RPM windows, cooldowns, and failover."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum
import threading
import time
from typing import Any, Callable, Iterable, Mapping

from ObyG.infra.api_errors import ApiErrorKind, classify_api_error
from ObyG.workspace.config import (
    DEFAULT_API_MODE,
    DEFAULT_RATE_PAUSE_SEC,
    RATE_WINDOW_SEC,
    build_ocr_key_pool,
    clean_rpm_overrides,
    mask_api_key,
    normalize_api_mode,
    normalize_ocr_api_keys,
)
from ObyG.infra.rate_limiter import resolve_effective_rpm


class AllKeysExhaustedError(Exception):
    """Raised when every configured OCR API key has been disabled in the active run."""


class KeySlotState(StrEnum):
    """Health/throttle state of a single API key slot."""

    HEALTHY = "healthy"
    RPM_THROTTLED = "rpm_throttled"
    COOLDOWN = "cooldown"
    DISABLED = "disabled"


@dataclass(frozen=True)
class KeyHealthResult:
    """Result of probing a single configured API key before running a batch."""

    index: int
    key: str
    label: str
    ok: bool
    error_kind: ApiErrorKind | None = None
    message_vi: str = ""


def _dedupe_keys(keys: Iterable[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in keys:
        if not isinstance(raw, str):
            continue
        k = raw.strip()
        if not k or k in seen:
            continue
        seen.add(k)
        cleaned.append(k)
    return cleaned


def check_api_keys_health(
    keys: Iterable[str],
    probe_fn: Callable[[str], Any],
    max_workers: int = 8,
) -> list[KeyHealthResult]:
    """Concurrently probe every unique API key and return KeyHealthResult in input order."""
    cleaned = _dedupe_keys(keys)
    if not cleaned:
        return []

    def _probe_one(idx: int, key: str) -> KeyHealthResult:
        label = mask_api_key(key, idx)
        try:
            probe_fn(key)
            return KeyHealthResult(index=idx, key=key, label=label, ok=True)
        except Exception as exc:
            classified = classify_api_error(exc, cleaned)
            return KeyHealthResult(
                index=idx,
                key=key,
                label=label,
                ok=False,
                error_kind=classified.kind,
                message_vi=classified.message_vi,
            )

    workers = max(1, min(int(max_workers), len(cleaned)))
    if workers == 1:
        return [_probe_one(idx, key) for idx, key in enumerate(cleaned, start=1)]

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_probe_one, idx, key) for idx, key in enumerate(cleaned, start=1)]
        return [fut.result() for fut in futures]


def promote_healthy_primary(
    primary_key: str,
    extra_keys: Iterable[str],
    failed_key: str,
    replacement_key: str | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Promote a healthy key to primary when primary_key is empty or matches failed_key.

    The failed primary key (if non-empty) is moved to the end of extra_keys rather than deleted.
    """
    primary = primary_key.strip() if isinstance(primary_key, str) else ""
    failed = failed_key.strip() if isinstance(failed_key, str) else ""
    pool = build_ocr_key_pool(primary, extra_keys)

    if primary and primary != failed:
        return primary, normalize_ocr_api_keys(list(extra_keys), primary_key=primary)

    rep = replacement_key.strip() if isinstance(replacement_key, str) else ""
    candidates = [k for k in pool if k != failed]
    if rep and rep != failed and rep in candidates:
        new_primary = rep
    elif candidates:
        new_primary = candidates[0]
    else:
        return primary, normalize_ocr_api_keys(list(extra_keys), primary_key=primary)

    remaining_extras = [k for k in candidates if k != new_primary]
    if failed:
        remaining_extras.append(failed)
    return new_primary, tuple(remaining_extras)


@dataclass
class KeySlot:
    """Per-key state tracked by ApiKeyPool."""

    index: int
    key: str
    label: str
    disabled: bool = False
    disabled_reason: str = ""
    pause_until: float = 0.0
    window: deque[float] = field(default_factory=deque)


class ApiKeyPool:
    """Thread-safe pool distributing OCR calls across multiple API keys with isolated RPM & health."""

    def __init__(
        self,
        keys: Iterable[str],
        overrides: Mapping[str, int] | None = None,
        clock: Callable[[], float] = time.monotonic,
        api_mode: str = DEFAULT_API_MODE,
    ) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._overrides = clean_rpm_overrides(overrides or {})
        self._api_mode = normalize_api_mode(api_mode)
        self._slots: list[KeySlot] = []
        self._cursor = 0
        self.update_keys(keys)

    def set_overrides(self, overrides: Mapping[str, int] | None) -> None:
        with self._lock:
            self._overrides = clean_rpm_overrides(overrides or {})

    def set_api_mode(self, api_mode: str) -> None:
        with self._lock:
            self._api_mode = normalize_api_mode(api_mode)

    def rpm_for(self, model: str) -> int | None:
        with self._lock:
            return resolve_effective_rpm(model, self._overrides, self._api_mode)

    def update_keys(self, keys: Iterable[str]) -> None:
        """Replace the pool key list while preserving rate/cooldown state for unchanged keys."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in keys:
            if not isinstance(raw, str):
                continue
            k = raw.strip()
            if not k or k in seen:
                continue
            seen.add(k)
            cleaned.append(k)
        if not cleaned:
            raise ValueError("At least one API key is required.")

        with self._lock:
            existing_by_key = {slot.key: slot for slot in self._slots}
            new_slots: list[KeySlot] = []
            for idx, key in enumerate(cleaned, start=1):
                prev = existing_by_key.get(key)
                if prev is not None and not prev.disabled:
                    new_slots.append(
                        KeySlot(
                            index=idx,
                            key=key,
                            label=mask_api_key(key, idx),
                            disabled=False,
                            disabled_reason="",
                            pause_until=prev.pause_until,
                            window=prev.window,
                        )
                    )
                else:
                    # Newly added or re-supplied key starts healthy
                    new_slots.append(
                        KeySlot(
                            index=idx,
                            key=key,
                            label=mask_api_key(key, idx),
                        )
                    )
            self._slots = new_slots
            self._cursor = self._cursor % len(self._slots)

    def all_keys(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(slot.key for slot in self._slots)

    def enabled_count(self) -> int:
        with self._lock:
            return sum(1 for slot in self._slots if not slot.disabled)

    def has_enabled_keys(self) -> bool:
        return self.enabled_count() > 0

    def first_enabled_key(self) -> str | None:
        with self._lock:
            for slot in self._slots:
                if not slot.disabled:
                    return slot.key
        return None

    def _slot_wait_locked(self, slot: KeySlot, now: float, rpm: int | None) -> float:
        pause_wait = max(0.0, slot.pause_until - now)
        if rpm is None:
            return pause_wait
        while slot.window and now - slot.window[0] >= RATE_WINDOW_SEC:
            slot.window.popleft()
        rpm_wait = 0.0 if len(slot.window) < rpm else max(0.0, RATE_WINDOW_SEC - (now - slot.window[0]))
        return max(pause_wait, rpm_wait)

    def _next_slot_or_wait(self, model: str) -> tuple[KeySlot | None, float]:
        with self._lock:
            enabled = [s for s in self._slots if not s.disabled]
            if not enabled:
                raise AllKeysExhaustedError("All configured OCR API keys are disabled.")

            now = self._clock()
            eff_rpm = resolve_effective_rpm(model, self._overrides, self._api_mode)
            total = len(self._slots)
            best_wait: float | None = None
            for offset in range(total):
                pos = (self._cursor + offset) % total
                slot = self._slots[pos]
                if slot.disabled:
                    continue
                wait = self._slot_wait_locked(slot, now, eff_rpm)
                if wait <= 0.0:
                    if eff_rpm is not None:
                        slot.window.append(now)
                    self._cursor = (pos + 1) % total
                    return slot, 0.0
                if best_wait is None or wait < best_wait:
                    best_wait = wait
            return None, best_wait if best_wait is not None else 0.0

    def acquire(
        self,
        model: str,
        wait_fn: Callable[[float], bool] | None = None,
    ) -> KeySlot | None:
        """Return an available KeySlot (recording one slot), or None if wait_fn aborts."""
        sleep = wait_fn or (lambda sec: (time.sleep(sec), True)[1])
        while True:
            slot, wait = self._next_slot_or_wait(model)
            if slot is not None:
                return slot
            if not sleep(max(0.01, wait)):
                return None

    def pause_key(self, key: str, seconds: float | None = None) -> bool:
        """Pause only the matching key for `seconds`. Returns True if a new pause episode started."""
        duration = DEFAULT_RATE_PAUSE_SEC if seconds is None else max(0.0, float(seconds))
        now = self._clock()
        with self._lock:
            for slot in self._slots:
                if slot.key == key:
                    new_episode = now >= slot.pause_until
                    slot.pause_until = max(slot.pause_until, now + duration)
                    return new_episode
        return False

    def disable_key(self, key: str, reason: str = "") -> tuple[bool, int]:
        """Disable only the matching key for this run. Returns (newly_disabled, remaining_enabled)."""
        with self._lock:
            newly_disabled = False
            for slot in self._slots:
                if slot.key == key and not slot.disabled:
                    slot.disabled = True
                    slot.disabled_reason = reason
                    newly_disabled = True
                    break
            remaining = sum(1 for s in self._slots if not s.disabled)
            return newly_disabled, remaining

    def get_status_snapshot(self, model: str = "") -> list[dict[str, Any]]:
        """Return masked per-key status telemetry without exposing raw API keys."""
        now = self._clock()
        with self._lock:
            rpm = resolve_effective_rpm(model, self._overrides, self._api_mode) if model else None
            out: list[dict[str, Any]] = []
            for slot in self._slots:
                cooldown_rem = max(0.0, slot.pause_until - now)
                if slot.disabled:
                    state = KeySlotState.DISABLED
                elif cooldown_rem > 0.0:
                    state = KeySlotState.COOLDOWN
                else:
                    while slot.window and now - slot.window[0] >= RATE_WINDOW_SEC:
                        slot.window.popleft()
                    if rpm is not None and len(slot.window) >= rpm:
                        state = KeySlotState.RPM_THROTTLED
                    else:
                        state = KeySlotState.HEALTHY
                out.append(
                    {
                        "index": slot.index,
                        "label": slot.label,
                        "state": state.value,
                        "cooldown_remaining_sec": round(cooldown_rem, 1),
                        "reason": slot.disabled_reason,
                    }
                )
            return out
