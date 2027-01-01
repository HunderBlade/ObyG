from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable

DEFAULT_AGY_MODEL = "gemini-helium-high"
DEFAULT_AGY_TIMEOUT_SEC = 240
AGY_MAX_PROMPT_CHARS = 24_000

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

FALLBACK_AGY_MODELS: tuple[dict[str, Any], ...] = (
    {
        "name": "gemini-helium-high",
        "display_name": "Gemini Helium (High)",
        "supports_thinking": False,
        "thinking_levels": [],
        "is_preview": False,
    },
    {
        "name": "gemini-4-hydrogen-medium",
        "display_name": "Gemini Hydrogen (Medium)",
        "supports_thinking": False,
        "thinking_levels": [],
        "is_preview": False,
    },
    {
        "name": "gemini-4-carbon-high",
        "display_name": "Gemini Carbon (High)",
        "supports_thinking": False,
        "thinking_levels": [],
        "is_preview": False,
    },
    {
        "name": "gemini-4-neon-high",
        "display_name": "Gemini Neon (High)",
        "supports_thinking": False,
        "thinking_levels": [],
        "is_preview": False,
    },
    {
        "name": "claude-sonnet-5-5-medium",
        "display_name": "Claude Sonnet 5.5 (Medium)",
        "supports_thinking": False,
        "thinking_levels": [],
        "is_preview": False,
    },
    {
        "name": "claude-opus-5-5-high",
        "display_name": "Claude Opus 5.5 (High)",
        "supports_thinking": False,
        "thinking_levels": [],
        "is_preview": False,
    },
)


class AgyCliError(RuntimeError):
    pass


class AgyCliCancelledError(AgyCliError):
    pass


def find_agy_executable() -> str | None:
    found = shutil.which("agy")
    if found:
        return found
    if sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA") or ""
        if local_appdata:
            candidate = Path(local_appdata) / "agy" / "bin" / "agy.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def _is_supported_translation_model(model_id: str) -> bool:
    return "orchestrator" not in model_id.lower()


def parse_agy_models_output(raw: str) -> list[dict[str, Any]]:
    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in (raw or "").splitlines():
        if "\t" not in line:
            continue
        model_id, display_name = line.split("\t", 1)
        clean_id = model_id.strip()
        clean_name = display_name.strip() or clean_id
        if not clean_id or clean_id in seen or not _is_supported_translation_model(clean_id):
            continue
        seen.add(clean_id)
        models.append(
            {
                "name": clean_id,
                "display_name": clean_name,
                "supports_thinking": False,
                "thinking_levels": [],
                "is_preview": False,
            }
        )
    return models


def list_agy_models(timeout_sec: int = 15) -> dict[str, Any]:
    exe = find_agy_executable()
    if not exe:
        return {
            "available": False,
            "executable": "",
            "models": [dict(m) for m in FALLBACK_AGY_MODELS],
            "error": "Không tìm thấy lệnh 'agy' trên máy. Hãy cài đặt và đăng nhập Antigravity CLI.",
        }
    try:
        proc = subprocess.run(
            [exe, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return {
            "available": False,
            "executable": exe,
            "models": [dict(m) for m in FALLBACK_AGY_MODELS],
            "error": f"Lệnh 'agy models' quá thời gian chờ ({timeout_sec}s).",
        }
    except OSError as exc:
        return {
            "available": False,
            "executable": exe,
            "models": [dict(m) for m in FALLBACK_AGY_MODELS],
            "error": str(exc),
        }
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return {
            "available": False,
            "executable": exe,
            "models": [dict(m) for m in FALLBACK_AGY_MODELS],
            "error": detail or f"agy models thất bại (exit {proc.returncode}).",
        }
    parsed = parse_agy_models_output(proc.stdout)
    return {
        "available": True,
        "executable": exe,
        "models": parsed if parsed else [dict(m) for m in FALLBACK_AGY_MODELS],
        "error": "",
    }


def cleanup_agy_conversation(conversation_id: str, executable: str | None = None) -> None:
    cid = (conversation_id or "").strip()
    if not cid:
        return
    exe = executable or find_agy_executable()
    if not exe:
        return
    try:
        subprocess.run(
            [exe, "conversations", "clean", "--yes", cid],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
    except Exception:
        pass


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=10,
                creationflags=_CREATE_NO_WINDOW,
            )
            return
        except Exception:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _parse_json_envelope(stdout: str) -> dict[str, Any]:
    text = (stdout or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if not (stripped.startswith("{") and stripped.endswith("}")):
            continue
        try:
            data = json.loads(stripped)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return {}


def run_agy_prompt(
    *,
    prompt: str,
    model: str = DEFAULT_AGY_MODEL,
    json_schema: dict[str, Any] | None = None,
    timeout_sec: int = DEFAULT_AGY_TIMEOUT_SEC,
    cancel_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    exe = find_agy_executable()
    if not exe:
        raise AgyCliError("Không tìm thấy lệnh 'agy' trên máy. Hãy cài đặt và đăng nhập Antigravity CLI.")
    if cancel_event is not None and cancel_event.is_set():
        raise AgyCliCancelledError("Translation cancelled")

    eff_model = (model or "").strip() or DEFAULT_AGY_MODEL
    conversation_id = ""
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _drain(stream: Any, bucket: list[str]) -> None:
        if stream is None:
            return
        try:
            bucket.append(stream.read())
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    try:
        with tempfile.TemporaryDirectory(prefix="obyg_agy_") as tmp_dir:
            cmd = [
                exe,
                "--output-format",
                "json",
                "--disable-slash-commands",
                "--model",
                eff_model,
                "--print-timeout",
                f"{timeout_sec}s",
            ]
            if json_schema is not None:
                schema_path = Path(tmp_dir) / "schema.json"
                schema_path.write_text(json.dumps(json_schema, ensure_ascii=False), encoding="utf-8")
                cmd.extend(["--json-schema", str(schema_path)])
            cmd.extend(["-p", prompt])

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=tmp_dir,
                    creationflags=_CREATE_NO_WINDOW,
                )
            except OSError as exc:
                raise AgyCliError(f"Không thể chạy Antigravity CLI: {exc}") from exc

            t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
            t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
            t_out.start()
            t_err.start()

            deadline = time.monotonic() + max(5, timeout_sec) + 15
            cancelled = False
            timed_out = False
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    _kill_process_tree(proc)
                    break
                if time.monotonic() > deadline:
                    timed_out = True
                    _kill_process_tree(proc)
                    break
                time.sleep(0.15)

            t_out.join(timeout=5.0)
            t_err.join(timeout=5.0)

            stdout_text = "".join(stdout_chunks)
            stderr_text = "".join(stderr_chunks).strip()
            envelope = _parse_json_envelope(stdout_text)
            conversation_id = str(envelope.get("conversation_id") or "").strip()

            if cancelled:
                raise AgyCliCancelledError("Translation cancelled")
            if timed_out:
                raise AgyCliError(f"Antigravity CLI quá thời gian chờ ({timeout_sec}s).")

            status = str(envelope.get("status") or "").upper()
            if proc.returncode != 0 or status != "SUCCESS":
                err_detail = str(envelope.get("error") or "").strip() or stderr_text
                if not err_detail:
                    err_detail = stdout_text.strip()[:400] or f"agy exit {proc.returncode}"
                raise AgyCliError(err_detail)

            return {
                "structured_output": envelope.get("structured_output"),
                "response": str(envelope.get("response") or ""),
                "conversation_id": conversation_id,
            }
    finally:
        if conversation_id:
            threading.Thread(
                target=cleanup_agy_conversation,
                args=(conversation_id, exe),
                daemon=True,
            ).start()
