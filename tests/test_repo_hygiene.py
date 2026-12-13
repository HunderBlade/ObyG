"""Repository hygiene guard: prevent AI tooling, runtime data, and real secrets from being tracked in git."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PREFIXES = (
    ".agents/",
    ".claude/",
    ".gemini/",
    ".cursor/",
    ".codex/",
    ".windsurf/",
    ".planning/",
    ".specify/",
    "specs/",
    ".specs/",
    ".archify/",
    "graphify-out/",
    "docs/agents/",
    "ObyG_Data/",
    "Manga_OCR_Data/",
)

FORBIDDEN_EXACT_NAMES = frozenset({
    "AGENTS.md",
    "CLAUDE.md",
    ".mcp.json",
    "mcp.json",
})

FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".secret", ".bak")

LOCK_AND_BINARY_SKIP = frozenset({
    "uv.lock",
    "desktop/package-lock.json",
})

BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".ico", ".onnx", ".exe", ".dll", ".woff2",
})

SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"ghp_[0-9A-Za-z]{36}"),
    re.compile(r"github_pat_[0-9A-Za-z_]{22,}"),
    re.compile(r"sk-[A-Za-z0-9]{32,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


def _git_tracked_files() -> list[str] | None:
    if not (REPO_ROOT / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    )
    raw = proc.stdout.decode("utf-8", errors="replace")
    return [p for p in raw.split("\x00") if p]


class TestRepoHygiene(unittest.TestCase):
    def test_no_ai_tooling_or_runtime_data_tracked(self) -> None:
        tracked = _git_tracked_files()
        if tracked is None:
            self.skipTest(".git directory not present")

        violations: list[str] = []
        for rel in tracked:
            norm = rel.replace("\\", "/")
            name = Path(norm).name
            if any(norm.startswith(prefix) for prefix in FORBIDDEN_PREFIXES):
                violations.append(norm)
            elif norm in FORBIDDEN_EXACT_NAMES or name in FORBIDDEN_EXACT_NAMES:
                violations.append(norm)
            elif (name == ".env" or name.startswith(".env.")) and name != ".env.example":
                violations.append(norm)
            elif name.lower().endswith(FORBIDDEN_SUFFIXES):
                violations.append(norm)

        self.assertEqual(violations, [], f"Forbidden tracked files detected: {violations}")

    def test_no_real_secrets_in_tracked_files(self) -> None:
        tracked = _git_tracked_files()
        if tracked is None:
            self.skipTest(".git directory not present")

        hits: list[str] = []
        for rel in tracked:
            norm = rel.replace("\\", "/")
            if norm in LOCK_AND_BINARY_SKIP:
                continue
            path = REPO_ROOT / norm
            if not path.is_file() or path.suffix.lower() in BINARY_EXTENSIONS:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                if any(pat.search(line) for pat in SECRET_PATTERNS):
                    hits.append(f"{norm}:{line_no}")

        self.assertEqual(hits, [], f"Potential secret patterns detected: {hits}")


if __name__ == "__main__":
    unittest.main()
