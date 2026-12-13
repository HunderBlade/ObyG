"""Translation policy: when ObyG translates and when translation UI is available.

Pure logic with no Tk or server imports, so the Tk UI and the HTTP server both adapt it.
"""

from __future__ import annotations

from dataclasses import dataclass

from ObyG.workspace.config import (
    PROMPT_MODE_MANGA_VI,
    TRANSLATION_MODE_BEFORE,
    normalize_prompt_mode,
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
) -> TranslationPolicy:
    """Decide translation behaviour.

    The Manga VI prompt already produces Vietnamese, so it disables translation
    regardless of the user's translation mode. Auto translation additionally needs
    mode ``before`` and some source text to translate.
    """
    enabled = normalize_prompt_mode(prompt_mode) != PROMPT_MODE_MANGA_VI
    auto = (
        enabled
        and normalize_translation_mode(translation_mode) == TRANSLATION_MODE_BEFORE
        and bool(has_source_text)
    )
    return TranslationPolicy(enabled=enabled, auto_after_ocr=auto)
