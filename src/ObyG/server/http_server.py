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
from typing import Any
from urllib.parse import parse_qs, urlparse

from ObyG.workspace.state import InvalidStateTransitionError
from ObyG.server.state import ServerAppState

MAX_JSON_BODY_BYTES = 16 * 1024 * 1024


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
        server_ref = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _is_valid_host(self) -> bool:
                host = (self.headers.get("Host") or "").strip().lower()
                if not host:
                    return True
                allowed = {
                    f"127.0.0.1:{server_ref.port}",
                    f"localhost:{server_ref.port}",
                    f"[::1]:{server_ref.port}",
                }
                return host in allowed

            def _is_authorized(self, query: dict[str, list[str]]) -> bool:
                header_tok = self.headers.get("X-ObyG-Token", "")
                query_tok = (query.get("token") or [""])[0]
                candidate = header_tok or query_tok
                return bool(candidate) and hmac.compare_digest(candidate, server_ref.token)

            def _send_json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _send_bytes(self, status: int, data: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _read_json_body(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length <= 0:
                    return {}
                if length > MAX_JSON_BODY_BYTES:
                    raise ValueError(f"Request body too large ({length} bytes > {MAX_JSON_BODY_BYTES} limit).")
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object.")
                return data

            def _serve_static(self, raw_path: str) -> None:
                dist = server_ref.dist_dir.resolve()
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
                    bootstrap = json.dumps(
                        {"apiBase": "", "token": server_ref.token},
                        ensure_ascii=False,
                    )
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
                self.end_headers()

                sub_q = server_ref.state.subscribe()
                try:
                    init_data = json.dumps(server_ref.state.get_snapshot(), ensure_ascii=False)
                    self.wfile.write(f"event: state\ndata: {init_data}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while not server_ref._stop_event.is_set():
                        try:
                            ev, payload = sub_q.get(timeout=15.0)
                            encoded = json.dumps(payload, ensure_ascii=False)
                            msg = f"event: {ev}\ndata: {encoded}\n\n".encode("utf-8")
                            self.wfile.write(msg)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": heartbeat\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    server_ref.state.unsubscribe(sub_q)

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
                st = server_ref.state
                try:
                    if path == "/api/events":
                        self._handle_sse()
                        return
                    if path == "/api/state":
                        self._send_json(HTTPStatus.OK, st.get_snapshot())
                        return
                    if path == "/api/config":
                        self._send_json(HTTPStatus.OK, st.get_snapshot()["config"])
                        return
                    if path == "/api/checkpoints":
                        self._send_json(HTTPStatus.OK, {"items": st.list_checkpoints()})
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
                except IndexError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                except InvalidStateTransitionError as exc:
                    self._send_json(HTTPStatus.CONFLICT, exc.to_payload())
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

            def do_PUT(self) -> None:
                if not self._is_valid_host():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host"})
                    return
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                if not path.startswith("/api/") or not self._is_authorized(query):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
                    return
                st = server_ref.state
                try:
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
                except IndexError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                except InvalidStateTransitionError as exc:
                    self._send_json(HTTPStatus.CONFLICT, exc.to_payload())
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

            def do_POST(self) -> None:
                if not self._is_valid_host():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host"})
                    return
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                if not path.startswith("/api/") or not self._is_authorized(query):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
                    return
                st = server_ref.state
                try:
                    body = self._read_json_body()
                    if path == "/api/models/refresh":
                        self._send_json(HTTPStatus.OK, {"models": st.refresh_models()})
                        return
                    if path == "/api/keys/health":
                        self._send_json(
                            HTTPStatus.OK,
                            st.check_keys_health(body.get("keys"), api_mode=body.get("api_mode")),
                        )
                        return
                    if path == "/api/files/load":
                        self._send_json(HTTPStatus.OK, st.load_paths(body.get("paths", [])))
                        return
                    if path == "/api/ocr/start":
                        self._send_json(HTTPStatus.OK, st.start_batch_ocr())
                        return
                    if path == "/api/ocr/pause":
                        self._send_json(HTTPStatus.OK, st.pause_ocr())
                        return
                    if path == "/api/ocr/resume":
                        self._send_json(HTTPStatus.OK, st.resume_ocr())
                        return
                    if path == "/api/ocr/cancel":
                        self._send_json(HTTPStatus.OK, st.cancel_ocr())
                        return
                    if path == "/api/edit/enter":
                        self._send_json(HTTPStatus.OK, st.enter_edit_mode(body.get("index")))
                        return
                    if path == "/api/edit/exit":
                        self._send_json(HTTPStatus.OK, st.exit_edit_mode())
                        return
                    if path == "/api/edit/attach-images":
                        self._send_json(
                            HTTPStatus.OK,
                            st.attach_image_folder(str(body.get("folder_path", ""))),
                        )
                        return
                    if path.startswith("/api/edit/page/") and path.endswith("/undo"):
                        idx = int(path.split("/")[4])
                        self._send_json(HTTPStatus.OK, st.undo_page(idx))
                        return
                    if path.startswith("/api/edit/page/") and path.endswith("/redo"):
                        idx = int(path.split("/")[4])
                        self._send_json(HTTPStatus.OK, st.redo_page(idx))
                        return
                    if path.startswith("/api/edit/page/") and path.endswith("/reset"):
                        idx = int(path.split("/")[4])
                        self._send_json(HTTPStatus.OK, st.reset_page(idx))
                        return
                    if path.startswith("/api/edit/page/") and path.endswith("/reocr"):
                        idx = int(path.split("/")[4])
                        res = st.reocr_page(
                            idx,
                            regions=body.get("regions"),
                            model=body.get("model"),
                            thinking=body.get("thinking"),
                        )
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if path == "/api/translate/start":
                        res = st.start_translation(
                            scope=str(body.get("scope", "chapter")),
                            page_index=body.get("page_index"),
                            context_text=(
                                str(body["context_text"]) if body.get("context_text") is not None else None
                            ),
                            honorifics_mode=body.get("honorifics_mode"),
                            model=body.get("model"),
                            thinking=body.get("thinking"),
                        )
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if path == "/api/translate/cancel":
                        self._send_json(HTTPStatus.OK, st.cancel_translation())
                        return
                    if path == "/api/export/draft":
                        self._send_json(HTTPStatus.OK, st.save_draft_export())
                        return
                    if path == "/api/export/final":
                        self._send_json(HTTPStatus.OK, st.export_chapter(body.get("dest_path")))
                        return
                    if path == "/api/checkpoints/open":
                        self._send_json(HTTPStatus.OK, st.open_checkpoint(str(body.get("checkpoint_file", ""))))
                        return
                    if path == "/api/checkpoints/reopen-txt":
                        self._send_json(HTTPStatus.OK, st.reopen_exported_txt(str(body.get("txt_path", ""))))
                        return
                    if path == "/api/checkpoints/rename":
                        item = st.rename_checkpoint(
                            str(body.get("checkpoint_file", "")),
                            str(body.get("chapter_name", "")),
                        )
                        self._send_json(HTTPStatus.OK, {"item": item})
                        return
                    if path == "/api/checkpoints/clear-all":
                        self._send_json(HTTPStatus.OK, {"removed": st.clear_all_checkpoints()})
                        return
                    if path == "/api/logs/clear":
                        st.clear_logs()
                        self._send_json(HTTPStatus.OK, {"cleared": True})
                        return
                    if path == "/api/update/check":
                        self._send_json(HTTPStatus.OK, st.check_update(manual=bool(body.get("manual", False))))
                        return
                    if path == "/api/update/install":
                        self._send_json(HTTPStatus.OK, st.start_update_download())
                        return
                    if path == "/api/update/cancel":
                        self._send_json(HTTPStatus.OK, st.cancel_update_download())
                        return
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                except InvalidStateTransitionError as exc:
                    self._send_json(HTTPStatus.CONFLICT, exc.to_payload())
                except RuntimeError as exc:
                    self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

            def do_DELETE(self) -> None:
                if not self._is_valid_host():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host"})
                    return
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                if not path.startswith("/api/") or not self._is_authorized(query):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
                    return
                st = server_ref.state
                try:
                    body = self._read_json_body()
                    if path == "/api/checkpoints":
                        ok = st.delete_checkpoint(str(body.get("checkpoint_file", "")))
                        self._send_json(HTTPStatus.OK, {"deleted": ok})
                        return
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

        class _Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._stop_event.clear()
        self._httpd = _Server(("127.0.0.1", 0), _Handler)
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
