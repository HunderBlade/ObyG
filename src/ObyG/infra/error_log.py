"""Rotating file log for API errors and rate-limit events (never raises, never writes API keys)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import threading
from typing import Iterable

from ObyG.infra.api_errors import MAX_DETAIL_CHARS, ClassifiedError, redact_secrets
from ObyG.workspace.config import LOG_BACKUP_COUNT, LOG_MAX_BYTES, LOGS_DIR

LOGGER_NAME = "obyg.api"
LOG_FILE_NAME = "obyg.log"

_lock = threading.Lock()
_configured_path: Path | None = None


def configure_error_log(log_dir: Path | None = None) -> Path | None:
    """Attach the rotating file handler (idempotent per path). Returns log path or None on failure."""
    global _configured_path
    target = Path(log_dir if log_dir is not None else LOGS_DIR) / LOG_FILE_NAME
    with _lock:
        if _configured_path == target:
            return target
        logger = logging.getLogger(LOGGER_NAME)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                target, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8", delay=True
            )
        except OSError:
            _configured_path = None
            return None
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handler.handleError = lambda record: None  # I/O failures must not reach OCR workers
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        _configured_path = target
        return target


def _fmt(value: object) -> str:
    text = "-" if value is None or value == "" else str(value)
    return text.replace("\n", " ")


def _emit(level: int, message: str) -> None:
    try:
        if _configured_path is None:
            configure_error_log()
        logging.getLogger(LOGGER_NAME).log(level, message)
    except Exception:  # noqa: BLE001 - logging must never break OCR
        pass


def log_api_error(
    error: ClassifiedError,
    *,
    model: str = "",
    api_mode: str = "",
    page: str = "",
    attempt: int = 0,
    wait_sec: float = 0.0,
    api_key: str | Iterable[str] = "",
) -> None:
    """Write one api_error line following contracts/error-log-format.md."""
    detail = redact_secrets(error.detail, api_key)[:MAX_DETAIL_CHARS].replace('"', "'")
    _emit(
        logging.WARNING,
        f"api_error kind={error.kind.value} status={_fmt(error.status)} model={_fmt(model)} "
        f"mode={_fmt(api_mode)} page={_fmt(page)} attempt={attempt} wait={wait_sec:.1f} "
        f'detail="{detail}"',
    )


def log_event(event: str, *, api_key: str | Iterable[str] = "", **fields: object) -> None:
    """Write a free-form event line such as rate_pause_start / batch_stopped_daily_quota."""
    parts = " ".join(f"{k}={_fmt(redact_secrets(str(v), api_key))}" for k, v in fields.items())
    _emit(logging.INFO, f"{event} {parts}".rstrip())
