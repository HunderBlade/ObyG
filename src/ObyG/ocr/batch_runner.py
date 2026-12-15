"""Multi-threaded batch OCR runner and progress/ETA formatting helpers."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
import threading
import time
from typing import Any, Callable

from ObyG.infra.api_errors import ApiErrorKind, PER_KEY_FATAL_KINDS, classify_api_error
from ObyG.workspace.checkpoints import (
    clear_checkpoint,
    save_checkpoint,
    save_checkpoint_with_backup,
)
from ObyG.workspace.config import (
    DEFAULT_MAX_RETRY_DELAY_SEC,
    DEFAULT_MODEL,
    DEFAULT_RATE_PAUSE_SEC,
    DEFAULT_REQUEST_DELAY_SEC,
    MAX_503_RETRIES,
    MAX_CONSECUTIVE_SKIPS,
    MAX_PAGE_RETRIES,
    RuntimeBatchConfig,
    SLEEP_SLICE_SEC,
    THINKING_UNSUPPORTED_LABEL,
    normalize_api_mode,
    normalize_num_threads,
    normalize_prompt_mode,
    normalize_thinking_level,
)
from ObyG.infra.error_log import log_api_error, log_event
from ObyG.infra.gemini_client import FatalOcrError, format_friendly_api_error, is_fatal_api_error
from ObyG.infra.key_pool import AllKeysExhaustedError, ApiKeyPool
from ObyG.infra.rate_limiter import RateLimiter


class RunnerState(StrEnum):
    """Explicit lifecycle state for OcrBatchRunner."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True)
class PageTask:
    """Single image OCR unit queued for processing."""

    page_index: int
    image_path: Path
    filename: str


@dataclass(frozen=True)
class PageResult:
    """Completed OCR output for a single page."""

    page_index: int
    filename: str
    items: list[dict[str, Any]]
    attempts: int
    elapsed_sec: float
    failed: bool = False


@dataclass(frozen=True)
class ProgressSnapshot:
    """Real-time batch progress snapshot including session-based ETA."""

    completed_total: int
    total: int
    completed_in_session: int
    active_threads: int
    elapsed_sec: float
    eta_sec: float | None


def format_duration(seconds: float) -> str:
    """Format elapsed seconds as MMmSSs."""
    total_secs = max(0, int(seconds))
    mins = total_secs // 60
    secs = total_secs % 60
    return f"{mins:02d}m{secs:02d}s"


def estimate_remaining_seconds(
    completed_in_session: int,
    remaining_pages: int,
    elapsed_sec: float,
) -> float | None:
    """Estimate remaining seconds from current-session throughput."""
    if completed_in_session <= 0 or remaining_pages <= 0:
        return 0.0 if remaining_pages <= 0 and completed_in_session > 0 else None
    avg_per_page = max(0.0, elapsed_sec) / completed_in_session
    return avg_per_page * remaining_pages


def format_progress_status(
    completed: int,
    total: int,
    active_threads: int,
    eta_sec: float | None,
    ui_language: str = "vi",
) -> str:
    """Format progress bar status label with percentage and ETA."""
    pct = int(round((completed / total) * 100)) if total > 0 else 100
    eta_str = format_duration(eta_sec) if eta_sec is not None else "--"
    if ui_language == "en":
        return f"Processing {completed}/{total} ({active_threads} threads) — {pct}% | ETA: {eta_str}"
    return f"Processing {completed}/{total} ({active_threads} luồng) — {pct}% | ETA: {eta_str}"


def retry_delay_sec(attempt: int, cap: float) -> float:
    """Compute exponential backoff delay in seconds capped at `cap`."""
    return min(2 ** attempt, cap)


def is_non_retryable(exc: Exception) -> bool:
    """Return True if an OCR exception should abort immediately without retrying."""
    return isinstance(exc, FatalOcrError) or is_fatal_api_error(exc)


class OcrBatchRunner:
    """Dynamic multi-threaded batch OCR coordinator with strict page-order output."""

    def __init__(
        self,
        image_files: list[Path],
        initial_config: RuntimeBatchConfig,
        ocr_page_fn: Callable[[Path, RuntimeBatchConfig], list[dict[str, Any]]],
        on_log: Callable[[str], None] | None = None,
        on_progress: Callable[[int, int, int], None] | None = None,
        on_progress_snapshot: Callable[[ProgressSnapshot], None] | None = None,
        on_page_started: Callable[[PageTask], None] | None = None,
        on_page_completed: Callable[[PageResult], None] | None = None,
        on_complete: Callable[[dict[int, PageResult]], None] | None = None,
        on_fatal_error: Callable[[Exception], None] | None = None,
        checkpoint_file: Path | None = None,
        initial_completed_pages: dict[str, list[dict[str, Any]]] | None = None,
        request_delay: float = DEFAULT_REQUEST_DELAY_SEC,
        max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SEC,
        sleep_slice: float = SLEEP_SLICE_SEC,
        clear_on_complete: bool = True,
        max_page_retries: int = MAX_PAGE_RETRIES,
        page_keys: list[str] | None = None,
        rate_limiter: RateLimiter | None = None,
        max_overload_retries: int = MAX_503_RETRIES,
        key_pool: ApiKeyPool | None = None,
        on_key_disabled: Callable[[str, str, str | None], None] | None = None,
        checkpoint_source_dir: str | Path | None = None,
        checkpoint_chapter_name: str | None = None,
        backup_checkpoint_file: Path | None = None,
        ui_language: str = "vi",
    ) -> None:
        self._image_files = list(image_files)
        if page_keys is not None and len(page_keys) == len(self._image_files):
            self._page_keys = list(page_keys)
        else:
            self._page_keys = [Path(p).name for p in self._image_files]
        self._config = self._validate_config(initial_config)
        self._ocr_page_fn = ocr_page_fn
        self._on_log = on_log
        self._on_progress = on_progress
        self._on_progress_snapshot = on_progress_snapshot
        self._on_page_started = on_page_started
        self._on_page_completed = on_page_completed
        self._on_complete = on_complete
        self._on_fatal_error = on_fatal_error
        self._checkpoint_file = Path(checkpoint_file) if checkpoint_file is not None else None
        self._backup_checkpoint_file = (
            Path(backup_checkpoint_file) if backup_checkpoint_file is not None else None
        )
        self._checkpoint_source_dir = checkpoint_source_dir
        self._checkpoint_chapter_name = checkpoint_chapter_name
        self._ui_language = "en" if ui_language == "en" else "vi"
        self._initial_completed_pages = dict(initial_completed_pages or {})
        self._request_delay = max(0.0, float(request_delay))
        self._max_retry_delay = max(0.1, float(max_retry_delay))
        self._sleep_slice = max(0.005, float(sleep_slice))
        self._clear_on_complete = bool(clear_on_complete)
        self._max_page_retries = max(0, int(max_page_retries))
        self._rate_limiter = rate_limiter
        self._max_overload_retries = max(0, int(max_overload_retries))
        self._on_key_disabled = on_key_disabled
        if key_pool is not None:
            self._key_pool: ApiKeyPool | None = key_pool
        elif rate_limiter is None and len(self._config.all_ocr_keys) > 1:
            self._key_pool = ApiKeyPool(self._config.all_ocr_keys, api_mode=self._config.api_mode)
        else:
            self._key_pool = None

        self._lock = threading.Lock()
        self._checkpoint_lock = threading.Lock()
        self._checkpoint_done = threading.Condition()
        self._pending_checkpoint_writes = 0
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._done_event = threading.Event()

        self._pending: deque[PageTask] = deque()
        self._total = len(self._image_files)
        self._results: dict[int, PageResult] = {}
        self._completed_count = 0
        self._completed_in_session = 0
        self._in_flight_count = 0
        self._live_workers = 0
        self._desired_workers = 0
        self._batch_start_time = 0.0
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._fatal_error: Exception | None = None
        self._stopped = False
        self._state = RunnerState.IDLE
        self._finished_notified = False
        self._last_checkpoint_error: str | None = None
        self._consecutive_skips = 0
        self._cp_seq = 0
        self._cp_written_seq = 0
        self._threads: list[threading.Thread] = []

    @property
    def state(self) -> RunnerState:
        with self._lock:
            return self._state

    @staticmethod
    def _validate_config(cfg: RuntimeBatchConfig) -> RuntimeBatchConfig:
        clean_key = cfg.api_key.strip()
        if not clean_key:
            raise ValueError("API key must not be empty.")
        clean_model = cfg.model.strip() or DEFAULT_MODEL
        threads = normalize_num_threads(cfg.num_threads)
        supports_thinking = bool(cfg.supports_thinking)
        raw_thinking = str(cfg.thinking_level).strip().lower() if isinstance(cfg.thinking_level, str) else ""
        thinking = (
            THINKING_UNSUPPORTED_LABEL
            if (not supports_thinking or raw_thinking == THINKING_UNSUPPORTED_LABEL)
            else normalize_thinking_level(cfg.thinking_level)
        )
        return RuntimeBatchConfig(
            api_key=clean_key,
            model=clean_model,
            thinking_level=thinking,
            num_threads=threads,
            supports_thinking=supports_thinking,
            api_mode=normalize_api_mode(cfg.api_mode),
            prompt_mode=normalize_prompt_mode(cfg.prompt_mode),
            ocr_api_keys=cfg.ocr_api_keys,
            source_language=cfg.source_language,
            reading_direction=cfg.reading_direction,
            include_sfx=bool(cfg.include_sfx),
        )

    def _log(self, msg: str) -> None:
        if self._on_log is not None:
            self._on_log(msg)

    def _log_checkpoint_error(self, msg: str) -> None:
        if msg != self._last_checkpoint_error:
            self._last_checkpoint_error = msg
            self._log(msg)

    def _spawn_worker(self) -> None:
        self._live_workers += 1
        worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._threads.append(worker)
        worker.start()

    def _elapsed_sec_locked(self, now: float | None = None) -> float:
        """Compute elapsed processing seconds excluding paused duration (caller holds _lock)."""
        if self._batch_start_time <= 0.0:
            return 0.0
        ref = self._paused_at if self._paused_at is not None else (time.time() if now is None else now)
        return max(0.0, ref - self._batch_start_time - self._paused_total)

    def _elapsed_sec(self) -> float:
        with self._lock:
            return self._elapsed_sec_locked()

    def start(self) -> None:
        """Start the batch run, pre-populating any resumed checkpoint pages."""
        self._batch_start_time = time.time()
        self._paused_at = None
        self._paused_total = 0.0

        if self._total == 0:
            with self._lock:
                self._state = RunnerState.COMPLETED
            self._done_event.set()
            if self._on_complete is not None:
                self._on_complete({})
            return

        restored_results: list[PageResult] = []
        with self._lock:
            for i, (path, page_key) in enumerate(zip(self._image_files, self._page_keys)):
                if page_key in self._initial_completed_pages:
                    res = PageResult(
                        page_index=i,
                        filename=page_key,
                        items=self._initial_completed_pages[page_key],
                        attempts=0,
                        elapsed_sec=0.0,
                    )
                    self._results[i] = res
                    self._completed_count += 1
                    restored_results.append(res)
                else:
                    self._pending.append(PageTask(page_index=i, image_path=path, filename=page_key))

            completed_now = self._completed_count
            pending_count = len(self._pending)

        for res in restored_results:
            if self._on_page_completed is not None:
                self._on_page_completed(res)

        if completed_now > 0:
            active_now = min(self._config.num_threads, pending_count) if pending_count > 0 else 0
            if self._on_progress is not None:
                self._on_progress(completed_now, self._total, active_now)
            if self._on_progress_snapshot is not None:
                self._on_progress_snapshot(
                    ProgressSnapshot(
                        completed_total=completed_now,
                        total=self._total,
                        completed_in_session=0,
                        active_threads=active_now,
                        elapsed_sec=0.0,
                        eta_sec=0.0 if pending_count == 0 else None,
                    )
                )

        if pending_count == 0:
            if self._checkpoint_file is not None and self._clear_on_complete:
                with self._checkpoint_lock:
                    clear_checkpoint(self._checkpoint_file, on_error=self._log)
            with self._lock:
                self._state = RunnerState.COMPLETED
            self._done_event.set()
            if self._on_complete is not None:
                self._on_complete(dict(self._results))
            return

        with self._lock:
            self._state = RunnerState.RUNNING
            target = min(self._config.num_threads, pending_count)
            self._desired_workers = target
            for _ in range(target):
                self._spawn_worker()

    def pause(self) -> None:
        """Pause all workers before next page, during request_delay, and during retry sleeps."""
        with self._lock:
            if self._paused_at is None:
                self._paused_at = time.time()
            if self._state == RunnerState.RUNNING:
                self._state = RunnerState.PAUSED
        self._pause_event.clear()

    def stop(self) -> dict[int, PageResult]:
        """Abandon pending and in-flight pages and return the finished ones; the checkpoint is kept."""
        with self._lock:
            if self._paused_at is not None:
                self._paused_total += max(0.0, time.time() - self._paused_at)
                self._paused_at = None
            self._stopped = True
            self._state = RunnerState.STOPPED if self._live_workers == 0 else RunnerState.STOPPING
            self._pending.clear()
            self._desired_workers = 0
            finished = dict(self._results)
        self._pause_event.set()
        self._done_event.set()
        return finished

    cancel = stop

    def resume(self, new_config: RuntimeBatchConfig) -> None:
        """Apply updated config and resume all workers, scaling worker count dynamically."""
        validated = self._validate_config(new_config)
        if self._key_pool is not None:
            self._key_pool.update_keys(validated.all_ocr_keys)
            self._key_pool.set_api_mode(validated.api_mode)
        with self._lock:
            if self._paused_at is not None:
                self._paused_total += max(0.0, time.time() - self._paused_at)
                self._paused_at = None
            self._config = validated
            remaining_work = len(self._pending) + self._in_flight_count
            if remaining_work > 0 and self._fatal_error is None:
                self._state = RunnerState.RUNNING
                self._desired_workers = min(validated.num_threads, remaining_work)
                while self._live_workers < self._desired_workers:
                    self._spawn_worker()
            else:
                self._desired_workers = 0
        self._pause_event.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until all pages finish or a fatal error terminates the batch."""
        return self._done_event.wait(timeout=timeout)

    def _interruptible_sleep(self, duration: float) -> None:
        """Sleep in short slices while honoring pause state and fatal abort."""
        slept = 0.0
        while slept < duration:
            with self._lock:
                if self._fatal_error is not None or self._stopped:
                    return
            self._pause_event.wait()
            with self._lock:
                if self._fatal_error is not None or self._stopped:
                    return
            step = min(self._sleep_slice, duration - slept)
            time.sleep(step)
            slept += step

    def _limiter_wait(self, seconds: float) -> bool:
        """Sleep for the rate limiter; return False when the batch was stopped or aborted."""
        self._interruptible_sleep(min(seconds, 1.0))
        with self._lock:
            return self._fatal_error is None and not self._stopped

    def _redact_keys(self, cfg: RuntimeBatchConfig) -> tuple[str, ...]:
        pool_keys = self._key_pool.all_keys() if self._key_pool is not None else ()
        return tuple(dict.fromkeys([*cfg.all_ocr_keys, *pool_keys]))

    def _log_api_failure(
        self, exc: Exception, task: PageTask, cfg: RuntimeBatchConfig, attempt: int, wait_sec: float
    ) -> ApiErrorKind:
        redact = self._redact_keys(cfg)
        classified = classify_api_error(exc, redact)
        log_api_error(
            classified,
            model=cfg.model,
            api_mode=cfg.api_mode,
            page=task.filename,
            attempt=attempt,
            wait_sec=wait_sec,
            api_key=redact,
        )
        return classified.kind

    def _abort_fatal(self, exc: Exception) -> None:
        notify_cb = None
        with self._lock:
            if self._stopped:
                return  # a request still in flight after Stop must not reset the UI
            if self._fatal_error is None:
                self._fatal_error = exc
                self._state = RunnerState.FAILED
                self._pending.clear()
                self._desired_workers = 0
                notify_cb = self._on_fatal_error
        friendly = format_friendly_api_error(exc, self._redact_keys(self._config), ui_language=self._ui_language)
        self._pause_event.set()
        if self._ui_language == "en":
            self._log(f"\n❌ Fatal error (FATAL): {friendly}")
        else:
            self._log(f"\n❌ Lỗi nghiêm trọng (FATAL): {friendly}")
        if notify_cb is not None:
            notify_cb(exc)
        self._done_event.set()

    def _run_with_retries(
        self,
        log_page_index: int,
        log_label: str,
        fn: Callable[[RuntimeBatchConfig], Any],
    ) -> tuple[Any, int, bool, bool]:
        """Run fn(cfg) with pause, rate-limiter, and retry handling.

        Returns (result_value, attempts_used, failed, aborted).
        """
        attempt = 0
        overload_attempts = 0
        while True:
            self._pause_event.wait()
            with self._lock:
                if self._fatal_error is not None or self._stopped:
                    return None, attempt, False, True
                cfg_snapshot = self._config

            slot = None
            call_cfg = cfg_snapshot
            if self._key_pool is not None:
                try:
                    slot = self._key_pool.acquire(cfg_snapshot.model, self._limiter_wait)
                except AllKeysExhaustedError as exc:
                    msg = (
                        "All API keys are disabled or have exhausted daily quota."
                        if self._ui_language == "en"
                        else "Tất cả API Key đã bị vô hiệu hóa hoặc hết quota ngày."
                    )
                    raise FatalOcrError(msg) from exc
                if slot is None:
                    return None, attempt, False, True
                call_cfg = replace(cfg_snapshot, api_key=slot.key)
            elif self._rate_limiter is not None and not self._rate_limiter.acquire(
                cfg_snapshot.model, self._limiter_wait
            ):
                return None, attempt, False, True

            try:
                return fn(call_cfg), attempt, False, False
            except Exception as exc:
                dummy_task = PageTask(page_index=log_page_index, image_path=Path(log_label), filename=log_label)
                redact = self._redact_keys(cfg_snapshot)
                classified = classify_api_error(exc, redact)

                if self._key_pool is not None and slot is not None and classified.kind in PER_KEY_FATAL_KINDS:
                    self._log_api_failure(exc, dummy_task, cfg_snapshot, attempt, 0.0)
                    err_msg = classified.message(self._ui_language)
                    newly_disabled, remaining = self._key_pool.disable_key(slot.key, err_msg)
                    if classified.kind == ApiErrorKind.QUOTA_DAILY:
                        log_event(
                            "key_disabled_daily_quota",
                            api_key=redact,
                            model=cfg_snapshot.model,
                            key=slot.label,
                            remaining=remaining,
                            page=log_label,
                        )
                    if remaining == 0:
                        raise
                    if newly_disabled:
                        current_elapsed = self._elapsed_sec()
                        prefix = f"[{log_page_index + 1:03d}/{self._total:03d} | {format_duration(current_elapsed)}] "
                        if self._ui_language == "en":
                            self._log(
                                f"{prefix}🔑 {slot.label} failed ({err_msg}) — "
                                f"disabled key, switching to another ({remaining} left)"
                            )
                        else:
                            self._log(
                                f"{prefix}🔑 {slot.label} gặp lỗi ({err_msg}) — "
                                f"vô hiệu hóa key này và chuyển sang key khác (còn {remaining} key)"
                            )
                        if self._on_key_disabled is not None:
                            try:
                                self._on_key_disabled(
                                    slot.key,
                                    err_msg,
                                    self._key_pool.first_enabled_key(),
                                )
                            except Exception:
                                pass
                    continue

                if is_non_retryable(exc):
                    kind = self._log_api_failure(exc, dummy_task, cfg_snapshot, attempt, 0.0)
                    if kind == ApiErrorKind.QUOTA_DAILY:
                        log_event("batch_stopped_daily_quota", api_key=redact, model=cfg_snapshot.model, page=log_label)
                    raise
                if self._stopped:
                    return None, attempt, False, True
                is_overload = classified.kind == ApiErrorKind.SERVER_OVERLOAD
                if is_overload:
                    overload_attempts += 1
                exhausted = attempt >= self._max_page_retries or (
                    is_overload and overload_attempts > self._max_overload_retries
                )
                if exhausted:
                    self._log_api_failure(exc, dummy_task, cfg_snapshot, attempt, 0.0)
                    current_elapsed = self._elapsed_sec()
                    err_msg = classified.message(self._ui_language)
                    if self._ui_language == "en":
                        self._log(
                            f"[{log_page_index + 1:03d}/{self._total:03d} | {format_duration(current_elapsed)}] "
                            f"❌ Skipped {log_label} after {attempt} retries "
                            f"({err_msg})"
                        )
                    else:
                        self._log(
                            f"[{log_page_index + 1:03d}/{self._total:03d} | {format_duration(current_elapsed)}] "
                            f"❌ Bỏ qua {log_label} sau {attempt} lần retry "
                            f"({err_msg})"
                        )
                    return None, attempt, True, False
                attempt += 1
                current_elapsed = self._elapsed_sec()
                prefix = f"[{log_page_index + 1:03d}/{self._total:03d} | {format_duration(current_elapsed)}] "
                err_msg = classified.message(self._ui_language)
                if classified.is_rate_limit:
                    if self._key_pool is not None and slot is not None:
                        wait_time = classified.retry_after_sec or DEFAULT_RATE_PAUSE_SEC
                        first_in_episode = self._key_pool.pause_key(slot.key, wait_time)
                        self._log_api_failure(exc, dummy_task, cfg_snapshot, attempt, wait_time)
                        if first_in_episode:
                            if self._key_pool.enabled_count() > 1:
                                if self._ui_language == "en":
                                    self._log(
                                        f"{prefix}⏸️ {slot.label}: {err_msg} — cooling down key for "
                                        f"{wait_time:.0f}s, switching key ({log_label})"
                                    )
                                else:
                                    self._log(
                                        f"{prefix}⏸️ {slot.label}: {err_msg} — tạm nghỉ riêng key này "
                                        f"{wait_time:.0f}s, chuyển sang key khác ({log_label})"
                                    )
                            else:
                                if self._ui_language == "en":
                                    self._log(
                                        f"{prefix}⏸️ {err_msg} — pausing {wait_time:.0f}s "
                                        f"before resuming ({log_label})"
                                    )
                                else:
                                    self._log(
                                        f"{prefix}⏸️ {err_msg} — tạm dừng {wait_time:.0f}s "
                                        f"rồi tiếp tục ({log_label})"
                                    )
                        continue
                    if self._rate_limiter is not None:
                        wait_time = classified.retry_after_sec or DEFAULT_RATE_PAUSE_SEC
                    else:
                        wait_time = classified.retry_after_sec or retry_delay_sec(attempt, self._max_retry_delay)
                    first_in_episode = True
                    if self._rate_limiter is not None:
                        first_in_episode = self._rate_limiter.pause_all(wait_time)
                    self._log_api_failure(exc, dummy_task, cfg_snapshot, attempt, wait_time)
                    if first_in_episode:
                        if self._ui_language == "en":
                            self._log(
                                f"{prefix}⏸️ {err_msg} — pausing all threads {wait_time:.0f}s "
                                f"before resuming ({log_label})"
                            )
                        else:
                            self._log(
                                f"{prefix}⏸️ {err_msg} — tạm dừng mọi luồng {wait_time:.0f}s "
                                f"rồi tiếp tục ({log_label})"
                            )
                    if self._rate_limiter is None:
                        self._interruptible_sleep(wait_time)
                    continue
                wait_time = retry_delay_sec(overload_attempts if is_overload else attempt, self._max_retry_delay)
                self._log_api_failure(exc, dummy_task, cfg_snapshot, attempt, wait_time)
                if self._ui_language == "en":
                    self._log(
                        f"{prefix}⚠️ OCR error {log_label} — retry #{attempt} in {wait_time}s "
                        f"({err_msg})"
                    )
                else:
                    self._log(
                        f"{prefix}⚠️ Lỗi OCR {log_label} — retry lần {attempt} sau {wait_time}s "
                        f"({err_msg})"
                    )
                self._interruptible_sleep(wait_time)

    def _worker_loop(self) -> None:
        in_flight_active = 0
        worker_counted = True
        try:
            while True:
                self._pause_event.wait()

                with self._lock:
                    if (
                        self._fatal_error is not None
                        or self._stopped
                        or self._live_workers > self._desired_workers
                        or not self._pending
                    ):
                        self._live_workers = max(0, self._live_workers - 1)
                        worker_counted = False
                        return
                    task = self._pending.popleft()
                    self._in_flight_count += 1
                    in_flight_active = 1

                if self._on_page_started is not None:
                    self._on_page_started(task)

                start_elapsed = self._elapsed_sec()
                if self._ui_language == "en":
                    self._log(
                        f"[{task.page_index + 1:03d}/{self._total:03d} | {format_duration(start_elapsed)}] "
                        f"⏳ Running OCR on {task.filename}..."
                    )
                else:
                    self._log(
                        f"[{task.page_index + 1:03d}/{self._total:03d} | {format_duration(start_elapsed)}] "
                        f"⏳ Đang thực hiện OCR ảnh {task.filename}..."
                    )
                single_items, single_attempts, single_failed, single_aborted = self._run_with_retries(
                    task.page_index,
                    task.filename,
                    lambda cfg, p=task.image_path: self._ocr_page_fn(p, cfg),
                )
                if single_aborted:
                    return
                completed_entries = [(task, list(single_items or []), single_attempts, single_failed)]

                end_elapsed = self._elapsed_sec()
                page_results = [
                    PageResult(
                        page_index=task.page_index,
                        filename=task.filename,
                        items=items,
                        attempts=attempts,
                        elapsed_sec=end_elapsed,
                        failed=failed,
                    )
                    for task, items, attempts, failed in completed_entries
                ]

                complete_cb = None
                results_snapshot: dict[int, PageResult] | None = None
                is_batch_done = False
                completed_now = 0
                session_done = 0
                active_now = 0
                has_more_pending = False
                cp_pages: dict[str, list[dict[str, Any]]] | None = None
                cp_seq = 0
                hit_consecutive_skips = False

                with self._lock:
                    self._in_flight_count -= in_flight_active
                    in_flight_active = 0
                    if self._fatal_error is not None or self._stopped:
                        return
                    for res in page_results:
                        self._results[res.page_index] = res
                        self._completed_count += 1
                        self._completed_in_session += 1
                        self._consecutive_skips = self._consecutive_skips + 1 if res.failed else 0
                        if self._consecutive_skips >= MAX_CONSECUTIVE_SKIPS:
                            hit_consecutive_skips = True
                    completed_now = self._completed_count
                    session_done = self._completed_in_session
                    has_more_pending = len(self._pending) > 0
                    active_now = min(self._desired_workers, self._live_workers)
                    if not hit_consecutive_skips and self._completed_count == self._total and not self._finished_notified:
                        self._finished_notified = True
                        is_batch_done = True
                        any_failed_locked = any(r.failed for r in self._results.values())
                        self._state = RunnerState.COMPLETED_WITH_ERRORS if any_failed_locked else RunnerState.COMPLETED
                        complete_cb = self._on_complete
                        results_snapshot = dict(self._results)
                    if (
                        not hit_consecutive_skips
                        and self._checkpoint_file is not None
                        and not (
                            is_batch_done and self._clear_on_complete and not any(r.failed for r in self._results.values())
                        )
                    ):
                        # skipped pages stay out of the checkpoint so a resume tries them again
                        cp_pages = {res.filename: res.items for res in self._results.values() if not res.failed}
                        self._cp_seq += 1
                        cp_seq = self._cp_seq
                        with self._checkpoint_done:
                            self._pending_checkpoint_writes += 1

                if hit_consecutive_skips:
                    raise FatalOcrError(
                        f"Đã bỏ qua {MAX_CONSECUTIVE_SKIPS} trang liên tiếp — "
                        "có thể đã hết hạn mức hoặc API lỗi liên tục. Đã dừng lô và giữ lại checkpoint."
                    )

                if cp_pages is not None and self._checkpoint_file is not None:
                    try:
                        with self._checkpoint_lock:
                            if cp_seq > self._cp_written_seq:
                                save_kwargs: dict[str, Any] = {}
                                if self._checkpoint_source_dir is not None:
                                    save_kwargs["source_dir"] = self._checkpoint_source_dir
                                if self._checkpoint_chapter_name is not None:
                                    save_kwargs["chapter_name"] = self._checkpoint_chapter_name
                                if self._backup_checkpoint_file is not None:
                                    save_kwargs["backup_file"] = self._backup_checkpoint_file
                                    saved_ok = save_checkpoint_with_backup(
                                        self._checkpoint_file,
                                        cp_pages,
                                        on_error=self._log_checkpoint_error,
                                        **save_kwargs,
                                    )
                                else:
                                    saved_ok = save_checkpoint(
                                        self._checkpoint_file,
                                        cp_pages,
                                        on_error=self._log_checkpoint_error,
                                        **save_kwargs,
                                    )
                                if saved_ok:
                                    self._cp_written_seq = cp_seq
                    finally:
                        with self._checkpoint_done:
                            self._pending_checkpoint_writes -= 1
                            self._checkpoint_done.notify_all()

                for res in page_results:
                    if self._on_page_completed is not None:
                        self._on_page_completed(res)
                    plain_text = "\n".join(item["text"] for item in res.items)
                    if self._ui_language == "en":
                        retry_note = f" (after {res.attempts} retries)" if res.attempts > 0 else ""
                        no_text_note = " [Empty page]" if not plain_text.strip() else ""
                        if not res.failed:
                            self._log(
                                f"[{res.page_index + 1:03d}/{self._total:03d} | {format_duration(end_elapsed)}] "
                                f"✓ Completed OCR for {res.filename}{retry_note}{no_text_note}"
                            )
                    else:
                        retry_note = f" (sau {res.attempts} lần retry)" if res.attempts > 0 else ""
                        no_text_note = " [Trang không có chữ]" if not plain_text.strip() else ""
                        if not res.failed:
                            self._log(
                                f"[{res.page_index + 1:03d}/{self._total:03d} | {format_duration(end_elapsed)}] "
                                f"✓ Đã hoàn tất OCR ảnh {res.filename}{retry_note}{no_text_note}"
                            )

                if self._on_progress is not None:
                    self._on_progress(completed_now, self._total, active_now)
                if self._on_progress_snapshot is not None:
                    eta_sec = estimate_remaining_seconds(
                        completed_in_session=session_done,
                        remaining_pages=self._total - completed_now,
                        elapsed_sec=end_elapsed,
                    )
                    self._on_progress_snapshot(
                        ProgressSnapshot(
                            completed_total=completed_now,
                            total=self._total,
                            completed_in_session=session_done,
                            active_threads=active_now,
                            elapsed_sec=end_elapsed,
                            eta_sec=eta_sec,
                        )
                    )

                if is_batch_done:
                    if results_snapshot is not None:
                        total_retries = sum(r.attempts for r in results_snapshot.values())
                        empty_pages = sum(
                            1 for r in results_snapshot.values()
                            if not any(str(it.get("text", "")).strip() for it in r.items)
                        )
                        if self._ui_language == "en":
                            self._log(
                                f"[DONE | {format_duration(end_elapsed)}] ✅ Batch complete: "
                                f"{len(results_snapshot)}/{self._total} pages "
                                f"| Retries: {total_retries} | Empty pages: {empty_pages}"
                            )
                            failed_names = [r.filename for _, r in sorted(results_snapshot.items()) if r.failed]
                            if failed_names:
                                self._log(f"❌ Failed pages needing manual Re-OCR ({len(failed_names)}): {', '.join(failed_names)}")
                        else:
                            self._log(
                                f"[DONE | {format_duration(end_elapsed)}] ✅ Hoàn tất lô: "
                                f"{len(results_snapshot)}/{self._total} trang "
                                f"| Retry: {total_retries} | Trang trống: {empty_pages}"
                            )
                            failed_names = [r.filename for _, r in sorted(results_snapshot.items()) if r.failed]
                            if failed_names:
                                self._log(f"❌ Trang lỗi cần Re-OCR thủ công ({len(failed_names)}): {', '.join(failed_names)}")
                    any_failed = any(r.failed for r in (results_snapshot or {}).values())
                    if self._checkpoint_file is not None and self._clear_on_complete and not any_failed:
                        with self._checkpoint_done:
                            self._checkpoint_done.wait_for(lambda: self._pending_checkpoint_writes == 0)
                        with self._checkpoint_lock:
                            clear_checkpoint(self._checkpoint_file, on_error=self._log)
                    if complete_cb is not None and results_snapshot is not None:
                        complete_cb(results_snapshot)
                    self._done_event.set()
                    return

                if has_more_pending and self._request_delay > 0:
                    self._interruptible_sleep(self._request_delay)

        except Exception as exc:
            self._abort_fatal(exc)
        finally:
            with self._lock:
                if worker_counted:
                    self._live_workers = max(0, self._live_workers - 1)
                if in_flight_active:
                    self._in_flight_count = max(0, self._in_flight_count - in_flight_active)
                if self._stopped and self._live_workers == 0:
                    self._state = RunnerState.STOPPED
