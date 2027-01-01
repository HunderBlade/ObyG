"""Tests for 1-level virtual folders organizing Saved Chapters (Thư mục chương)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import urllib.request

import pytest

from ObyG.server.http_server import ObyGLocalServer
from ObyG.server.state import ServerAppState
from ObyG.workspace.checkpoints import (
    CheckpointStore,
    load_checkpoint,
    save_checkpoint,
    save_checkpoint_with_backup,
)


def _sample_pages(text: str) -> dict[str, list[dict]]:
    return {"001.png": [{"id": 1, "text": text, "vi_text": f"VI: {text}"}]}


def test_save_checkpoint_preserves_existing_folder() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cp_file = Path(tmp) / "ch1.json"
        save_checkpoint(
            cp_file,
            _sample_pages("a"),
            source_dir=tmp,
            chapter_name="Chap 1",
            folder="Blue Lock",
            updated_at="2026-12-30T10:00:00",
        )
        # Subsequent save without folder arg must preserve meta.folder
        save_checkpoint(
            cp_file,
            _sample_pages("b"),
            source_dir=tmp,
            chapter_name="Chap 1",
            updated_at="2026-12-30T10:05:00",
        )
        loaded = load_checkpoint(cp_file)
        assert loaded.folder == "Blue Lock"
        assert loaded.pages["001.png"][0]["text"] == "b"


def test_checkpoint_store_folder_crud_and_backup_sync() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cp_dir = root / "checkpoints"
        cp_dir.mkdir()
        ext_dir = root / "manga" / "ch1"
        ext_dir.mkdir(parents=True)

        store = CheckpointStore(cp_dir)
        ext_cp, backup_cp = store.storage_paths(ext_dir, "ocr_folder")
        assert backup_cp is not None
        save_checkpoint_with_backup(
            ext_cp,
            _sample_pages("ch1"),
            backup_file=backup_cp,
            source_dir=ext_dir,
            chapter_name="Chap 1",
            updated_at="2026-12-30T10:00:00",
        )
        store.register_external(ext_cp)

        app_cp = cp_dir / "ch2_abcdef12.json"
        save_checkpoint(
            app_cp,
            _sample_pages("ch2"),
            source_dir=root / "manga" / "ch2",
            chapter_name="Chap 2",
            updated_at="2026-12-30T10:01:00",
        )

        # Create empty folder & reject case-insensitive duplicate
        folders = store.create_folder("One Piece")
        assert folders == ["One Piece"]
        with pytest.raises(ValueError, match="tồn tại"):
            store.create_folder("one piece")

        # Move both chapters into One Piece (external copy syncs backup and keeps updated_at)
        updated_ext, folders = store.set_folder(ext_cp, "One Piece")
        assert updated_ext.folder == "One Piece"
        assert updated_ext.updated_at == "2026-12-30T10:00:00"
        assert load_checkpoint(backup_cp).folder == "One Piece"
        store.set_folder(app_cp, "One Piece")

        # Rename folder batch-updates chapters & backup copy
        folders, items = store.rename_folder("One Piece", "Đảo Hải Tặc")
        assert folders == ["Đảo Hải Tặc"]
        assert all(it.folder == "Đảo Hải Tặc" for it in items)
        assert load_checkpoint(backup_cp).folder == "Đảo Hải Tặc"
        assert load_checkpoint(ext_cp).folder == "Đảo Hải Tặc"

        # Delete folder unassigns chapters without deleting translations
        folders, items = store.delete_folder("Đảo Hải Tặc")
        assert folders == []
        assert len(items) == 2
        assert all(it.folder == "" for it in items)
        assert load_checkpoint(backup_cp).folder == ""
        assert load_checkpoint(ext_cp).pages["001.png"][0]["text"] == "ch1"

        # Empty folders persist across clear_all
        store.create_folder("Frieren")
        store.clear_all()
        assert store.list() == []
        assert store.list_folders() == ["Frieren"]


def test_http_checkpoint_folders_round_trip() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cp_dir = root / "checkpoints"
        cp_dir.mkdir()
        cp_file = cp_dir / "ch1_11112222.json"
        save_checkpoint(
            cp_file,
            _sample_pages("hello"),
            source_dir=root / "ch1",
            chapter_name="Chap 1",
            updated_at="2026-12-30T12:00:00",
        )

        state = ServerAppState(root / "config.json", cp_dir)
        server = ObyGLocalServer(state, dist_dir=root)
        server.start()
        try:
            headers = {
                "Content-Type": "application/json",
                "X-ObyG-Token": server.token,
            }

            def _get(path: str) -> dict:
                req = urllib.request.Request(
                    f"{server.base_url}{path}",
                    headers={"X-ObyG-Token": server.token},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            def _post(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"{server.base_url}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            initial = _get("/api/checkpoints")
            assert initial["folders"] == []
            assert len(initial["items"]) == 1
            assert initial["items"][0]["folder"] == ""

            created = _post("/api/checkpoints/folders/create", {"name": "Dandadan"})
            assert created["folders"] == ["Dandadan"]

            moved = _post(
                "/api/checkpoints/folder",
                {"checkpoint_file": str(cp_file), "folder": "Dandadan"},
            )
            assert moved["item"]["folder"] == "Dandadan"

            renamed = _post(
                "/api/checkpoints/folders/rename",
                {"old_name": "Dandadan", "new_name": "Dan Da Dan"},
            )
            assert renamed["folders"] == ["Dan Da Dan"]
            assert renamed["items"][0]["folder"] == "Dan Da Dan"

            deleted = _post("/api/checkpoints/folders/delete", {"name": "Dan Da Dan"})
            assert deleted["folders"] == []
            assert deleted["items"][0]["folder"] == ""
            assert len(deleted["items"]) == 1
        finally:
            server.stop()
