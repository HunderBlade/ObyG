from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest

from ObyG.infra.updater import (
    BuildIdentity,
    UpdateError,
    UpdateManifest,
    download_update_file,
    is_update_available,
)


class _FakeResp:
    def __init__(self, payload: bytes) -> None:
        self._buf = io.BytesIO(payload)
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_download_update_file_rejects_foreign_url(tmp_path: Path) -> None:
    with pytest.raises(UpdateError, match="URL"):
        download_update_file(
            "https://evil.example/ObyG-Setup.exe",
            tmp_path / "ObyG-Setup.exe",
            "0" * 64,
            repo="HunderBlade/ObyG",
        )


def test_download_update_file_rejects_sha256_mismatch(tmp_path: Path) -> None:
    dest = tmp_path / "ObyG-Setup.exe"
    url = "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe"
    with pytest.raises(UpdateError, match="SHA-256"):
        download_update_file(
            url,
            dest,
            "f" * 64,
            repo="HunderBlade/ObyG",
            opener=lambda req, timeout=30.0: _FakeResp(b"fake-installer-bytes"),
        )
    assert not dest.exists()


def test_download_update_file_succeeds_with_matching_sha256(tmp_path: Path) -> None:
    payload = b"valid-installer-payload"
    digest = hashlib.sha256(payload).hexdigest()
    dest = tmp_path / "ObyG-Setup.exe"
    url = "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe"
    out = download_update_file(
        url,
        dest,
        digest,
        repo="HunderBlade/ObyG",
        opener=lambda req, timeout=30.0: _FakeResp(payload),
    )
    assert out == dest
    assert dest.read_bytes() == payload


def test_is_update_available_prevents_downgrade() -> None:
    local = BuildIdentity(version="0.5.3", build_sha="abc1234", built_at="2026-12-14T10:00:00Z")
    older = UpdateManifest(
        version="0.5.2",
        build_sha="def5678",
        built_at="2026-12-13T10:00:00Z",
        sha256="a" * 64,
        asset_name="ObyG-Setup.exe",
        download_url="https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup.exe",
    )
    assert is_update_available(local, older) is False


def test_check_for_update_rejects_oversized_manifest() -> None:
    from ObyG.infra.updater import MAX_MANIFEST_BYTES, check_for_update

    oversized = b"{" + (b"a" * (MAX_MANIFEST_BYTES + 10)) + b"}"
    res = check_for_update(
        force_in_dev=True,
        opener=lambda req, timeout=8.0: _FakeResp(oversized),
    )
    assert res.status == "error"
    assert "kích thước" in res.error_message


def test_download_update_file_rejects_oversized_stream(tmp_path, monkeypatch) -> None:
    import ObyG.infra.updater as updater

    monkeypatch.setattr(updater, "MAX_INSTALLER_BYTES", 1024)
    dest = tmp_path / "ObyG-Setup-abc.exe"
    oversized = b"x" * 2048
    url = "https://github.com/HunderBlade/ObyG/releases/download/latest/ObyG-Setup-abc.exe"

    class _StreamResp(_FakeResp):
        def __init__(self, payload: bytes) -> None:
            super().__init__(payload)
            self.headers = {}

    with pytest.raises(updater.UpdateError, match="kích thước"):
        updater.download_update_file(
            url,
            dest,
            expected_sha256="a" * 64,
            opener=lambda req, timeout=20.0: _StreamResp(oversized),
        )
    assert not dest.exists()
    assert not dest.with_name(f"{dest.name}.part").exists()
