"""Explicit, UI-agnostic workspace and job state machine for ObyG."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable


class WorkspacePhase(StrEnum):
    """Primary data/screen lifecycle phase."""

    EMPTY = "empty"
    READY = "ready"
    EDITING = "editing"


class JobKind(StrEnum):
    """Mutually exclusive background or foreground job state."""

    IDLE = "idle"
    OCR_PREFLIGHT = "ocr_preflight"
    OCR_RUNNING = "ocr_running"
    OCR_PAUSED = "ocr_paused"
    OCR_STOPPING = "ocr_stopping"
    REOCR_PAGE = "reocr_page"
    TRANSLATING = "translating"
    TRANSLATE_CANCELLING = "translate_cancelling"


_OCR_ACTIVE_JOBS = frozenset(
    {
        JobKind.OCR_PREFLIGHT,
        JobKind.OCR_RUNNING,
        JobKind.OCR_PAUSED,
        JobKind.OCR_STOPPING,
    }
)

_TRANSLATE_ACTIVE_JOBS = frozenset(
    {
        JobKind.TRANSLATING,
        JobKind.TRANSLATE_CANCELLING,
    }
)


class InvalidStateTransitionError(RuntimeError):
    """Raised when a conflicting action is requested in the current workspace/job state."""

    def __init__(
        self,
        message: str,
        *,
        action: str,
        phase: WorkspacePhase,
        job: JobKind,
        allowed_actions: dict[str, bool],
        code: str = "INVALID_STATE_TRANSITION",
    ) -> None:
        super().__init__(message)
        self.action = action
        self.phase = phase
        self.job = job
        self.allowed_actions = dict(allowed_actions)
        self.code = code

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": str(self),
            "code": self.code,
            "phase": self.phase.value,
            "job": self.job.value,
            "allowed_actions": dict(self.allowed_actions),
        }


@dataclass
class JobSnapshot:
    """Structured telemetry for the active (or idle) job."""

    kind: JobKind = JobKind.IDLE
    progress_ratio: float = 0.0
    completed: int = 0
    total: int = 0
    active_threads: int = 0
    eta_sec: float | None = None
    target_page: int | None = None
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "progress_ratio": float(self.progress_ratio),
            "completed": int(self.completed),
            "total": int(self.total),
            "active_threads": int(self.active_threads),
            "eta_sec": self.eta_sec,
            "target_page": self.target_page,
            "error_code": self.error_code,
            "error_message": self.error_message,
        }


class WorkspaceMachine:
    """Two-axis state machine enforcing WorkspacePhase x JobKind invariants."""

    def __init__(
        self,
        phase: WorkspacePhase = WorkspacePhase.EMPTY,
        job: JobKind = JobKind.IDLE,
        has_ocr_results: bool = False,
        can_reopen_checkpoint: bool = False,
        on_change: Callable[["WorkspaceMachine"], None] | None = None,
    ) -> None:
        self.phase: WorkspacePhase = phase
        self.job: JobKind = job
        self.has_ocr_results: bool = has_ocr_results
        self.can_reopen_checkpoint: bool = can_reopen_checkpoint
        self._on_change = on_change

    def _notify(self) -> None:
        if self._on_change is not None:
            self._on_change(self)

    # ------------------------------------------------------------------
    # Derived legacy boolean properties
    # ------------------------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self.job in _OCR_ACTIVE_JOBS

    @property
    def is_paused(self) -> bool:
        return self.job == JobKind.OCR_PAUSED

    @property
    def is_translating(self) -> bool:
        return self.job in _TRANSLATE_ACTIVE_JOBS

    @property
    def is_reocr_running(self) -> bool:
        return self.job == JobKind.REOCR_PAGE

    @property
    def is_edit_mode(self) -> bool:
        return self.phase == WorkspacePhase.EDITING

    @property
    def has_active_job(self) -> bool:
        return self.job != JobKind.IDLE

    # ------------------------------------------------------------------
    # Affordances (AX / DX / UX)
    # ------------------------------------------------------------------
    def allowed_actions(
        self,
        has_ocr_results: bool | None = None,
        can_reopen_checkpoint: bool | None = None,
    ) -> dict[str, bool]:
        has_ocr = self.has_ocr_results if has_ocr_results is None else bool(has_ocr_results)
        _ = self.can_reopen_checkpoint if can_reopen_checkpoint is None else bool(can_reopen_checkpoint)
        idle = self.job == JobKind.IDLE
        not_empty = self.phase != WorkspacePhase.EMPTY
        return {
            "load_files": idle,
            "start_ocr": not_empty and idle,
            "pause_ocr": self.job == JobKind.OCR_RUNNING,
            "resume_ocr": self.job == JobKind.OCR_PAUSED,
            "cancel_ocr": self.job in (JobKind.OCR_PREFLIGHT, JobKind.OCR_RUNNING, JobKind.OCR_PAUSED),
            "enter_edit": self.phase == WorkspacePhase.READY and idle,
            "exit_edit": self.phase == WorkspacePhase.EDITING and idle,
            "reocr_page": self.phase == WorkspacePhase.EDITING and idle,
            "translate": idle and has_ocr,
            "cancel_translation": self.job == JobKind.TRANSLATING,
            "export": not_empty and idle and has_ocr,
            "open_checkpoint": idle,
            "check_update": idle and self.phase != WorkspacePhase.EDITING,
        }

    def _raise_conflict(self, action: str, message: str) -> None:
        raise InvalidStateTransitionError(
            message,
            action=action,
            phase=self.phase,
            job=self.job,
            allowed_actions=self.allowed_actions(),
        )

    # ------------------------------------------------------------------
    # Transitions (Hybrid strictness: conflicts raise, idempotent no-ops return False/None)
    # ------------------------------------------------------------------
    def on_files_loaded(self, has_files: bool) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("load_files", "Không thể nạp ảnh mới khi đang có tác vụ xử lý.")
        self.phase = WorkspacePhase.READY if has_files else WorkspacePhase.EMPTY
        self.has_ocr_results = False
        self._notify()

    def start_ocr_preflight(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("start_ocr", "Đang có tác vụ xử lý khác đang chạy.")
        if self.phase == WorkspacePhase.EMPTY:
            self._raise_conflict("start_ocr", "Chưa chọn ảnh để OCR.")
        self.job = JobKind.OCR_PREFLIGHT
        self._notify()

    def ocr_preflight_ready(self) -> None:
        if self.job == JobKind.OCR_RUNNING:
            return
        if self.job != JobKind.OCR_PREFLIGHT:
            self._raise_conflict("ocr_preflight_ready", "Không ở trạng thái kiểm tra key OCR.")
        self.job = JobKind.OCR_RUNNING
        self._notify()

    def start_ocr(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("start_ocr", "Đang có tác vụ xử lý khác đang chạy.")
        if self.phase == WorkspacePhase.EMPTY:
            self._raise_conflict("start_ocr", "Chưa chọn ảnh để OCR.")
        self.job = JobKind.OCR_RUNNING
        self._notify()

    def pause_ocr(self) -> bool:
        if self.job == JobKind.OCR_PAUSED:
            return False
        if self.job != JobKind.OCR_RUNNING:
            self._raise_conflict("pause_ocr", "Không thể tạm dừng khi OCR chưa chạy.")
        self.job = JobKind.OCR_PAUSED
        self._notify()
        return True

    def resume_ocr(self) -> bool:
        if self.job == JobKind.OCR_RUNNING:
            return False
        if self.job != JobKind.OCR_PAUSED:
            self._raise_conflict("resume_ocr", "Không thể tiếp tục khi OCR chưa tạm dừng.")
        self.job = JobKind.OCR_RUNNING
        self._notify()
        return True

    def request_stop_ocr(self) -> bool:
        if self.job in (JobKind.IDLE, JobKind.OCR_STOPPING):
            return False
        if self.job not in _OCR_ACTIVE_JOBS:
            self._raise_conflict("cancel_ocr", "Không thể hủy OCR khi đang chạy tác vụ khác.")
        self.job = JobKind.OCR_STOPPING
        self._notify()
        return True

    def finish_ocr(self, enter_edit: bool = False) -> None:
        self.job = JobKind.IDLE
        if enter_edit and self.phase != WorkspacePhase.EMPTY:
            self.phase = WorkspacePhase.EDITING
        self._notify()

    def start_reocr(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("reocr_page", "Đang có tác vụ xử lý khác đang chạy.")
        if self.phase == WorkspacePhase.EMPTY:
            self._raise_conflict("reocr_page", "Chưa có ảnh để Re-OCR.")
        self.job = JobKind.REOCR_PAGE
        self._notify()

    def finish_reocr(self) -> None:
        if self.job == JobKind.IDLE:
            return
        if self.job == JobKind.REOCR_PAGE:
            self.job = JobKind.IDLE
            self._notify()

    def start_translation(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("translate", "Đang có tác vụ xử lý khác đang chạy.")
        if self.phase == WorkspacePhase.EMPTY:
            self._raise_conflict("translate", "Chưa có dữ liệu để dịch.")
        self.job = JobKind.TRANSLATING
        self._notify()

    def request_cancel_translation(self) -> bool:
        if self.job in (JobKind.IDLE, JobKind.TRANSLATE_CANCELLING):
            return False
        if self.job != JobKind.TRANSLATING:
            self._raise_conflict("cancel_translation", "Không thể hủy dịch khi đang chạy tác vụ khác.")
        self.job = JobKind.TRANSLATE_CANCELLING
        self._notify()
        return True

    def finish_translation(self, enter_edit: bool = False) -> None:
        if self.job in _TRANSLATE_ACTIVE_JOBS:
            self.job = JobKind.IDLE
        if enter_edit and self.phase != WorkspacePhase.EMPTY:
            self.phase = WorkspacePhase.EDITING
        self._notify()

    def enter_edit(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("enter_edit", "Không thể vào Edit Mode khi đang có tác vụ chạy.")
        if self.phase == WorkspacePhase.EMPTY:
            self._raise_conflict("enter_edit", "Chưa có ảnh để chỉnh sửa.")
        self.phase = WorkspacePhase.EDITING
        self._notify()

    def exit_edit(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("exit_edit", "Không thể thoát Edit Mode khi đang có tác vụ chạy.")
        if self.phase == WorkspacePhase.EDITING:
            self.phase = WorkspacePhase.READY
            self._notify()

    def open_checkpoint(self) -> None:
        if self.job != JobKind.IDLE:
            self._raise_conflict("open_checkpoint", "Không thể mở checkpoint khi đang có tác vụ chạy.")
        self.phase = WorkspacePhase.EDITING
        self.has_ocr_results = True
        self._notify()

    # ------------------------------------------------------------------
    # Legacy property setter synchronization (for tests & gradual migration)
    # ------------------------------------------------------------------
    def sync_legacy_flag(self, name: str, value: bool) -> None:
        flag = bool(value)
        if name == "is_running":
            if flag:
                if self.phase == WorkspacePhase.EMPTY:
                    self.phase = WorkspacePhase.READY
                if self.job not in _OCR_ACTIVE_JOBS:
                    self.job = JobKind.OCR_RUNNING
            elif self.job in _OCR_ACTIVE_JOBS:
                self.job = JobKind.IDLE
        elif name == "is_paused":
            if flag:
                if self.phase == WorkspacePhase.EMPTY:
                    self.phase = WorkspacePhase.READY
                self.job = JobKind.OCR_PAUSED
            elif self.job == JobKind.OCR_PAUSED:
                self.job = JobKind.OCR_RUNNING
        elif name == "is_translating":
            if flag:
                if self.phase == WorkspacePhase.EMPTY:
                    self.phase = WorkspacePhase.READY
                self.job = JobKind.TRANSLATING
            elif self.job in _TRANSLATE_ACTIVE_JOBS:
                self.job = JobKind.IDLE
        elif name == "is_reocr_running":
            if flag:
                if self.phase == WorkspacePhase.EMPTY:
                    self.phase = WorkspacePhase.READY
                self.job = JobKind.REOCR_PAGE
            elif self.job == JobKind.REOCR_PAGE:
                self.job = JobKind.IDLE
        elif name == "is_edit_mode":
            if flag:
                self.phase = WorkspacePhase.EDITING
            elif self.phase == WorkspacePhase.EDITING:
                self.phase = WorkspacePhase.READY
        else:
            raise ValueError(f"Unknown legacy flag: {name!r}")
        self._notify()
