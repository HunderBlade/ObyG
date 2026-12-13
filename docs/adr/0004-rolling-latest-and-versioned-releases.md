# ADR 0004: Rolling `latest` SHA-stamped auto-update channel with immutable `vX.Y.Z` snapshots

- **Status:** Accepted
- **Date:** 2026-12-13
- **Scope:** `.github/workflows/{ci,release-latest}.yml`, `src/ObyG/infra/updater.py`, `src/ObyG/desktop.py`

## Context

ObyG ships desktop updates continuously from `main` via a rolling `latest` GitHub Release polled by `ObyG.infra.updater` (comparing `build_sha` rather than semver) so manga translators receive OCR and translation fixes immediately without waiting for version bumps. Previously, `release-latest.yml` overwrote `ObyG-Setup.exe` in place before uploading `update_manifest.json`, creating a SHA-256 verification race window for active auto-update downloads, stamped two slightly different `BUILT_AT` timestamps across `build_info.py` and `update_manifest.json`, and pushed `refs/tags/latest` before uploads finished.

## Decision

1. **Upload-first immutable SHA asset cutover:** Each release build stamps unified metadata once (`version`, `short_sha`, `built_at`, `sha_asset`), verifies `ObyG.exe --smoke-test` (including `onnxruntime` and `huggingface_hub` imports plus local HTTP/token endpoints) before Inno Setup compilation, uploads `ObyG-Setup-<short_sha>.exe` first, cuts over `update_manifest.json` to that immutable SHA-stamped URL second, updates the `ObyG-Setup.exe` manual-download alias third, moves and pushes `refs/tags/latest` only after assets and manifest are live, and prunes older `ObyG-Setup-<sha>.exe` assets beyond the two most recent builds.
2. **Immutable `vX.Y.Z` rollback snapshots & fork safety:** Whenever `version` in `pyproject.toml` advances to an unreleased tag `vX.Y.Z` on `HunderBlade/ObyG` `refs/heads/main`, CI creates an immutable `vX.Y.Z` tag and GitHub Release snapshot. Manual `workflow_dispatch` or fork runs only upload Actions artifacts and never publish tags or releases.

## Consequences

- Existing `0.5.0` clients already read `download_url` dynamically from `update_manifest.json` (`ObyG.infra.updater.parse_update_manifest`), so pointing `update_manifest.json` at `ObyG-Setup-<short_sha>.exe` is backward-compatible with zero client changes.
- Moving `refs/tags/latest` after upload ensures failed uploads do not advance the tag and cause `detect-release` to skip subsequent rebuilds.
- PRs touching packaging-sensitive files (`pyproject.toml`, `uv.lock`, `packaging/`, `src/ObyG/desktop.py`) run `package-smoke` on `windows-latest` before merge.
