from __future__ import annotations

from pathlib import Path

import pytest

from ObyG.workspace.checkpoints import (
    FOLDER_CHECKPOINT_FILENAME,
    build_checkpoint_path,
    build_folder_checkpoint_path,
    find_portable_checkpoint_for_txt,
    list_saved_checkpoints,
    load_checkpoint,
    load_external_checkpoint_paths,
    register_external_checkpoint,
    rename_checkpoint,
    resolve_chapter_checkpoint,
    save_checkpoint,
    save_checkpoint_with_backup,
    unregister_external_checkpoint,
)


def _sample_pages() -> dict[str, list[dict[str, object]]]:
    return {
        "001.png": [{"id": 1, "text": "こんにちは", "vi_text": "Xin chào", "box_2d": [10, 10, 100, 100]}],
    }


def test_build_folder_checkpoint_path_uses_fixed_filename(tmp_path: Path) -> None:
    chapter_dir = tmp_path / "manga" / "ch01"
    assert build_folder_checkpoint_path(chapter_dir) == chapter_dir / FOLDER_CHECKPOINT_FILENAME


def test_save_checkpoint_with_backup_writes_both_with_same_timestamp(tmp_path: Path) -> None:
    ocr_dir = tmp_path / "ch01"
    app_dir = tmp_path / "app_cp"
    primary = build_folder_checkpoint_path(ocr_dir)
    backup = build_checkpoint_path(app_dir, ocr_dir)

    ok = save_checkpoint_with_backup(
        primary,
        _sample_pages(),
        backup_file=backup,
        source_dir=str(ocr_dir),
        chapter_name="Chương 1",
    )
    assert ok is True
    assert primary.exists()
    assert backup.exists()

    cp_primary = load_checkpoint(primary)
    cp_backup = load_checkpoint(backup)
    assert cp_primary.chapter_name == "Chương 1"
    assert cp_backup.chapter_name == "Chương 1"
    assert cp_primary.updated_at == cp_backup.updated_at
    assert cp_primary.pages == cp_backup.pages


def test_external_registry_register_load_and_unregister(tmp_path: Path) -> None:
    reg_file = tmp_path / "external_checkpoints.json"
    cp1 = tmp_path / "ch1" / FOLDER_CHECKPOINT_FILENAME
    cp2 = tmp_path / "ch2" / FOLDER_CHECKPOINT_FILENAME
    cp1.parent.mkdir(parents=True)
    cp2.parent.mkdir(parents=True)
    save_checkpoint(cp1, _sample_pages(), source_dir=str(cp1.parent))
    save_checkpoint(cp2, _sample_pages(), source_dir=str(cp2.parent))

    register_external_checkpoint(reg_file, cp1)
    register_external_checkpoint(reg_file, cp1)  # idempotent
    register_external_checkpoint(reg_file, cp2)
    loaded = load_external_checkpoint_paths(reg_file)
    assert loaded == [cp1.resolve(), cp2.resolve()]

    unregister_external_checkpoint(reg_file, cp1)
    assert load_external_checkpoint_paths(reg_file) == [cp2.resolve()]


def test_list_saved_checkpoints_deduplicates_paired_folder_and_backup(tmp_path: Path) -> None:
    app_dir = tmp_path / "checkpoints"
    reg_file = tmp_path / "external_checkpoints.json"
    ocr_dir = tmp_path / "ch01"
    ocr_dir.mkdir()

    primary = build_folder_checkpoint_path(ocr_dir)
    backup = build_checkpoint_path(app_dir, ocr_dir)
    save_checkpoint_with_backup(
        primary,
        _sample_pages(),
        backup_file=backup,
        source_dir=str(ocr_dir),
        chapter_name="Chap 1",
    )
    register_external_checkpoint(reg_file, primary)

    # Also add an app-only checkpoint
    other_dir = tmp_path / "ch02"
    other_dir.mkdir()
    app_only = build_checkpoint_path(app_dir, other_dir)
    save_checkpoint(app_only, _sample_pages(), source_dir=str(other_dir), chapter_name="Chap 2")

    summaries = list_saved_checkpoints(app_dir, external_registry_file=reg_file)
    assert len(summaries) == 2

    by_name = {s.chapter_name: s for s in summaries}
    assert by_name["Chap 1"].storage_kind == "ocr_folder_with_backup"
    assert by_name["Chap 1"].checkpoint_file == primary.resolve()
    assert by_name["Chap 1"].backup_file == backup.resolve()

    assert by_name["Chap 2"].storage_kind == "app"
    assert by_name["Chap 2"].backup_file is None


def test_list_saved_checkpoints_picks_newer_backup_when_folder_missing(tmp_path: Path) -> None:
    app_dir = tmp_path / "checkpoints"
    reg_file = tmp_path / "external_checkpoints.json"
    ocr_dir = tmp_path / "ch01"
    ocr_dir.mkdir()

    primary = build_folder_checkpoint_path(ocr_dir)
    backup = build_checkpoint_path(app_dir, ocr_dir)
    save_checkpoint_with_backup(
        primary,
        _sample_pages(),
        backup_file=backup,
        source_dir=str(ocr_dir),
        chapter_name="Chap 1",
    )
    register_external_checkpoint(reg_file, primary)

    # Remove folder copy -> backup remains and shows as app
    primary.unlink()
    summaries = list_saved_checkpoints(app_dir, external_registry_file=reg_file)
    assert len(summaries) == 1
    assert summaries[0].checkpoint_file == backup
    assert summaries[0].storage_kind == "app"


def test_resolve_chapter_checkpoint_prefers_newer_copy(tmp_path: Path) -> None:
    app_dir = tmp_path / "checkpoints"
    ocr_dir = tmp_path / "ch01"
    ocr_dir.mkdir()

    folder_cp = build_folder_checkpoint_path(ocr_dir)
    app_cp = build_checkpoint_path(app_dir, ocr_dir)

    save_checkpoint(app_cp, _sample_pages(), source_dir=str(ocr_dir), updated_at="2026-12-13T10:00:00")
    save_checkpoint(folder_cp, _sample_pages(), source_dir=str(ocr_dir), updated_at="2026-12-13T10:05:00")
    resolved_primary, resolved_backup = resolve_chapter_checkpoint(app_dir, ocr_dir)
    assert resolved_primary == folder_cp
    assert resolved_backup == app_cp

    # If app copy is newer, pick app copy as primary
    save_checkpoint(app_cp, _sample_pages(), source_dir=str(ocr_dir), updated_at="2026-12-13T10:10:00")
    resolved_primary2, resolved_backup2 = resolve_chapter_checkpoint(app_dir, ocr_dir)
    assert resolved_primary2 == app_cp
    assert resolved_backup2 == folder_cp


def test_find_portable_checkpoint_for_txt_finds_sibling_first(tmp_path: Path) -> None:
    app_dir = tmp_path / "checkpoints"
    portable_dir = tmp_path / "portable"
    portable_dir.mkdir()
    txt_file = portable_dir / "ch01.txt"
    txt_file.write_text("/001.png\nhello\n", encoding="utf-8")

    sibling_cp = portable_dir / FOLDER_CHECKPOINT_FILENAME
    save_checkpoint(sibling_cp, _sample_pages(), source_dir=str(portable_dir))

    found = find_portable_checkpoint_for_txt(app_dir, txt_file)
    assert found == sibling_cp


def test_rename_checkpoint_allows_external_and_syncs_backup(tmp_path: Path) -> None:
    app_dir = tmp_path / "checkpoints"
    ocr_dir = tmp_path / "ch01"
    ocr_dir.mkdir()
    primary = build_folder_checkpoint_path(ocr_dir)
    backup = build_checkpoint_path(app_dir, ocr_dir)
    save_checkpoint_with_backup(
        primary,
        _sample_pages(),
        backup_file=backup,
        source_dir=str(ocr_dir),
        chapter_name="Old Name",
    )

    updated = rename_checkpoint(primary, "New Name", backup_file=backup)
    assert updated.chapter_name == "New Name"
    assert load_checkpoint(primary).chapter_name == "New Name"
    assert load_checkpoint(backup).chapter_name == "New Name"


def _make_dummy_png(path: Path) -> None:
    # Minimal 1x1 valid PNG
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_server_state_ocr_folder_mode_saves_dual_and_deletes_both(tmp_path: Path) -> None:
    from ObyG.server.state import ServerAppState

    cfg_file = tmp_path / "ObyG_Data" / "config.json"
    cp_dir = tmp_path / "ObyG_Data" / "checkpoints"
    img_dir = tmp_path / "manga" / "ch01"
    img_dir.mkdir(parents=True)
    _make_dummy_png(img_dir / "001.png")
    (img_dir / "ch01.txt").write_text("/001.png\nhello\n", encoding="utf-8")

    state = ServerAppState(config_file=cfg_file, checkpoints_dir=cp_dir)
    state.update_config({"checkpoint_storage_mode": "ocr_folder"})
    state.load_paths([str(img_dir)])
    state.ocr_results[0] = [{"id": 1, "text": "hello", "box_2d": [1, 1, 10, 10]}]
    state._edit.persist_checkpoint()

    folder_cp = img_dir / FOLDER_CHECKPOINT_FILENAME
    app_backup = build_checkpoint_path(cp_dir, img_dir)
    assert folder_cp.exists()
    assert app_backup.exists()

    listed = state.list_checkpoints()
    assert len(listed) == 1
    assert listed[0]["storage_kind"] == "ocr_folder_with_backup"
    assert listed[0]["backup_file"] == str(app_backup.resolve())

    # Delete removes both checkpoint copies, keeps image and .txt
    assert state.delete_checkpoint(listed[0]["checkpoint_file"]) is True
    assert not folder_cp.exists()
    assert not app_backup.exists()
    assert (img_dir / "001.png").exists()
    assert (img_dir / "ch01.txt").exists()


def test_open_copied_folder_checkpoint_with_stale_source_dir_uses_current_folder(tmp_path: Path) -> None:
    from ObyG.server.state import ServerAppState

    cfg_file = tmp_path / "ObyG_Data" / "config.json"
    cp_dir = tmp_path / "ObyG_Data" / "checkpoints"
    copied_dir = tmp_path / "copied_ch01"
    copied_dir.mkdir()
    _make_dummy_png(copied_dir / "001.png")

    cp_file = copied_dir / FOLDER_CHECKPOINT_FILENAME
    save_checkpoint(
        cp_file,
        {"001.png": [{"id": 1, "text": "copied text", "box_2d": [5, 5, 50, 50]}]},
        source_dir="Z:\\NonExistentOldDrive\\OldFolder",
        chapter_name="Copied Chap",
    )

    state = ServerAppState(config_file=cfg_file, checkpoints_dir=cp_dir)
    snap = state.open_checkpoint(str(cp_file))
    assert snap["is_edit_mode"] is True
    assert snap["is_text_only"] is False
    assert snap["files"][0]["has_image"] is True
    assert Path(snap["files"][0]["path"]).resolve() == (copied_dir / "001.png").resolve()


def test_open_checkpoint_without_images_enters_text_only_and_attaches_folder(tmp_path: Path) -> None:
    from ObyG.server.state import ServerAppState

    cfg_file = tmp_path / "ObyG_Data" / "config.json"
    cp_dir = tmp_path / "ObyG_Data" / "checkpoints"
    portable_dir = tmp_path / "text_only_folder"
    portable_dir.mkdir()

    cp_file = portable_dir / FOLDER_CHECKPOINT_FILENAME
    save_checkpoint(
        cp_file,
        {
            "001.png": [{"id": 1, "text": "line 1", "vi_text": "dòng 1", "box_2d": [1, 1, 20, 20]}],
            "002.png": [{"id": 1, "text": "line 2", "vi_text": "dòng 2"}],
        },
        source_dir="Z:\\Missing\\Dir",
        chapter_name="Text Only",
    )

    state = ServerAppState(config_file=cfg_file, checkpoints_dir=cp_dir)
    snap = state.open_checkpoint(str(cp_file))
    assert snap["is_edit_mode"] is True
    assert snap["is_text_only"] is True
    assert [f["has_image"] for f in snap["files"]] == [False, False]

    # Re-OCR must fail cleanly in text-only mode
    with pytest.raises(ValueError):
        state.reocr_page(0)

    # Draft export writes .txt into portable_dir
    draft = state.save_draft_export()
    assert all(Path(p).parent == portable_dir for p in draft["paths"])

    # Attach a custom image folder with renamed images matching page count (2 == 2)
    custom_imgs = tmp_path / "renamed_imgs"
    custom_imgs.mkdir()
    _make_dummy_png(custom_imgs / "p_a.png")
    _make_dummy_png(custom_imgs / "p_b.png")
    attached = state.attach_image_folder(str(custom_imgs))
    assert attached["is_text_only"] is False
    assert [f["has_image"] for f in attached["files"]] == [True, True]
    assert state.get_edit_page(0)["items"][0]["text"] == "line 1"
    assert load_checkpoint(cp_file).source_dir == str(custom_imgs)


def test_reopen_txt_without_checkpoint_reconstructs_edit_mode(tmp_path: Path) -> None:
    from ObyG.server.state import ServerAppState

    cfg_file = tmp_path / "ObyG_Data" / "config.json"
    cp_dir = tmp_path / "ObyG_Data" / "checkpoints"
    txt_dir = tmp_path / "only_txt"
    txt_dir.mkdir()
    txt_file = txt_dir / "ch99.txt"
    txt_file.write_text("/001.png\nこんにちは\n\n\n/002.png\nさようなら\n", encoding="utf-8")

    state = ServerAppState(config_file=cfg_file, checkpoints_dir=cp_dir)
    snap = state.load_paths([str(txt_file)])
    assert snap["is_edit_mode"] is True
    assert snap["is_text_only"] is True
    assert len(snap["files"]) == 2
    assert state.get_edit_page(0)["items"][0]["text"] == "こんにちは"
    assert state.get_edit_page(1)["items"][0]["text"] == "さようなら"


def test_handle_dropped_paths_routes_by_workspace_state(tmp_path: Path) -> None:
    from ObyG.desktop import handle_dropped_paths
    from ObyG.server.state import ServerAppState
    from ObyG.workspace.state import JobKind

    cfg_file = tmp_path / "ObyG_Data" / "config.json"
    cp_dir = tmp_path / "ObyG_Data" / "checkpoints"
    img_dir = tmp_path / "ch01"
    img_dir.mkdir()
    _make_dummy_png(img_dir / "001.png")

    state = ServerAppState(config_file=cfg_file, checkpoints_dir=cp_dir)

    # 1. Setup/Empty -> loads immediately
    assert handle_dropped_paths(state, [str(img_dir)]) == "loaded"
    assert len(state.image_files) == 1

    # 2. Edit Mode with images -> requires confirmation
    state.ocr_results[0] = [{"id": 1, "text": "keep"}]
    state.enter_edit_mode(0)
    other_dir = tmp_path / "ch02"
    other_dir.mkdir()
    _make_dummy_png(other_dir / "002.png")
    assert handle_dropped_paths(state, [str(other_dir)]) == "confirm_required"
    assert Path(state.image_files[0]).parent == img_dir

    # 3. Edit Mode text-only + dropped image folder -> attaches image folder
    txt_dir = tmp_path / "txt_only"
    txt_dir.mkdir()
    txt_file = txt_dir / "ch03.txt"
    txt_file.write_text("/001.png\nhello\n", encoding="utf-8")
    state.load_paths([str(txt_file)])
    assert state.get_snapshot()["is_text_only"] is True
    assert handle_dropped_paths(state, [str(img_dir)]) == "attached"
    assert state.get_snapshot()["is_text_only"] is False

    # 4. Active job -> busy
    state._workspace.job = JobKind.OCR_RUNNING
    assert handle_dropped_paths(state, [str(other_dir)]) == "busy"


def test_checkpoint_store_roundtrip_probe_rename_and_delete(tmp_path: Path) -> None:
    import os
    from ObyG.workspace.checkpoints import CheckpointStore

    cp_dir = tmp_path / "app" / "checkpoints"
    store = CheckpointStore(cp_dir)

    chapter_dir = tmp_path / "ch_store"
    chapter_dir.mkdir()
    primary, backup = store.storage_paths(chapter_dir, "ocr_folder")
    assert primary == chapter_dir / FOLDER_CHECKPOINT_FILENAME
    assert backup is not None

    pages = {"001.png": [{"id": 1, "text": "元の文", "vi_text": "bản gốc"}]}
    assert store.save(primary, pages, backup_file=backup, source_dir=str(chapter_dir), chapter_name="ChStore")
    assert store.can_reopen(chapter_dir)

    probed = store.probe_folder(chapter_dir)
    assert probed == [("json", primary)]

    listed = store.list()
    assert len(listed) == 1
    assert listed[0].storage_kind == "ocr_folder_with_backup"

    renamed = store.rename(primary, "New Name")
    assert renamed.chapter_name == "New Name"

    txt_file = chapter_dir / "ch_store.txt"
    txt_file.write_text("/001.png\nJP: 元の文\nVI: đã sửa trên txt\n", encoding="utf-8")
    os.utime(txt_file, (primary.stat().st_mtime + 10, primary.stat().st_mtime + 10))
    opened = store.open_txt(txt_file, storage_mode="ocr_folder")
    assert opened.reconstructed is False
    assert opened.checkpoint.pages["001.png"][0]["vi_text"] == "đã sửa trên txt"

    assert store.delete(primary) is True
    assert not primary.exists()
    assert not backup.exists()
    assert store.list() == []


def test_checkpoint_store_open_checkpoint_pairing_and_cache(tmp_path: Path) -> None:
    import os
    from unittest.mock import patch
    from ObyG.workspace.checkpoints import CheckpointStore, load_checkpoint_summary

    cp_dir = tmp_path / "app" / "checkpoints"
    store = CheckpointStore(cp_dir)
    chapter_dir = tmp_path / "ch_pair"
    chapter_dir.mkdir()
    folder_cp, app_cp = store.storage_paths(chapter_dir, "ocr_folder")
    assert app_cp is not None

    store.save(
        folder_cp,
        {"001.png": [{"id": 1, "text": "older"}]},
        backup_file=app_cp,
        source_dir=str(chapter_dir),
        chapter_name="Pair",
    )
    # Make app copy newer than folder copy
    store.save(
        app_cp,
        {"001.png": [{"id": 1, "text": "newer_in_app"}]},
        source_dir=str(chapter_dir),
        chapter_name="Pair",
    )
    os.utime(app_cp, (folder_cp.stat().st_mtime + 20, folder_cp.stat().st_mtime + 20))

    # 1) Opening external folder copy still prefers newer app backup and keeps backup_file
    opened_ext = store.open_checkpoint(folder_cp, storage_mode="ocr_folder")
    assert opened_ext.checkpoint.pages["001.png"][0]["text"] == "newer_in_app"
    assert opened_ext.backup_file == app_cp

    # 2) Opening app primary when folder copy exists preserves folder copy as backup_file
    opened_app = store.open_checkpoint(app_cp, storage_mode="ocr_folder")
    assert opened_app.primary_file == app_cp.resolve()
    assert opened_app.backup_file == folder_cp

    # 3) resolve_existing uses CheckpointStore._meta_cache instead of re-parsing unchanged files
    first = store.resolve_existing(chapter_dir)
    assert first == (app_cp, folder_cp)
    with patch(
        "ObyG.workspace.checkpoints.load_checkpoint_summary",
        side_effect=AssertionError("should hit _meta_cache"),
    ):
        second = store.resolve_existing(chapter_dir)
        assert second == (app_cp, folder_cp)
    assert load_checkpoint_summary(app_cp) is not None


