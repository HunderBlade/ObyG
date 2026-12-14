from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
from pathlib import Path
import queue
from unittest.mock import patch

from ObyG.editor.txt_import import find_bilingual_pair_files, parse_exported_txt
from ObyG.ocr.batch_runner import OcrBatchRunner, PageResult
from ObyG.server.http_server import ObyGLocalServer
from ObyG.server.state import ServerAppState
from ObyG.translation.translator import TranslationResult
from ObyG.workspace.config import RuntimeBatchConfig, write_text_atomic
from ObyG.workspace.state import JobKind


def test_validate_config_preserves_language_direction_and_sfx() -> None:
    cfg = RuntimeBatchConfig(
        api_key="test-key",
        model="gemini-2.5-flash",
        thinking_level="minimal",
        num_threads=2,
        supports_thinking=True,
        source_language="en",
        reading_direction="ltr",
        include_sfx=True,
    )
    validated = OcrBatchRunner._validate_config(cfg)
    assert validated.source_language == "en"
    assert validated.reading_direction == "ltr"
    assert validated.include_sfx is True


def test_standalone_vi_txt_does_not_self_pair(tmp_path: Path) -> None:
    vi_file = tmp_path / "ch01_vi.txt"
    vi_file.write_text("/001.png\nXin chào\n", encoding="utf-8")

    assert find_bilingual_pair_files(vi_file) is None
    parsed = parse_exported_txt(vi_file)
    assert parsed.has_translation is True
    assert parsed.pages["001.png"][0]["text"] == ""
    assert parsed.pages["001.png"][0]["vi_text"] == "Xin chào"


def test_translation_service_reports_error_message_instead_of_success(tmp_path: Path) -> None:
    state = ServerAppState(
        config_file=tmp_path / "config.json",
        checkpoints_dir=tmp_path / "checkpoints",
    )
    img = tmp_path / "001.png"
    img.write_bytes(b"png")
    state.update_config({"api_key": "test-key", "source_language": "jp", "translation_mode": "after"})
    state.load_paths([str(img)])
    state.doc.set_page_ocr_result(0, [{"id": 1, "text": "こんにちは"}])
    state._workspace.has_ocr_results = True
    state._workspace.enter_edit()

    logs: list[str] = []
    orig_log = state.log
    state.log = lambda msg, clear=False: (logs.append(msg), orig_log(msg, clear=clear))

    fake_res = TranslationResult(
        translations={},
        completed_pages=set(),
        failed_pages={0},
        error_message="429 Quota exceeded",
    )
    with (
        patch("ObyG.server.translation_service.create_genai_client", return_value=object()),
        patch("ObyG.server.translation_service.translate_chapter", return_value=fake_res),
    ):
        state.start_translation(scope="chapter")
        import time
        deadline = time.monotonic() + 3.0
        while state._workspace.job != JobKind.IDLE and time.monotonic() < deadline:
            time.sleep(0.02)

    assert "Lỗi dịch" in state.status_text
    assert any("429 Quota exceeded" in m for m in logs)


def test_ocr_service_ignores_stale_runner_callbacks_after_cancel(tmp_path: Path) -> None:
    state = ServerAppState(
        config_file=tmp_path / "config.json",
        checkpoints_dir=tmp_path / "checkpoints",
    )
    img_dir = tmp_path / "ch01"
    img_dir.mkdir()
    img1 = img_dir / "001.png"
    img1.write_bytes(b"png")
    state.update_config({"ocr_api_keys": ["secondary-only-key"], "api_key": ""})
    state.load_paths([str(img1)])

    captured: dict[str, object] = {}

    class _FakeRunner:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def start(self) -> None:
            pass

        def stop(self) -> None:
            pass

    with patch("ObyG.server.ocr_service.OcrBatchRunner", _FakeRunner):
        state.start_batch_ocr()
        assert state._workspace.job == JobKind.OCR_RUNNING
        state.cancel_ocr()
        assert state._workspace.job == JobKind.IDLE

        # Simulate stale worker callbacks firing after cancellation
        stale_res = PageResult(
            page_index=0,
            filename="001.png",
            items=[{"id": 1, "text": "stale"}],
            attempts=1,
            elapsed_sec=0.1,
        )
        captured["on_page_completed"](stale_res)
        captured["on_complete"]({0: stale_res})

    assert state.ocr_results == {}
    assert state._workspace.job == JobKind.IDLE


def test_publish_handles_full_queue_without_raising(tmp_path: Path) -> None:
    state = ServerAppState(
        config_file=tmp_path / "config.json",
        checkpoints_dir=tmp_path / "checkpoints",
    )
    sub_q = state.subscribe()
    for i in range(256):
        sub_q.put_nowait(("tick", {"i": i}))

    with patch.object(sub_q, "put_nowait", side_effect=[queue.Full(), queue.Full()]):
        state.publish("tick", {"i": 999})


def test_write_text_atomic_concurrent_writes(tmp_path: Path) -> None:
    target = tmp_path / "checkpoint.json"
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(write_text_atomic, target, f'{{"v": {i}}}') for i in range(32)]
        for fut in futs:
            fut.result()
    assert target.is_file()


def test_http_server_rejects_foreign_host_header(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html><head></head><body>ok</body></html>", encoding="utf-8")
    state = ServerAppState(
        config_file=tmp_path / "config.json",
        checkpoints_dir=tmp_path / "checkpoints",
    )
    srv = ObyGLocalServer(state, dist_dir=dist_dir)
    port = srv.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.putrequest("GET", "/", skip_host=True)
        conn.putheader("Host", "evil.example:80")
        conn.endheaders()
        resp = conn.getresponse()
        assert resp.status == 403
        conn.close()
    finally:
        srv.stop()


def test_partial_batch_ocr_strips_furigana_on_page_completed(tmp_path: Path) -> None:
    from ObyG.ocr.batch_runner import PageResult

    img = tmp_path / "001.png"
    img.write_bytes(b"fake")
    state = ServerAppState(
        config_file=tmp_path / "config.json",
        checkpoints_dir=tmp_path / "checkpoints",
    )
    state.update_config({"api_key": "test-key", "source_language": "jp"})
    state.load_paths([str(img)])

    captured: dict[str, object] = {}

    class _FakeRunner:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def start(self):
            pass

    with patch("ObyG.server.ocr_service.OcrBatchRunner", _FakeRunner):
        state.start_batch_ocr()
        on_page_completed = captured["on_page_completed"]
        on_page_completed(
            PageResult(
                page_index=0,
                filename="001.png",
                items=[{"id": 1, "text": "漢字《かんじ》だ", "box_2d": [0, 0, 10, 10]}],
                attempts=1,
                elapsed_sec=0.1,
            )
        )
        state.cancel_ocr()

    assert state.ocr_results[0][0]["text"] == "漢字だ"
    assert state.doc.with_furigana(0, state.ocr_results[0])[0]["text"] == "漢字《かんじ》だ"


def test_start_batch_ocr_aborts_if_cancelled_before_runner_start(tmp_path: Path) -> None:
    img = tmp_path / "001.png"
    img.write_bytes(b"fake")
    state = ServerAppState(
        config_file=tmp_path / "config.json",
        checkpoints_dir=tmp_path / "checkpoints",
    )
    state.update_config({"api_key": "test-key"})
    state.load_paths([str(img)])

    started_calls: list[bool] = []

    class _RacingRunner:
        def __init__(self, **kwargs):
            state.cancel_ocr()

        def start(self):
            started_calls.append(True)

    with patch("ObyG.server.ocr_service.OcrBatchRunner", _RacingRunner):
        res = state.start_batch_ocr()

    assert res == {"started": False}
    assert started_calls == []
    assert state._runner is None
