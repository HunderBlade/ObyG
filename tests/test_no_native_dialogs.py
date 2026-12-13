from pathlib import Path
import re


FORBIDDEN_PATTERNS = (
    re.compile(r"\bcreate_confirmation_dialog\s*\("),
    re.compile(r"\bmessagebox\."),
)


def test_no_native_os_confirmation_dialogs_in_src() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    src_root = repo_root / "src"
    violations: list[str] = []

    for py_file in sorted(src_root.rglob("*.py")):
        for line_no, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), start=1):
            if any(pattern.search(line) for pattern in FORBIDDEN_PATTERNS):
                rel = py_file.relative_to(repo_root)
                violations.append(f"{rel}:{line_no}: {line.strip()}")

    assert violations == []
