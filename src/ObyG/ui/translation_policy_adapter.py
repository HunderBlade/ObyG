"""Tk adapter for the translation policy: reads widgets/attributes off a UI host."""

from __future__ import annotations

from typing import Any

from ObyG.core.config import DEFAULT_PROMPT_MODE, TRANSLATION_MODE_AFTER
from ObyG.core.translation_policy import TranslationPolicy, resolve_translation_policy


def host_translation_policy(host: Any, has_source_text: bool = True) -> TranslationPolicy:
    """Resolve the policy from a UI host's prompt/translation widgets (or plain attributes)."""
    state = host.__dict__
    prompt_combo = state.get("combo_prompt_mode")
    prompt_mode = prompt_combo.get() if prompt_combo is not None else DEFAULT_PROMPT_MODE

    trans_combo = state.get("combo_translation_mode")
    if trans_combo is not None:
        translation_mode = trans_combo.get()
    elif "translation_mode" in state:
        translation_mode = state["translation_mode"]
    else:
        translation_mode = TRANSLATION_MODE_AFTER
    return resolve_translation_policy(translation_mode, prompt_mode, has_source_text)
