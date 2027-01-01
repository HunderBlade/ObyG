# ADR 0002: Antigravity CLI as a Translation-Only Provider

## Status
Accepted (2027-01-02)

## Context
Users with Google Antigravity (`agy`) installed and authenticated on their machine want to run chapter translations using their existing AGY plan quota without configuring separate Gemini API keys. Directly reading or extracting AGY's internal auth tokens would violate security boundaries and rely on undocumented internal protocols.

## Decision
1. **Official CLI Subprocess**: Add `Antigravity CLI` (`translation_provider = "agy_cli"`) as an opt-in provider invoking the installed official `agy` CLI (`--output-format json --disable-slash-commands --json-schema <file> --model <id> -p <prompt>`). ObyG never reads, stores, or transmits AGY internal tokens.
2. **Translation-Only Scope**: Separate `translation_provider` (`"default"` | `"agy_cli"`) from the global OCR `api_mode` (`Google AI Studio` | `Vertex AI Express`). OCR remains on `google-genai` for low-latency batch image/crop calls; `agy_cli` handles `Dịch trước`, `Dịch sau`, single-page re-translate, and cropped region auto-translate.
3. **Default Model & Effort**: Load model options dynamically from `agy models` (with a static fallback list), defaulting to `gemini-helium-high`. Hide separate thinking-level controls when `agy_cli` is active because effort is encoded in the model ID.
4. **Operational Safeguards**:
   - Execute each prompt in an isolated temporary `cwd` so `agy` does not scan the repository.
   - Pass `--print-timeout 240s` and drain stdout/stderr on background threads to prevent pipe deadlocks.
   - Recursively halve chunk pages whenever the serialized prompt exceeds `24,000` characters (below Windows' 32 KB `CreateProcessW` limit).
   - Terminate the full process tree (`taskkill /PID <pid> /T /F` on Windows) when the user cancels translation.
   - Clean up the ephemeral `conversation_id` via best-effort `agy conversations clean --yes <id>` after each call.

## Consequences
- Users can translate chapters using their local `agy` session with zero API key setup while preserving fast `google-genai` OCR.
- Each `agy` turn carries ~11–15s startup overhead and consumes AGY quota; chunking at 20 pages amortizes this cost across a chapter.
