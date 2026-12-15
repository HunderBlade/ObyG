from pathlib import Path

from ObyG.editor.document import ChapterDocument


def test_chapter_document_ocr_furigana_and_history(tmp_path: Path) -> None:
    doc = ChapterDocument()
    p1 = tmp_path / "001.png"
    p2 = tmp_path / "002.png"
    doc.reset_for_images([p1, p2])

    cleaned = doc.set_page_ocr_result(0, [{"id": 1, "text": "漢字《かんじ》"}])
    assert cleaned == [{"id": 1, "text": "漢字"}]
    assert doc.original_ocr_results[0] == [{"id": 1, "text": "漢字"}]

    with_ruby = doc.attach_ruby_field(0, doc.ocr_results[0])
    assert with_ruby[0]["ruby_text"] == "漢字《かんじ》"

    doc.update_page_items(0, [{"id": 1, "text": "修正"}], selected_row=0)
    assert doc.ocr_results[0][0]["text"] == "修正"

    items, _, hist = doc.undo(0)
    assert items[0]["text"] == "漢字"
    assert hist.can_redo is True

    items, _, _ = doc.redo(0)
    assert items[0]["text"] == "修正"

    doc.apply_page_translation(0, ["Sửa"])
    assert doc.ocr_results[0][0]["vi_text"] == "Sửa"
    assert 0 not in doc.edit_histories

    reset_items, _ = doc.reset_page(0)
    assert reset_items[0]["text"] == "漢字"


def test_chapter_document_attach_image_folder_partial_and_full_remap(tmp_path: Path) -> None:
    doc = ChapterDocument()
    doc.load_from_checkpoint(
        [Path("a/002.png"), Path("a/001.png")],
        [False, False],
        {
            0: [{"id": 1, "text": "page two"}],
            1: [{"id": 1, "text": "page one"}],
        },
    )
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    f1 = img_dir / "001.png"
    f2 = img_dir / "002.png"
    matched, total = doc.attach_image_folder([f1, f2])
    assert (matched, total) == (2, 2)
    assert doc.image_files == [f1, f2]
    assert doc.ocr_results[0][0]["text"] == "page one"
    assert doc.ocr_results[1][0]["text"] == "page two"

    # Partial match keeps unmatched page text-only
    doc2 = ChapterDocument()
    doc2.load_from_checkpoint(
        [Path("001.png"), Path("099.png")],
        [False, False],
        {0: [{"id": 1, "text": "p1"}], 1: [{"id": 1, "text": "p99"}]},
    )
    matched2, total2 = doc2.attach_image_folder([f1])
    assert (matched2, total2) == (1, 2)
    assert doc2.has_page_images == [True, False]
    assert doc2.ocr_results[0][0]["text"] == "p1"
    assert doc2.ocr_results[1][0]["text"] == "p99"


def test_chapter_document_undo_redo_reset_out_of_range_raises(tmp_path: Path) -> None:
    import pytest

    doc = ChapterDocument()
    doc.reset_for_images([tmp_path / "001.png"])

    for fn in (doc.undo, doc.redo, doc.reset_page):
        with pytest.raises(IndexError):
            fn(999)
        with pytest.raises(IndexError):
            fn(-1)

    assert 999 not in doc.ocr_results
    assert 999 not in doc.edit_histories
    assert -1 not in doc.ocr_results
    assert -1 not in doc.edit_histories
