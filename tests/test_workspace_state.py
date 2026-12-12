"""Unit tests for explicit state machines, HTTP 409 contract, and concurrency guards."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from unittest.mock import patch
import urllib.error
import urllib.request

from PIL import Image
import pytest

from ObyG.core.batch_runner import OcrBatchRunner, RunnerState
from ObyG.core.config import RuntimeBatchConfig
from ObyG.core.key_pool import ApiKeyPool, KeySlotState
from ObyG.core.updater import UpdateCheckResult, UpdateStatus, get_local_build_identity
from ObyG.core.workspace_state import (
    InvalidStateTransitionError,
    JobKind,
    WorkspaceMachine,
    WorkspacePhase,
)
from ObyG.server.http_server import ObyGLocalServer
from ObyG.server.state import ServerAppState
from ObyG.ui.updater_ui import UpdaterUiMixin


def _make_dummy_image(path: Path) -> Path:
    img = Image.new("RGB", (64, 64), color=(255, 255, 255))
    img.save(path)
    return path


class TestWorkspaceMachine:
    def test_initial_state_and_allowed_actions(self):
        ws = WorkspaceMachine()
        assert ws.phase == WorkspacePhase.EMPTY
        assert ws.job == JobKind.IDLE
        assert not ws.is_running
        assert not ws.is_paused
        assert not ws.is_translating
        assert not ws.is_reocr_running
        assert not ws.is_edit_mode
        actions = ws.allowed_actions()
        assert actions["load_files"] is True
        assert actions["open_checkpoint"] is True
        assert actions["start_ocr"] is False
        assert actions["enter_edit"] is False
        assert actions["reocr_page"] is False
        assert actions["translate"] is False

    def test_happy_path_ocr_pause_resume_edit_exit(self):
        ws = WorkspaceMachine()
        ws.on_files_loaded(True)
        assert ws.phase == WorkspacePhase.READY
        assert ws.allowed_actions()["start_ocr"] is True

        ws.start_ocr_preflight()
        assert ws.job == JobKind.OCR_PREFLIGHT
        assert ws.is_running is True
        ws.ocr_preflight_ready()
        assert ws.job == JobKind.OCR_RUNNING

        assert ws.pause_ocr() is True
        assert ws.is_paused is True
        assert ws.pause_ocr() is False  # idempotent

        assert ws.resume_ocr() is True
        assert ws.job == JobKind.OCR_RUNNING
        assert ws.is_paused is False
        assert ws.resume_ocr() is False  # idempotent

        ws.finish_ocr(enter_edit=True)
        assert ws.job == JobKind.IDLE
        assert ws.phase == WorkspacePhase.EDITING
        assert ws.is_edit_mode is True

        ws.exit_edit()
        assert ws.phase == WorkspacePhase.READY
        assert ws.is_edit_mode is False

    def test_conflicting_transitions_raise_with_structured_payload(self):
        ws = WorkspaceMachine()
        with pytest.raises(InvalidStateTransitionError) as exc_info:
            ws.start_ocr()
        payload = exc_info.value.to_payload()
        assert payload["code"] == "INVALID_STATE_TRANSITION"
        assert payload["phase"] == "empty"
        assert payload["job"] == "idle"
        assert payload["allowed_actions"]["load_files"] is True
        assert payload["allowed_actions"]["start_ocr"] is False

        ws.on_files_loaded(True)
        ws.enter_edit()
        ws.start_translation()
        with pytest.raises(InvalidStateTransitionError) as reocr_exc:
            ws.start_reocr()
        assert reocr_exc.value.job == JobKind.TRANSLATING
        assert reocr_exc.value.allowed_actions["reocr_page"] is False
        assert reocr_exc.value.allowed_actions["cancel_translation"] is True

        ws.finish_translation()
        ws.start_reocr()
        with pytest.raises(InvalidStateTransitionError):
            ws.start_translation()

    def test_idempotent_cancel_and_legacy_flag_sync(self):
        ws = WorkspaceMachine()
        assert ws.request_stop_ocr() is False
        assert ws.request_cancel_translation() is False

        ws.sync_legacy_flag("is_edit_mode", True)
        assert ws.phase == WorkspacePhase.EDITING
        ws.sync_legacy_flag("is_reocr_running", True)
        assert ws.job == JobKind.REOCR_PAGE
        ws.sync_legacy_flag("is_reocr_running", False)
        assert ws.job == JobKind.IDLE


class TestSubMachines:
    def test_runner_state_lifecycle(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "01.png")
        cfg = RuntimeBatchConfig(api_key="test-key-123", model="gemini-2.5-flash", thinking_level="off", num_threads=1)
        gate = threading.Event()

        def _ocr(_path: Path, _cfg: RuntimeBatchConfig):
            gate.wait(timeout=2.0)
            return [{"id": 1, "text": "hello"}]

        runner = OcrBatchRunner([img], cfg, _ocr)
        assert runner.state == RunnerState.IDLE
        runner.start()
        assert runner.state == RunnerState.RUNNING
        runner.pause()
        assert runner.state == RunnerState.PAUSED
        runner.resume(cfg)
        assert runner.state == RunnerState.RUNNING
        gate.set()
        assert runner.wait(timeout=3.0)
        assert runner.state == RunnerState.COMPLETED

    def test_runner_stopped_state(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "01.png")
        cfg = RuntimeBatchConfig(api_key="test-key-123", model="gemini-2.5-flash", thinking_level="off", num_threads=1)
        gate = threading.Event()

        def _ocr(_path: Path, _cfg: RuntimeBatchConfig):
            gate.wait(timeout=2.0)
            return [{"id": 1, "text": "hello"}]

        runner = OcrBatchRunner([img], cfg, _ocr)
        runner.start()
        runner.stop()
        assert runner.state in (RunnerState.STOPPING, RunnerState.STOPPED)
        gate.set()
        time.sleep(0.05)
        assert runner.state == RunnerState.STOPPED

    def test_key_pool_snapshot_never_leaks_raw_keys(self):
        raw_1 = "AIzaSySecretKeyNumberOne0001"
        raw_2 = "AIzaSySecretKeyNumberTwo0002"
        pool = ApiKeyPool([raw_1, raw_2])
        pool.pause_key(raw_2, 15.0)
        pool.disable_key(raw_1, "Invalid key")
        snap = pool.get_status_snapshot("gemini-2.5-flash")
        serialized = json.dumps(snap)
        assert raw_1 not in serialized
        assert raw_2 not in serialized
        assert snap[0]["state"] == KeySlotState.DISABLED.value
        assert snap[1]["state"] == KeySlotState.COOLDOWN.value
        assert snap[1]["cooldown_remaining_sec"] > 0

    def test_updater_status_and_translating_guard(self):
        res = UpdateCheckResult(status=UpdateStatus.UP_TO_DATE, local_build=get_local_build_identity())
        assert res.status == "up_to_date"

        class _DummyUpdater(UpdaterUiMixin):
            is_downloading_update = False
            is_running = False
            is_translating = True
            is_reocr_running = False
            is_edit_mode = False

        ok, reason = _DummyUpdater()._can_run_update()
        assert ok is False
        assert "dịch" in reason.lower()


class TestServerStateAndHttp409:
    def test_server_snapshot_and_http_409_conflict(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "001.png")
        state = ServerAppState(config_file=tmp_path / "cfg.json", checkpoints_dir=tmp_path / "cps")
        server = ObyGLocalServer(state=state, dist_dir=tmp_path)
        port = server.start()
        try:
            snap = state.load_paths([str(img)])
            assert snap["phase"] == "ready"
            assert snap["job"]["kind"] == "idle"
            assert snap["allowed_actions"]["enter_edit"] is True

            state.enter_edit_mode(0)
            state.ocr_results[0] = [{"id": 1, "text": "テスト"}]
            state.update_config({"api_key": "AIzaDummyKeyForTest"})

            # Simulate active translation
            state._workspace.start_translation()

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/edit/page/0/reocr",
                data=b"{}",
                method="POST",
                headers={"X-ObyG-Token": server.token, "Content-Type": "application/json"},
            )
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req)
            assert err.value.code == 409
            body = json.loads(err.value.read().decode("utf-8"))
            assert body["code"] == "INVALID_STATE_TRANSITION"
            assert body["phase"] == "editing"
            assert body["job"] == "translating"
            assert body["allowed_actions"]["cancel_translation"] is True
            assert body["allowed_actions"]["reocr_page"] is False

            # cancel_translation updates status_text & transitions to translate_cancelling
            cancel_res = state.cancel_translation()
            assert cancel_res == {"cancelling": True}
            assert state._workspace.job == JobKind.TRANSLATE_CANCELLING
            assert "hủy" in state.status_text.lower()
        finally:
            server.stop()

    def test_batch_ocr_post_orchestration_enters_edit_mode_on_backend(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "001.png")
        state = ServerAppState(config_file=tmp_path / "cfg.json", checkpoints_dir=tmp_path / "cps")
        state.load_paths([str(img)])
        state.update_config({"api_key": "AIzaDummyKeyForTest", "translation_mode": "none"})

        with patch.object(state, "_ocr_single_page", return_value=[{"id": 1, "text": "こんにちは"}]):
            state.start_batch_ocr()
            assert state._runner is not None
            assert state._runner.wait(timeout=3.0)
            # Wait briefly for _on_complete callback to finish
            deadline = time.time() + 2.0
            while state.is_running and time.time() < deadline:
                time.sleep(0.02)
        assert state.is_edit_mode is True
        assert state._workspace.phase == WorkspacePhase.EDITING
        assert state._workspace.job == JobKind.IDLE
