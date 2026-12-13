"""Translation policy: when ObyG translates and when translation UI is available.

Pure logic with no Tk or server imports, so the Tk UI and the HTTP server both adapt it.
"""

from __future__ import annotations

from dataclasses import dataclass

from ObyG.workspace.config import (
    PROMPT_MODE_MANGA_VI,
    SOURCE_LANG_VI,
    TRANSLATION_MODE_BEFORE,
    normalize_prompt_mode,
    normalize_source_language,
    normalize_translation_mode,
)


@dataclass(frozen=True)
class TranslationPolicy:
    """Outcome of the policy for one (translation mode, prompt mode, content) combination."""

    enabled: bool
    """Translation tools and the Vietnamese column are available."""

    auto_after_ocr: bool
    """Translation should start by itself as soon as OCR completes."""


def resolve_translation_policy(
    translation_mode: object,
    prompt_mode: object,
    has_source_text: bool = True,
    source_language: object = None,
) -> TranslationPolicy:
    """Decide translation behaviour.

    Vietnamese source pages (``source_language == 'vi'`` or legacy ``manga_vi``)
    disable translation regardless of the user's translation mode. Auto translation
    additionally needs mode ``before`` and some source text to translate.
    """
    if source_language is not None:
        enabled = normalize_source_language(source_language) != SOURCE_LANG_VI
    else:
        enabled = normalize_prompt_mode(prompt_mode) != PROMPT_MODE_MANGA_VI
    auto = (
        enabled
        and normalize_translation_mode(translation_mode) == TRANSLATION_MODE_BEFORE
        and bool(has_source_text)
    )
    return TranslationPolicy(enabled=enabled, auto_after_ocr=auto)
