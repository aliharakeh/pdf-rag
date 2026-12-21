"""The embeddings API key: OPENROUTER_API_KEY from the environment, else embedding/.env (git-ignored)."""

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
    return os.environ.get(KEY_NAME) or _read_env_file().get(KEY_NAME) or None


def key_source() -> str | None:
    """Where the key comes from: 'environment', '.env' or None."""
    if os.environ.get(KEY_NAME):
        return "environment"
    if _read_env_file().get(KEY_NAME):
        return ".env"
    return None


def save_api_key(key: str | None) -> None:
    """Write (or with None/empty, remove) the key in embedding/.env, keeping other lines."""
    values = _read_env_file()
    if key:
        values[KEY_NAME] = key.strip()
    else:
        values.pop(KEY_NAME, None)
    ENV_PATH.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
