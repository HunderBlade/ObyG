"""Translation policy: when ObyG translates and when translation UI is available.

Pure logic with no Tk or server imports, so the Tk UI and the HTTP server both adapt it.
"""

from __future__ import annotations

from dataclasses import dataclass

from ObyG.workspace.config import (
    DEFAULT_TARGET_LANGUAGE,
    PROMPT_MODE_MANGA_VI,
    SOURCE_LANG_VI,
    TRANSLATION_MODE_BEFORE,
    normalize_prompt_mode,
    normalize_source_language,
    normalize_target_language,
    normalize_translation_mode,
)


@dataclass(frozen=True)
class TranslationPolicy:
    """Outcome of the policy for one (translation mode, prompt mode, content) combination."""

    enabled: bool
    """Translation tools and the translated column are available."""

    auto_after_ocr: bool
    """Translation should start by itself as soon as OCR completes."""


def resolve_translation_policy(
    translation_mode: object,
    prompt_mode: object,
    has_source_text: bool = True,
    source_language: object = None,
    target_language: object = DEFAULT_TARGET_LANGUAGE,
) -> TranslationPolicy:
    """Decide translation behaviour.

    Translation is disabled when source language equals target language
    (e.g. ``vi -> vi`` or ``en -> en``). Auto translation additionally needs
    mode ``before`` and some source text to translate.
    """
    eff_target = normalize_target_language(target_language)
    if source_language is not None:
        eff_source = normalize_source_language(source_language)
    else:
        eff_source = (
            SOURCE_LANG_VI
            if normalize_prompt_mode(prompt_mode) == PROMPT_MODE_MANGA_VI
            else "jp"
        )
    enabled = eff_source != eff_target
    auto = (
        enabled
        and normalize_translation_mode(translation_mode) == TRANSLATION_MODE_BEFORE
        and bool(has_source_text)
    )
    return TranslationPolicy(enabled=enabled, auto_after_ocr=auto)
