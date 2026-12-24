"""The OpenRouter API key: OPENROUTER_API_KEY from the environment, else .env (git-ignored).

Shared by the admin app (embedding) and the public app (queries and answers).
Read-only: nothing writes the key, and the admin page only learns whether one is set.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
KEY_NAME = "OPENROUTER_API_KEY"


def _read_env_file() -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return values
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            values[name.strip()] = value.strip().strip('"').strip("'")
    return values


def get_api_key() -> str | None:
    key = (os.environ.get(KEY_NAME) or _read_env_file().get(KEY_NAME) or "").strip()
    if any(not "!" <= c <= "~" for c in key):
        # http.client would quote the whole Authorization header in its error message.
        raise ValueError(f"{KEY_NAME} is malformed: it contains spaces, line breaks or non-ASCII characters")
    return key or None


def has_api_key() -> bool:
    try:
        return get_api_key() is not None
    except ValueError:
        return False


def redact(text: str, key: str) -> str:
    """Error text from the API, safe to show or log."""
    return text.replace(key, "[API key]")


def env_without_key() -> dict[str, str]:
    """The environment for child programs that have no use for the key."""
    return {k: v for k, v in os.environ.items() if k.upper() != KEY_NAME}
