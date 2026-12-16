"""Native Windows Edge WebView2 desktop launcher for ObyG."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import traceback
from typing import Any, Literal
import urllib.request

import webview
from webview.dom import DOMEventHandler

from ObyG.infra.image_utils import EXTENSIONS as IMAGE_EXTENSIONS
from ObyG.infra.updater import get_local_build_identity
from ObyG.server import ObyGLocalServer, ServerAppState
from ObyG.workspace.config import resolve_data_dir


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

    def force_close(self) -> None:
        self._force_close = True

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
            file_types=("Checkpoint / Text (*.txt;*.json)", "All files (*.*)"),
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


def run_smoke_test(
    dist_dir: Path | None = None,
    error_log_path: Path | None = None,
) -> int:
    """Headless packaged-app verification: imports, build_info, SPA assets, and HTTP/token API."""
    log_path = error_log_path or (resolve_data_dir() / "smoke_error.log")
    server: ObyGLocalServer | None = None
    try:
        import cv2  # noqa: F401
        import google.genai  # noqa: F401
        import huggingface_hub  # noqa: F401
        import numpy  # noqa: F401
        import onnxruntime
        from PIL import Image  # noqa: F401
        from ObyG.ocr.onnx_detector import _models_cache_dir

        providers = onnxruntime.get_available_providers()
        if not providers:
            raise RuntimeError("onnxruntime reported no available execution providers.")

        models_dir = _models_cache_dir()
        models_dir.mkdir(parents=True, exist_ok=True)

        identity = get_local_build_identity()
        if not identity.version:
            raise RuntimeError("Missing APP_VERSION in build_info.")

        state = ServerAppState()
        server = ObyGLocalServer(state=state, dist_dir=dist_dir)
        index_file = server.dist_dir / "index.html"
        if not index_file.is_file():
            raise FileNotFoundError(f"Bundled SPA index.html not found at {index_file}")

        server.start()
        with urllib.request.urlopen(f"{server.base_url}/", timeout=5) as resp_root:
            html_bytes = resp_root.read()
            if resp_root.status != 200 or b"<html" not in html_bytes.lower():
                raise RuntimeError(f"Unexpected root response: HTTP {resp_root.status}")

        for endpoint in ("/api/state", "/api/update/status"):
            req = urllib.request.Request(
                f"{server.base_url}{endpoint}",
                headers={"X-ObyG-Token": server.token},
            )
            with urllib.request.urlopen(req, timeout=5) as resp_api:
                if resp_api.status != 200:
                    raise RuntimeError(f"Endpoint {endpoint} returned HTTP {resp_api.status}")
        return 0
    except Exception:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        return 1
    finally:
        if server is not None:
            server.stop()


DropOutcome = Literal["empty", "busy", "loaded", "attached", "confirm_required"]


def handle_dropped_paths(state: ServerAppState, paths: list[str]) -> DropOutcome:
    """Route dropped file/folder paths according to current workspace state."""
    if not paths:
        return "empty"
    if state.has_active_job():
        return "busy"
    snap = state.get_snapshot()
    if snap.get("is_edit_mode"):
        if snap.get("is_text_only") and len(paths) == 1 and Path(paths[0]).is_dir():
            state.attach_image_folder(paths[0])
            return "attached"
        return "confirm_required"
    state.load_paths(paths)
    return "loaded"


def _resolve_window_icon() -> str | None:
    """Return path to packaging/icon.ico for dev or frozen builds, or None if missing."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "packaging" / "icon.ico")
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "_internal" / "packaging" / "icon.ico")
    candidates.append(Path(__file__).resolve().parents[2] / "packaging" / "icon.ico")
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def _set_windows_app_id() -> None:
    """Assign an explicit Windows AppUserModelID so taskbar grouping uses ObyG's icon instead of python.exe."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HunderBlade.ObyG")
    except Exception:
        pass


def _apply_hidpi_window_icon(window: webview.Window, icon_path: str | None) -> list[int]:
    """Set explicit HiDPI ICON_BIG (256px) and ICON_SMALL (32px) via Win32 WM_SETICON."""
    if not sys.platform.startswith("win") or not icon_path:
        return []
    try:
        import ctypes

        u32 = ctypes.windll.user32
        u32.LoadImageW.restype = ctypes.c_void_p
        u32.FindWindowW.restype = ctypes.c_void_p
        u32.SendMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_void_p,
        ]
        u32.SendMessageW.restype = ctypes.c_ssize_t
        u32.DestroyIcon.argtypes = [ctypes.c_void_p]

        hwnd = 0
        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None) if native is not None else None
        if handle is not None:
            hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
        if not hwnd:
            hwnd = int(u32.FindWindowW(None, window.title) or 0)
        if not hwnd:
            return []

        created: list[int] = []
        for icon_slot, size in ((1, 256), (0, 32)):
            hicon = u32.LoadImageW(None, icon_path, 1, size, size, 0x10)
            if hicon:
                u32.SendMessageW(hwnd, 0x0080, icon_slot, hicon)
                created.append(int(hicon))
        return created
    except Exception:
        return []


def _destroy_window_icons(handles: list[int]) -> None:
    if not sys.platform.startswith("win") or not handles:
        return
    try:
        import ctypes

        u32 = ctypes.windll.user32
        u32.DestroyIcon.argtypes = [ctypes.c_void_p]
        for h in handles:
            if h:
                u32.DestroyIcon(h)
    except Exception:
        pass


def _patch_pywebview_winforms_on_close(winforms_module: Any = None) -> bool:
    """Guard pywebview BrowserForm.on_close against duplicate WM_CLOSE KeyError."""
    if winforms_module is None:
        if not sys.platform.startswith("win"):
            return False
        try:
            import webview.platforms.winforms as winforms_module
        except Exception:
            return False

    browser_view = getattr(winforms_module, "BrowserView", None)
    browser_form = getattr(browser_view, "BrowserForm", None)
    orig = getattr(browser_form, "on_close", None)
    if orig is None:
        return False
    if getattr(orig, "_obyg_idempotent", False):
        return True

    def _safe_on_close(self: Any, *args: Any, **kwargs: Any) -> Any:
        instances = getattr(browser_view, "instances", None)
        uid = getattr(self, "uid", None)
        if isinstance(instances, dict) and uid not in instances:
            return None
        return orig(self, *args, **kwargs)

    _safe_on_close._obyg_idempotent = True  # type: ignore[attr-defined]
    browser_form.on_close = _safe_on_close
    return True


def main() -> None:
    if "--smoke-test" in sys.argv[1:]:
        raise SystemExit(run_smoke_test())

    _set_windows_app_id()
    _patch_pywebview_winforms_on_close()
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

    exit_requested = threading.Event()

    def _request_app_exit() -> None:
        if exit_requested.is_set():
            return
        exit_requested.set()
        bridge.force_close()
        try:
            server.stop()
        except Exception:
            pass
        try:
            window.destroy()
        except Exception:
            pass

    state.set_exit_handler(_request_app_exit)

    def _on_drop(event) -> None:
        files = (event or {}).get("dataTransfer", {}).get("files", []) or []
        paths = [f.get("pywebviewFullPath") for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        try:
            in_left = bool(window.evaluate_js("Boolean(window.__obygLeftDropActive)"))
        except Exception:
            in_left = True
        try:
            if paths and in_left:
                outcome = handle_dropped_paths(state, paths)
                if outcome == "confirm_required":
                    payload = json.dumps(paths, ensure_ascii=False)
                    window.evaluate_js(
                        f"window.dispatchEvent(new CustomEvent('obyg:drop-confirm', {{ detail: {{ paths: {payload} }} }}))"
                    )
        except Exception as exc:
            state.log(f"⚠️ Không thể mở tệp kéo thả: {exc}")
        finally:
            try:
                window.evaluate_js(
                    "window.__obygLeftDropActive = false; window.dispatchEvent(new CustomEvent('obyg:drop-end'));"
                )
            except Exception:
                pass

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

    icon_path = _resolve_window_icon()
    icon_handles: list[int] = []

    def _on_shown() -> None:
        icon_handles.extend(_apply_hidpi_window_icon(window, icon_path))

    window.events.shown += _on_shown
    window.events.loaded += _on_loaded
    window.events.closing += _on_closing

    gui_backend = "edgechromium" if sys.platform.startswith("win") else None
    try:
        webview.start(gui=gui_backend, debug=False, icon=icon_path)
    finally:
        _destroy_window_icons(icon_handles)
        server.stop()


if __name__ == "__main__":
    main()
