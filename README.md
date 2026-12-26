<p align="left">
  <img src="desktop/public/icon.png" alt="ObyG" width="72" />
</p>

# ObyG

**English** | [Tiếng Việt](README.vi.md)

[![Release](https://img.shields.io/github/v/release/HunderBlade/ObyG?label=Release)](https://github.com/HunderBlade/ObyG/releases/latest)
[![Download Windows](https://img.shields.io/badge/Download-Windows%20Installer-0078D6?logo=windows&logoColor=white)](https://github.com/HunderBlade/ObyG/releases/latest/download/ObyG-Setup.exe)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google-Gemini%20API-4285F4?logo=google&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

A Windows desktop app for batch comic/manga OCR and translation powered by **Google Gemini**. Built with a bilingual **English / Vietnamese** UI (**React + TypeScript + Edge WebView2 via `pywebview`**) over a local HTTP/SSE bridge — featuring local ONNX text-region detection, multi-threaded batching, automatic **Saved Chapters** checkpoints, and side-by-side bilingual editing.

---

## Download & Installation (Windows)

> **Direct download:** **[Download `ObyG-Setup.exe` (Latest)](https://github.com/HunderBlade/ObyG/releases/latest/download/ObyG-Setup.exe)** · **[Latest Release Notes](https://github.com/HunderBlade/ObyG/releases/latest)** · **[All Releases](https://github.com/HunderBlade/ObyG/releases)**

### Requirements
- **Windows 10 / 11 (64-bit)** (Microsoft Edge WebView2 Runtime is pre-installed on Windows 11 and modern Windows 10).
- A **Google Gemini API key** (from [Google AI Studio](https://aistudio.google.com/apikey) or Vertex AI Express).

### Installation Steps
1. Open the **[GitHub Releases](https://github.com/HunderBlade/ObyG/releases)** page (or go straight to **[Latest Release](https://github.com/HunderBlade/ObyG/releases/latest)**).
2. Under **Assets**, download **`ObyG-Setup.exe`** (rolling latest build) — or pick a pinned `vX.Y.Z` release if you want a fixed version.
3. Run **`ObyG-Setup.exe`** and follow the installer prompts.
   - If Windows SmartScreen shows *"Windows protected your PC"* (unsigned indie build), click **More info** → **Run anyway**.
4. Launch **ObyG** from the Start Menu or Desktop shortcut, then enter your Gemini API key in the Setup screen.

### Updating
- ObyG checks for updates automatically and lets you download and install new releases directly inside the app.
- User data and encrypted API keys are preserved in `%LOCALAPPDATA%\ObyG\ObyG_Data\` across updates.

---

## Key Features

- **Bilingual UI (`VI / EN`)**: Switch the entire app interface between English and Vietnamese with the `VI / EN` button in the header bar (persisted in `config.json`).
- **Multi-Threaded OCR (`1–16` threads) & Multi-Key Pool**: Process up to `200` images per batch (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tiff`) in exact `1 → N` page order, check API key health per **API Provider** (`Google AI Studio` / `Vertex AI Express`), and rotate through all configured keys automatically (including 3-round retry on **Re-OCR**).
- **Multilingual OCR & ONNX Complementary Fusion**:
  - Three independent axes: **Source Language** (`jp`, `en`, `zh`, `ko`, `vi`, `auto`), **Reading Direction** (`Right → Left` default for Japanese/English/Vietnamese manga, `Left → Right` for Manhua/Manhwa/Other), and **Keep SFX** (`[SFX]`).
  - Parallel `RT-DETR-v2` + `YOLO11s` local detection merged via WBF + agreement boost (ADR-0007, OpenCV fallback), Set-of-Mark box numbering, and Japanese Furigana (`漢字《かんじ》` rendered as `<ruby>`).
- **Flexible Translation (to Vietnamese or English)**:
  - Choose **Target Language** (`vi` Vietnamese / `en` English) in Setup or the **Translate** modal; translation automatically disables when **Source Language** matches **Target Language**.
  - Two **Translation Modes**: **Translate After** (edit lines in Edit Mode first) and **Translate Before** (auto-translate right after OCR).
  - Dedicated **Translation Model** & Thinking level, custom **Context** (inline or `.txt`), JP/KO **Honorifics** toggle, automatic context-aware translation for **Crop Regions**, default **Current Page** scope when re-translating, and instant cancellation.
- **Side-by-Side Edit Mode**:
  - Bidirectional `box_2d` selection between image and rows, multi-row **Selection Group** move/delete, one-click box deletion (`✕`), spellcheck underlines disabled in editor cells, smooth zoom/pan, full-page or multi-region **Re-OCR**, Undo/Redo, drag-and-drop reorder, split/merge lines, 3 view modes (`Switch Src/Tgt`, `3 Columns`, `Interleaved`), and `10–32px` font sizing.
- **Saved Chapters, Selective Export & Security**:
  - Automatic per-page checkpoints (stored in app data or in the OCR folder with an app backup), reopen from **Saved Chapters** (two-step delete confirmation) or exported `.txt` files, including text-only mode and folder re-attachment.
  - Independent export checkboxes (**Source**, **Translation `_vi.txt` / `_en.txt`**, **Interleaved `_bilingual.txt`**) with customizable typesetting prefixes, unified `<name>_<lang>.txt` naming for untranslated chapters, and optional **Open output folder on Close**.
  - API keys stored on disk are encrypted with **Windows DPAPI** (`PBKDF2-HMAC` fallback off Windows).

---

## Running from Source

### Requirements
- **Python `>= 3.11`** + **[`uv`](https://docs.astral.sh/uv/)**
- **Node.js `>= 20`** + `npm` (for building `desktop/`)
- Windows 10/11 (Edge WebView2 Runtime included)

### Development Setup

```powershell
# 1. Install Python dependencies
uv sync

# 2. Build desktop UI (React -> desktop/dist)
cd desktop
npm install
npm run build
cd ..

# 3. Launch the app
uv run ObyG
```

> **Data & API key storage:** Installed builds store data in `%LOCALAPPDATA%\ObyG\ObyG_Data\`; source runs use `ObyG_Data/` (gitignored). API keys are encrypted via Windows DPAPI before writing `config.json`.

---

## Edit Mode Shortcuts

| Shortcut / Action | Description |
| :--- | :--- |
| `↑` / `↓` | Move between dialogue lines |
| `Enter` | Split line at cursor into a new row below |
| `Backspace` (at start) | Merge with the previous row |
| `Ctrl+Delete` / `Ctrl+Backspace` | Delete selected row or **Selection Group** |
| `Esc` | Collapse multi-row selection to 1 row |
| `Ctrl+↑` / `Ctrl+↓` or drag `No.` | Reorder row / selection group |
| `Ctrl+Z` / `Ctrl+Y` (`Ctrl+Shift+Z`) | Undo / Redo |
| `Ctrl+T` | Toggle Source / Translation in `Switch` view |
| `←` / `→` (outside inputs) | Previous / Next page |
| `Ctrl+G` | Open quick page picker |
| `Ctrl+S` / `Ctrl+Shift+S` | **Save** (quick export `.txt`) / **Export As...** (pick new path, stay in Edit Mode) |
| Mouse wheel / Drag image | Zoom around cursor / Pan image |

---

## Testing & Packaging

```powershell
# Python unit tests & lint
uv run pytest -q
uv run ruff check src tests

# Frontend typecheck, unit tests & production build
cd desktop
npx tsc --noEmit
npm test
npm run build
cd ..

# PyInstaller bundle (--onedir) -> dist/ObyG/
uv sync --extra build
uv run pyinstaller packaging/ObyG.spec --clean --noconfirm

# Windows installer -> dist/ObyG-Setup.exe (requires Inno Setup 6)
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\ObyG.iss
```

---

## Project Structure

```text
ObyG/
├── desktop/                # React 19 + TypeScript + Tailwind v4 + Vitest frontend
│   └── src/
│       ├── api/            # REST/SSE client & TypeScript types
│       ├── features/       # layout/, setup/, editor/, modals/
│       ├── hooks/          # useEditSession, useDesktopBridge, useWorkspaceStream, useGlobalShortcuts
│       └── lib/            # i18n, rowOps, ruby, sound
├── src/ObyG/
│   ├── __main__.py         # Entrypoint -> ObyG.desktop:main
│   ├── desktop.py          # pywebview Edge WebView2 window + JsBridge
│   ├── build_info.py       # Version & build SHA
│   ├── ocr/                # onnx_detector, local_ocr_pipeline, page_ocr, prompts, layout, furigana, batch_runner
│   ├── translation/        # Translator & translation policy (VI / EN)
│   ├── editor/             # EditorState, ChapterDocument, export, txt_import
│   ├── workspace/          # WorkspaceMachine, config, CheckpointStore
│   ├── infra/              # Gemini client, key pool, rate limiter, error log, image utils, updater
│   └── server/             # Local HTTP/SSE bridge + ServerAppState facade & 5 services
├── packaging/
│   ├── ObyG.spec           # PyInstaller spec (--onedir, embeds desktop/dist)
│   └── ObyG.iss            # Inno Setup 6 script for ObyG-Setup.exe
├── docs/                   # Architecture, flows & ADRs
├── GLOSSARY.md             # Domain glossary
└── tests/                  # Python test suite (pytest)
```

---

## Code Signing Policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/) (application pending approval).

- **Committers and Reviewers:** `HunderBlade`
- **Approvers:** `HunderBlade`
- **Build Integrity:** All Windows release binaries (`ObyG.exe` and `ObyG-Setup.exe`) are built strictly from this public repository on GitHub-hosted runners via [`.github/workflows/release-latest.yml`](.github/workflows/release-latest.yml).
- **Privacy Policy:** ObyG runs locally on your machine, does not collect telemetry, and only sends images/text directly to the Google Gemini API endpoint using the API key you provide.
