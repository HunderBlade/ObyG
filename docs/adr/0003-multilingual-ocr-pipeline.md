# ADR 0003: Multilingual OCR, RTL/LTR Layout & Webtoon Tiling

We extended ObyG from a Japanese-only ONNX OCR pipeline (`manga_jp_en`, `manga_jp_sfx`) plus plain-Gemini Vietnamese mode (`manga_vi`) to support five explicit **Ngôn ngữ nguồn** (`jp`, `en`, `zh`, `ko`, `vi`) plus `auto` (auto-detecting other languages such as Spanish, French, Russian, Thai with `ltr` default and `_src.txt` export suffix), configurable **Chiều đọc** (`rtl` / `ltr`), and tall vertical Webtoon strips (`height / width > 2.5`) while preserving 100% backward compatibility with legacy `prompt_mode` settings.

The existing ONNX pair (`ogkalu/comic-text-and-bubble-detector` RT-DETR-v2 + `lordtrilink/manga-text-detector-v0` YOLO11s) is already script-agnostic for bubble/text localization, while Gemini handles multi-script transcription. Replacing the single `prompt_mode` enum with three orthogonal config axes (`source_language × reading_direction × include_sfx`, kept bidirectionally synchronized with `prompt_mode`) avoids a combinatorial explosion of preset modes while keeping `config.json` and existing callers compatible.

## Considered Options

- **Keep ONNX restricted to JP and route EN/ZH/KO to plain Gemini full-page OCR:** Rejected because plain Gemini `box_2d` localization drifts on dense pages and misses the higher recall of the local RT-DETR + YOLO11 ensemble.
- **Expand flat `prompt_mode` into 10+ language/direction/SFX presets:** Rejected because it conflates orthogonal concepts (**Ngôn ngữ nguồn**, **Chiều đọc**, SFX toggle) and complicates UI/policy logic.
- **Send tall Webtoon strips as a single un-tiled image to Gemini (`MARKED_IMAGE_MAX_SIDE = 768`):** Rejected because long vertical strips (e.g. `800×8000`) downscale to unreadable horizontal widths (`~76px`).

## Consequences

- `local_detector_supported()` now enables the ONNX detector for all languages (`jp`, `en`, `zh`, `ko`, `vi`, `auto`); furigana box padding (`pad_box_for_furigana`) and `ruby` extraction remain strictly scoped to `jp`.
- `panels_in_reading_order()` and `sort_boxes_reading_order()` honor `reading_direction` (`rtl` vs `ltr`).
- Pages with `height / width > 2.5` automatically trigger overlapping vertical tiling during ONNX detection (merged via global NMS/IoS) and non-splitting band partitioning for Gemini crop requests, returning unified full-page `0..1000` `box_2d` coordinates with zero overhead on standard pages (`<= 2.5`).
- `translator.py` adapts system prompts and context summaries to `source_language` (`jp`, `ko` honorifics; `zh`, `en`, `auto` natural register preserving source-language nuance), and `export.py` writes language-specific source suffixes (`_jap`, `_en`, `_zh`, `_ko`, `_src`).
