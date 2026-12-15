"""Unit tests for desktop server furigana separation (plain text vs ruby_text) and export_furigana."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from ObyG.workspace.checkpoints import load_checkpoint
from ObyG.server.state import ServerAppState


def _make_dummy_image(path: Path) -> Path:
    img = Image.new("RGB", (64, 64), color=(255, 255, 255))
    img.save(path)
    return path


class TestServerFuriganaSeparation:
    def test_edit_page_returns_plain_text_and_ruby_text_and_preserves_pairs_on_edit(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "001.png")
        state = ServerAppState(config_file=tmp_path / "cfg.json", checkpoints_dir=tmp_path / "cps")
        state.load_paths([str(img)])

        cleaned = state.doc.take_furigana(0, [{"id": 1, "text": "第《だい》33話《わ》"}])
        state.ocr_results[0] = cleaned
        state.original_ocr_results[0] = list(cleaned)
        state.enter_edit_mode(0)

        page = state.get_edit_page(0)
        assert page["items"][0]["text"] == "第33話"
        assert page["items"][0]["ruby_text"] == "第《だい》33話《わ》"

        # Editing plain text preserves furigana pairs for unchanged kanji
        updated = state.update_edit_page(0, [{"id": 1, "text": "第33話!"}])
        assert updated["items"][0]["text"] == "第33話!"
        assert updated["items"][0]["ruby_text"] == "第《だい》33話《わ》!"

    def test_export_respects_export_furigana_while_checkpoint_keeps_ruby(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "001.png")
        state = ServerAppState(config_file=tmp_path / "cfg.json", checkpoints_dir=tmp_path / "cps")
        state.load_paths([str(img)])

        cleaned = state.doc.take_furigana(0, [{"id": 1, "text": "第《だい》33話《わ》"}])
        state.ocr_results[0] = cleaned
        state.original_ocr_results[0] = list(cleaned)

        plain_dest = tmp_path / "plain.txt"
        state.update_config({"export_furigana": False})
        state.export_chapter(str(plain_dest))
        assert "《" not in plain_dest.read_text(encoding="utf-8")
        assert "第33話" in plain_dest.read_text(encoding="utf-8")

        ruby_dest = tmp_path / "ruby.txt"
        state.update_config({"export_furigana": True})
        state.export_chapter(str(ruby_dest))
        assert "第《だい》33話《わ》" in ruby_dest.read_text(encoding="utf-8")

        # Checkpoint always keeps furigana even when export_furigana is False
        state.update_config({"export_furigana": False})
        state._edit.persist_checkpoint()
        assert state.active_checkpoint_file is not None
        cp = load_checkpoint(state.active_checkpoint_file)
        first_page_items = next(iter(cp.pages.values()))
        assert first_page_items[0]["text"] == "第《だい》33話《わ》"

    def test_bilingual_export_respects_export_furigana(self, tmp_path: Path):
        img = _make_dummy_image(tmp_path / "001.png")
        state = ServerAppState(config_file=tmp_path / "cfg.json", checkpoints_dir=tmp_path / "cps")
        state.load_paths([str(img)])

        cleaned = state.doc.take_furigana(
            0,
            [{"id": 1, "text": "第《だい》33話《わ》", "vi_text": "Chương 33"}],
        )
        state.ocr_results[0] = cleaned
        state.original_ocr_results[0] = list(cleaned)

        base_dest = tmp_path / "ch33.txt"
        state.update_config({"bilingual_export_mode": "all", "export_furigana": False})
        plain_paths = [Path(p) for p in state.export_chapter(str(base_dest))["paths"]]
        jap_plain = next(p for p in plain_paths if p.name.endswith("_jap.txt"))
        bi_plain = next(p for p in plain_paths if p.name.endswith("_bilingual.txt"))
        assert "《" not in jap_plain.read_text(encoding="utf-8")
        assert "《" not in bi_plain.read_text(encoding="utf-8")
        assert "第33話" in jap_plain.read_text(encoding="utf-8")
        assert "第33話" in bi_plain.read_text(encoding="utf-8")

        state.update_config({"export_furigana": True})
        ruby_paths = [Path(p) for p in state.export_chapter(str(base_dest))["paths"]]
        jap_ruby = next(p for p in ruby_paths if p.name.endswith("_jap.txt"))
        bi_ruby = next(p for p in ruby_paths if p.name.endswith("_bilingual.txt"))
        assert "第《だい》33話《わ》" in jap_ruby.read_text(encoding="utf-8")
        assert "第《だい》33話《わ》" in bi_ruby.read_text(encoding="utf-8")
