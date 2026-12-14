from __future__ import annotations

from pathlib import Path

from ObyG.editor.export import (
    format_chapter_export_text,
    format_chapter_interleaved_export_text,
)
from ObyG.editor.txt_import import parse_exported_txt, sync_checkpoint_with_txt
from ObyG.workspace.checkpoints import BatchCheckpoint


def test_parse_monolingual_txt_round_trip(tmp_path: Path) -> None:
    files = [tmp_path / "001.png", tmp_path / "002.png", tmp_path / "003.png"]
    results = {
        0: [{"id": 1, "text": "おはよう"}, {"id": 2, "text": "元気？"}],
        1: [],
        2: [{"id": 1, "text": "またね"}],
    }
    txt = format_chapter_export_text(files, results, field="text")
    txt_file = tmp_path / "ch01.txt"
    txt_file.write_text(txt, encoding="utf-8")

    parsed = parse_exported_txt(txt_file)
    assert list(parsed.pages.keys()) == ["001.png", "002.png", "003.png"]
    assert [it["text"] for it in parsed.pages["001.png"]] == ["おはよう", "元気？"]
    assert parsed.pages["002.png"] == []
    assert [it["text"] for it in parsed.pages["003.png"]] == ["またね"]
    assert parsed.has_translation is False


def test_parse_interleaved_bilingual_txt_round_trip(tmp_path: Path) -> None:
    files = [tmp_path / "001.png", tmp_path / "002.png"]
    results = {
        0: [
            {"id": 1, "text": "行くぞ", "vi_text": "Đi thôi"},
            {"id": 2, "text": "待って", "vi_text": "Đợi đã"},
        ],
        1: [
            {"id": 1, "text": "やった", "vi_text": ""},
        ],
    }
    txt = format_chapter_interleaved_export_text(
        files,
        results,
        jp_prefix="// ",
        vi_prefix="",
        pair_separator="blank",
        include_line_numbers=True,
    )
    txt_file = tmp_path / "ch01_bilingual.txt"
    txt_file.write_text(txt, encoding="utf-8")

    parsed = parse_exported_txt(
        txt_file,
        jp_prefix="// ",
        vi_prefix="",
        pair_separator="blank",
        include_line_numbers=True,
    )
    assert parsed.has_translation is True
    assert parsed.pages["001.png"] == [
        {"id": 1, "text": "行くぞ", "vi_text": "Đi thôi"},
        {"id": 2, "text": "待って", "vi_text": "Đợi đã"},
    ]
    assert parsed.pages["002.png"] == [
        {"id": 1, "text": "やった"},
    ]


def test_parse_paired_separate_bilingual_txt_files(tmp_path: Path) -> None:
    files = [tmp_path / "001.png", tmp_path / "002.png"]
    results = {
        0: [
            {"id": 1, "text": "こんにちは", "vi_text": "Xin chào"},
            {"id": 2, "text": "ありがとう", "vi_text": "Cảm ơn"},
        ],
        1: [
            {"id": 1, "text": "さようなら", "vi_text": "Tạm biệt"},
        ],
    }
    jp_path = tmp_path / "ch01_jap.txt"
    vi_path = tmp_path / "ch01_vi.txt"
    jp_path.write_text(format_chapter_export_text(files, results, field="text"), encoding="utf-8")
    vi_path.write_text(format_chapter_export_text(files, results, field="vi_text"), encoding="utf-8")

    # Opening either _jap.txt or _vi.txt merges both
    for target in (jp_path, vi_path):
        parsed = parse_exported_txt(target)
        assert parsed.has_translation is True
        assert parsed.pages["001.png"] == [
            {"id": 1, "text": "こんにちは", "vi_text": "Xin chào"},
            {"id": 2, "text": "ありがとう", "vi_text": "Cảm ơn"},
        ]
        assert parsed.pages["002.png"] == [
            {"id": 1, "text": "さようなら", "vi_text": "Tạm biệt"},
        ]


def test_sync_checkpoint_with_txt_updates_matching_pages_and_warns_on_mismatch(tmp_path: Path) -> None:
    cp = BatchCheckpoint(
        pages={
            "001.png": [
                {"id": 1, "text": "old1", "vi_text": "cũ1", "box_2d": [10, 20, 30, 40]},
                {"id": 2, "text": "old2", "vi_text": "cũ2", "box_2d": [50, 60, 70, 80]},
            ],
            "002.png": [
                {"id": 1, "text": "keep_me", "vi_text": "giữ", "box_2d": [11, 22, 33, 44]},
            ],
        },
        source_dir=str(tmp_path),
        chapter_name="ch01",
    )
    txt_file = tmp_path / "ch01_bilingual.txt"
    txt_file.write_text(
        "/001.png\n// new1\nmới1\n\n// new2\nmới2\n\n\n/002.png\n// extra1\nthêm1\n\n// extra2\nthêm2\n",
        encoding="utf-8",
    )
    parsed = parse_exported_txt(txt_file)
    merged_pages, warnings = sync_checkpoint_with_txt(cp, parsed)

    # Page 001.png has matching count (2 == 2): text/vi_text updated, box_2d preserved!
    assert merged_pages["001.png"] == [
        {"id": 1, "text": "new1", "vi_text": "mới1", "box_2d": [10, 20, 30, 40]},
        {"id": 2, "text": "new2", "vi_text": "mới2", "box_2d": [50, 60, 70, 80]},
    ]
    # Page 002.png has mismatched count (1 != 2): checkpoint page preserved + warning!
    assert merged_pages["002.png"] == cp.pages["002.png"]
    assert len(warnings) == 1
    assert "002.png" in warnings[0]
