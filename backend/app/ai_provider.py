"""Selects the generative AI backend from the AI_PROVIDER environment variable."""
from __future__ import annotations

import os


def ai_provider() -> str:
    value = os.getenv("AI_PROVIDER", "mistral").strip().lower()
    if value not in {"mistral", "gemini"}:
        raise RuntimeError(f"Unsupported AI_PROVIDER '{value}'; use 'mistral' or 'gemini'")
    return value


def ai_configured() -> bool:
    key = "GEMINI_API_KEY" if ai_provider() == "gemini" else "MISTRAL_API_KEY"
    return bool(os.getenv(key))
