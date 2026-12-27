import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from ObyG.ocr.page_ocr import ocr_page, ocr_regions
from ObyG.workspace.config import RuntimeBatchConfig


def _cfg(*, include_sfx: bool = False) -> RuntimeBatchConfig:
    return RuntimeBatchConfig(
        api_key="test",
        ocr_api_keys=("test",),
        api_mode="aistudio",
        model="gemini-2.5-flash",
        thinking_level="minimal",
        supports_thinking=True,
        num_threads=1,
        prompt_mode="manga_jp_en",
        source_language="jp",
        reading_direction="rtl",
        include_sfx=include_sfx,
    )


def test_ocr_page_runs_local_detector_once_on_empty_page(tmp_path: Path) -> None:
    img_path = tmp_path / "blank.png"
    Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

    calls: list[int] = []

    def _fake_local(*args, **kwargs):
        calls.append(1)
        return []

    def _fake_generate(contents, schema):
        return json.dumps([{"text": "テスト", "box_2d": [100, 100, 200, 200]}])

    with (
        patch("ObyG.ocr.page_ocr.local_detector_supported", return_value=True),
        patch("ObyG.ocr.page_ocr.build_local_ocr_requests", side_effect=_fake_local),
        patch("ObyG.ocr.page_ocr.refine_boxes_with_ink", side_effect=lambda _p, items: items),
    ):
        items = ocr_page(img_path, _cfg(), _fake_generate)

    assert len(calls) == 1
    assert items == [{"id": 1, "text": "テスト", "box_2d": [100, 100, 200, 200]}]


def test_ocr_page_retries_once_when_box_2d_invalid(tmp_path: Path) -> None:
    img_path = tmp_path / "page.png"
    Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

    attempts = {"n": 0}
    logs: list[str] = []

    def _fake_generate(contents, schema):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return json.dumps([{"text": "bad", "box_2d": [0, 0, 0, 0]}])
        return json.dumps([{"text": "good", "box_2d": [10, 10, 100, 100]}])

    with (
        patch("ObyG.ocr.page_ocr.local_detector_supported", return_value=False),
        patch("ObyG.ocr.page_ocr.refine_boxes_with_ink", side_effect=lambda _p, items: items),
    ):
        items = ocr_page(img_path, _cfg(), _fake_generate, log=logs.append)

    assert attempts["n"] == 2
    assert len(logs) == 1
    assert items[0]["text"] == "good"


def test_ocr_regions_multi_batch_fallback_and_sfx_strip(tmp_path: Path) -> None:
    img_path = tmp_path / "page.png"
    Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

    call_idx = {"n": 0}

    def _fake_generate(contents, schema):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            # Batch returns region 1 only; region 2 triggers per-region fallback
            return json.dumps([{"region_index": 1, "texts": ["[SFX] ドン", "台詞"]}])
        return json.dumps(["[SFX] バキッ"])

    items = ocr_regions(
        img_path,
        [[10, 10, 100, 100], [200, 200, 300, 300]],
        _cfg(include_sfx=False),
        _fake_generate,
    )
    assert call_idx["n"] == 2
    assert [it["text"] for it in items] == ["ドン", "台詞", "バキッ"]


def test_ocr_page_local_som_raises_when_json_stays_invalid(tmp_path: Path) -> None:
    import pytest

    from ObyG.ocr.local_ocr_pipeline import LocalOcrRequest

    img_path = tmp_path / "broken.png"
    Image.new("RGB", (400, 600), (255, 255, 255)).save(img_path)

    req = LocalOcrRequest(
        contents=["prompt"],
        schema=object,
        parse=lambda _raw: ([], True),
        boxes=[],
    )
    attempts = {"n": 0}

    def _fake_generate(contents, schema):
        attempts["n"] += 1
        return "{broken json"

    with (
        patch("ObyG.ocr.page_ocr.local_detector_supported", return_value=True),
        patch("ObyG.ocr.page_ocr.build_local_ocr_requests", return_value=[req]),
    ):
        with pytest.raises(ValueError, match="Invalid JSON"):
            ocr_page(img_path, _cfg(), _fake_generate)

    assert attempts["n"] == 2
