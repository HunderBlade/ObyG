"""Native Windows Edge WebView2 desktop launcher for ObyG."""

from __future__ import annotations

from pathlib import Path
import sys

import webview
from webview.dom import DOMEventHandler

from ObyG.infra.image_utils import EXTENSIONS as IMAGE_EXTENSIONS
from ObyG.server import ObyGLocalServer, ServerAppState


def _dialog_kind(name: str):
    file_dialog = getattr(webview, "FileDialog", None)
    if file_dialog is not None and hasattr(file_dialog, name):
        return getattr(file_dialog, name)
    return getattr(webview, f"{name}_DIALOG")


class JsBridge:
    """Native file/folder picker bridge exposed to window.pywebview.api."""

    def __init__(self, state: ServerAppState) -> None:
        self._state = state
        self._window: webview.Window | None = None
        self._force_close = False

    def attach(self, window: webview.Window) -> None:
        self._window = window

    @property
    def should_force_close(self) -> bool:
        return self._force_close

    def confirm_close(self) -> None:
        self._force_close = True
        if self._window is not None:
            self._window.destroy()

    def pick_folder(self) -> list[str]:
        if self._window is None:
            return []
        res = self._window.create_file_dialog(_dialog_kind("FOLDER"))
        return list(res) if res else []

    def pick_images(self) -> list[str]:
        if self._window is None:
            return []
        exts = ";".join(f"*{ext}" for ext in sorted(IMAGE_EXTENSIONS))
        res = self._window.create_file_dialog(
            _dialog_kind("OPEN"),
            allow_multiple=True,
            file_types=(f"Images ({exts})", "All files (*.*)"),
        )
        return list(res) if res else []

    def pick_open_txt(self) -> str:
        if self._window is None:
            return ""
        res = self._window.create_file_dialog(
            _dialog_kind("OPEN"),
            allow_multiple=False,
            file_types=("Text files (*.txt)", "All files (*.*)"),
        )
        return str(res[0]) if res else ""

    def pick_save_txt(self, default_name: str = "output.txt") -> str:
        if self._window is None:
            return ""
        res = self._window.create_file_dialog(
            _dialog_kind("SAVE"),
            save_filename=default_name,
            file_types=("Text files (*.txt)",),
        )
        if isinstance(res, (list, tuple)):
            return str(res[0]) if res else ""
        return str(res or "")

    def pick_context_file(self) -> dict[str, str]:
        if self._window is None:
            return {"name": "", "content": ""}
        res = self._window.create_file_dialog(
            _dialog_kind("OPEN"),
            allow_multiple=False,
            file_types=("Text files (*.txt;*.md)", "All files (*.*)"),
        )
        if not res:
            return {"name": "", "content": ""}
        path = Path(res[0])
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            return {"name": path.name, "error": str(exc), "content": ""}
        return {"name": path.name, "content": content}


def main() -> None:
    state = ServerAppState()
    server = ObyGLocalServer(state=state)
    server.start()
    bridge = JsBridge(state)

    window = webview.create_window(
        title="ObyG — Manga OCR & Translator",
        url=server.base_url,
        js_api=bridge,
        width=1360,
        height=860,
        min_size=(1020, 660),
    )
    bridge.attach(window)
    state.set_exit_handler(window.destroy)

    def _on_drop(event) -> None:
        files = (event or {}).get("dataTransfer", {}).get("files", []) or []
        paths = [f.get("pywebviewFullPath") for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        if paths and not state.has_active_job():
            try:
                state.load_paths(paths)
            except Exception as exc:
                state.log(f"⚠️ Không thể mở tệp kéo thả: {exc}")

    def _on_loaded() -> None:
        try:
            window.dom.document.events.drop += DOMEventHandler(_on_drop, True, True)
        except Exception:
            pass

    def _on_closing() -> bool:
        if not bridge.should_force_close and state.has_active_job():
            try:
                window.evaluate_js("window.dispatchEvent(new CustomEvent('obyg:request-close'))")
                return False
            except Exception:
                pass
        server.stop()
        return True

    window.events.loaded += _on_loaded
    window.events.closing += _on_closing

    gui_backend = "edgechromium" if sys.platform.startswith("win") else None
    try:
        webview.start(gui=gui_backend, debug=False)
    finally:
        server.stop()


if __name__ == "__main__":
    main()
