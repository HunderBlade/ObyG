"""Local ThreadingHTTPServer serving desktop/dist and authenticated REST + SSE endpoints."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import mimetypes
from pathlib import Path
import queue
import secrets
import sys
import threading
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from ObyG.infra.api_errors import redact_secrets
from ObyG.infra.error_log import log_event
from ObyG.server.state import ServerAppState
from ObyG.workspace.state import InvalidStateTransitionError

MAX_JSON_BODY_BYTES = 16 * 1024 * 1024

_POST_ROUTES: dict[str, Callable[[ServerAppState, dict[str, Any]], Any]] = {
    "/api/models/refresh": lambda st, _b: {"models": st.refresh_models()},
    "/api/agy/models/refresh": lambda st, _b: st.get_agy_models(refresh=True),
    "/api/keys/health": lambda st, b: st.check_keys_health(b.get("keys"), api_mode=b.get("api_mode")),
    "/api/files/load": lambda st, b: st.load_paths(b.get("paths", [])),
    "/api/ocr/start": lambda st, _b: st.start_batch_ocr(),
    "/api/ocr/pause": lambda st, _b: st.pause_ocr(),
    "/api/ocr/resume": lambda st, _b: st.resume_ocr(),
    "/api/ocr/cancel": lambda st, _b: st.cancel_ocr(),
    "/api/edit/enter": lambda st, b: st.enter_edit_mode(b.get("index")),
    "/api/edit/exit": lambda st, _b: st.exit_edit_mode(),
    "/api/edit/reocr/cancel": lambda st, _b: st.cancel_reocr(),
    "/api/edit/attach-images": lambda st, b: st.attach_image_folder(str(b.get("folder_path", ""))),
    "/api/translate/start": lambda st, b: st.start_translation(
        scope=str(b.get("scope", "chapter")),
        page_index=b.get("page_index"),
        context_text=str(b["context_text"]) if b.get("context_text") is not None else None,
        honorifics_mode=b.get("honorifics_mode"),
        model=b.get("model"),
        thinking=b.get("thinking"),
        target_language=str(b["target_language"]) if b.get("target_language") is not None else None,
        translation_provider=str(b["translation_provider"]) if b.get("translation_provider") is not None else None,
    ),
    "/api/translate/cancel": lambda st, _b: st.cancel_translation(),
    "/api/export/draft": lambda st, _b: st.save_draft_export(),
    "/api/export/final": lambda st, b: st.export_chapter(b.get("dest_path")),
    "/api/checkpoints/open": lambda st, b: st.open_checkpoint(str(b.get("checkpoint_file", ""))),
    "/api/checkpoints/reopen-txt": lambda st, b: st.reopen_exported_txt(str(b.get("txt_path", ""))),
    "/api/checkpoints/rename": lambda st, b: {
        "item": st.rename_checkpoint(str(b.get("checkpoint_file", "")), str(b.get("chapter_name", "")))
    },
    "/api/checkpoints/folder": lambda st, b: st.set_checkpoint_folder(
        str(b.get("checkpoint_file", "")),
        str(b.get("folder", "")),
    ),
    "/api/checkpoints/folders/create": lambda st, b: {
        "folders": st.create_checkpoint_folder(str(b.get("name", "")))
    },
    "/api/checkpoints/folders/rename": lambda st, b: st.rename_checkpoint_folder(
        str(b.get("old_name", "")),
        str(b.get("new_name", "")),
    ),
    "/api/checkpoints/folders/delete": lambda st, b: st.delete_checkpoint_folder(
        str(b.get("name", ""))
    ),
    "/api/checkpoints/clear-all": lambda st, _b: {"removed": st.clear_all_checkpoints()},
    "/api/logs/clear": lambda st, _b: (st.clear_logs(), {"cleared": True})[1],
    "/api/update/check": lambda st, b: st.check_update(manual=bool(b.get("manual", False))),
    "/api/update/install": lambda st, _b: st.start_update_download(),
    "/api/update/cancel": lambda st, _b: st.cancel_update_download(),
}


def _default_dist_dir() -> Path:
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "desktop" / "dist",  # repo checkout: <root>/desktop/dist
        here.parents[2] / "desktop" / "dist",  # packaged layout
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "desktop" / "dist")
    for cand in candidates:
        if (cand / "index.html").is_file():
            return cand
    return candidates[0]


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], obyg: ObyGLocalServer) -> None:
        self.obyg = obyg
        super().__init__(server_address, handler_cls)


class _ObyGRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _ThreadingHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _is_valid_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        port = self.server.obyg.port
        return host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _is_authorized(self, query: dict[str, list[str]]) -> bool:
        header_tok = self.headers.get("X-ObyG-Token", "")
        query_tok = (query.get("token") or [""])[0]
        candidate = header_tok or query_tok
        return bool(candidate) and hmac.compare_digest(candidate, self.server.obyg.token)

    def _authorize_api(self) -> tuple[str, dict[str, list[str]]] | None:
        if not self._is_valid_host():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host"})
            return None
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if not parsed.path.startswith("/api/") or not self._is_authorized(query):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
            return None
        return parsed.path, query

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_bytes(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _read_json_body(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError(f"Invalid Content-Length header: {raw_length!r}") from exc
        if length <= 0:
            return {}
        if length > MAX_JSON_BODY_BYTES:
            raise ValueError(f"Request body too large ({length} bytes > {MAX_JSON_BODY_BYTES} limit).")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def _run_api(
        self,
        fn: Callable[[], None],
        *,
        catch_index_not_found: bool = True,
        map_runtime_conflict: bool = False,
    ) -> None:
        try:
            fn()
        except IndexError as exc:
            status = HTTPStatus.NOT_FOUND if catch_index_not_found else HTTPStatus.BAD_REQUEST
            self._send_json(status, {"error": str(exc)})
        except InvalidStateTransitionError as exc:
            self._send_json(HTTPStatus.CONFLICT, exc.to_payload())
        except RuntimeError as exc:
            status = HTTPStatus.CONFLICT if map_runtime_conflict else HTTPStatus.BAD_REQUEST
            self._send_json(status, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            cfg = self.server.obyg.state._config
            safe_detail = redact_secrets(str(exc), (cfg.api_key, *cfg.ocr_api_keys))
            log_event("http_api_error", path=self.path, error=type(exc).__name__, detail=safe_detail)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": safe_detail})

    def _serve_static(self, raw_path: str) -> None:
        dist = self.server.obyg.dist_dir.resolve()
        rel = raw_path.lstrip("/") or "index.html"
        target = (dist / rel).resolve()
        if not target.is_relative_to(dist) or not target.is_file():
            target = (dist / "index.html").resolve()
        if not target.is_file():
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": "Frontend build not found. Run 'npm run build' in desktop/."},
            )
            return
        raw = target.read_bytes()
        if target.name == "index.html":
            bootstrap = json.dumps({"apiBase": "", "token": self.server.obyg.token}, ensure_ascii=False)
            inject = f"<script>window.__OBYG_BOOTSTRAP__ = {bootstrap};</script></head>"
            html = raw.decode("utf-8").replace("</head>", inject, 1)
            self._send_bytes(HTTPStatus.OK, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        mime, _ = mimetypes.guess_type(str(target))
        self._send_bytes(HTTPStatus.OK, raw, mime or "application/octet-stream")

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

        obyg = self.server.obyg
        sub_q = obyg.state.subscribe()
        try:
            init_data = json.dumps(obyg.state.get_snapshot(), ensure_ascii=False)
            self.wfile.write(f"event: state\ndata: {init_data}\n\n".encode("utf-8"))
            self.wfile.flush()
            while not obyg._stop_event.is_set():
                try:
                    ev, payload = sub_q.get(timeout=15.0)
                    encoded = json.dumps(payload, ensure_ascii=False)
                    self.wfile.write(f"event: {ev}\ndata: {encoded}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            obyg.state.unsubscribe(sub_q)

    def do_GET(self) -> None:
        if not self._is_valid_host():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host"})
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if not path.startswith("/api/"):
            self._serve_static(path)
            return
        if not self._is_authorized(query):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
            return

        st = self.server.obyg.state

        def _dispatch() -> None:
            if path == "/api/events":
                self._handle_sse()
                return
            if path == "/api/state":
                self._send_json(HTTPStatus.OK, st.get_snapshot())
                return
            if path == "/api/config":
                self._send_json(HTTPStatus.OK, st.get_snapshot()["config"])
                return
            if path == "/api/agy/models":
                self._send_json(HTTPStatus.OK, st.get_agy_models(refresh=False))
                return
            if path == "/api/checkpoints":
                self._send_json(
                    HTTPStatus.OK,
                    {"items": st.list_checkpoints(), "folders": st.list_checkpoint_folders()},
                )
                return
            if path == "/api/update/status":
                self._send_json(HTTPStatus.OK, st.get_update_state())
                return
            if path.startswith("/api/image/"):
                idx = int(path.split("/api/image/", 1)[1])
                data, mime = st.get_image_bytes(idx)
                self._send_bytes(HTTPStatus.OK, data, mime)
                return
            if path.startswith("/api/thumbnail/"):
                idx = int(path.split("/api/thumbnail/", 1)[1])
                overlay = (query.get("overlay") or ["0"])[0] in ("1", "true", "True")
                data, mime = st.get_thumbnail_bytes(idx, show_overlay=overlay)
                self._send_bytes(HTTPStatus.OK, data, mime)
                return
            if path.startswith("/api/edit/page/"):
                idx = int(path.split("/api/edit/page/", 1)[1])
                self._send_json(HTTPStatus.OK, st.get_edit_page(idx))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        self._run_api(_dispatch)

    def do_PUT(self) -> None:
        auth = self._authorize_api()
        if auth is None:
            return
        path, _ = auth
        st = self.server.obyg.state

        def _dispatch() -> None:
            body = self._read_json_body()
            if path == "/api/config":
                self._send_json(HTTPStatus.OK, st.update_config(body))
                return
            if path.startswith("/api/edit/page/"):
                idx = int(path.split("/api/edit/page/", 1)[1])
                res = st.update_edit_page(
                    idx,
                    items=body.get("items", []),
                    record_history=bool(body.get("record_history", True)),
                    selected_row=int(body.get("selected_row", 0)),
                    cursor_pos=int(body.get("cursor_pos", 0)),
                )
                self._send_json(HTTPStatus.OK, res)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        self._run_api(_dispatch)

    def do_POST(self) -> None:
        auth = self._authorize_api()
        if auth is None:
            return
        path, _ = auth
        st = self.server.obyg.state

        def _dispatch() -> None:
            body = self._read_json_body()
            handler = _POST_ROUTES.get(path)
            if handler is not None:
                self._send_json(HTTPStatus.OK, handler(st, body))
                return
            if path.startswith("/api/edit/page/"):
                parts = path.split("/")
                if len(parts) == 6:
                    idx, action = int(parts[4]), parts[5]
                    if action == "undo":
                        self._send_json(HTTPStatus.OK, st.undo_page(idx))
                        return
                    if action == "redo":
                        self._send_json(HTTPStatus.OK, st.redo_page(idx))
                        return
                    if action == "reset":
                        self._send_json(HTTPStatus.OK, st.reset_page(idx))
                        return
                    if action == "reocr":
                        res = st.reocr_page(
                            idx,
                            regions=body.get("regions"),
                            model=body.get("model"),
                            thinking=body.get("thinking"),
                        )
                        self._send_json(HTTPStatus.OK, res)
                        return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        self._run_api(_dispatch, catch_index_not_found=False, map_runtime_conflict=True)

    def do_DELETE(self) -> None:
        auth = self._authorize_api()
        if auth is None:
            return
        path, _ = auth
        st = self.server.obyg.state

        def _dispatch() -> None:
            body = self._read_json_body()
            if path == "/api/checkpoints":
                ok = st.delete_checkpoint(str(body.get("checkpoint_file", "")))
                self._send_json(HTTPStatus.OK, {"deleted": ok})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        self._run_api(_dispatch, catch_index_not_found=False)


class ObyGLocalServer:
    """Loopback HTTP + SSE server with per-session token authentication."""

    def __init__(
        self,
        state: ServerAppState | None = None,
        dist_dir: Path | None = None,
        token: str | None = None,
    ) -> None:
        self.state = state or ServerAppState()
        self.dist_dir = Path(dist_dir) if dist_dir is not None else _default_dist_dir()
        self.token = token or secrets.token_urlsafe(32)
        self._stop_event = threading.Event()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self._httpd is None:
            return 0
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> int:
        if self._httpd is not None:
            return self.port
        self._stop_event.clear()
        self._httpd = _ThreadingHTTPServer(("127.0.0.1", 0), _ObyGRequestHandler, self)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self.state.shutdown()
        except Exception:
            pass
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
