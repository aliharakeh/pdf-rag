"""Pipeline settings, stored in embedding/config.json (edited by hand or from the web UI)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"

DEFAULTS: dict = {
    "extract": {"ocr": "auto", "lang": None},
    "chunk": {"target_chars": 1200, "max_chars": 2000, "overlap_chars": 200},
    "embed": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "qwen/qwen3-embedding-8b",
        "dimensions": 1024,
        "batch_size": 64,
        "provider": None,
        # Prefixed to search queries only (not chunks) for instruction-aware models such as Qwen3-Embedding.
        # Set to null for models without instructions (bge-m3, OpenAI...).
        "query_instruction": "Given a question, retrieve passages from the book that answer it",
        # Remove Arabic diacritics (harakat, shadda, tanween, sukun...) from the text sent to the
        # embeddings API, for chunks and queries alike. Keyword search ignores them either way.
        "strip_diacritics": True,
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif key in out:
            out[key] = value
    return out


def validate(cfg: dict) -> dict:
    """Check types and ranges; raises ValueError with a readable message."""
    ex, ch, em = cfg["extract"], cfg["chunk"], cfg["embed"]
    if ex["ocr"] not in ("off", "auto", "force"):
        raise ValueError("extract.ocr must be off, auto or force")
    ex["lang"] = (str(ex["lang"]).strip() or None) if ex["lang"] else None
    for key in ("target_chars", "max_chars", "overlap_chars"):
        ch[key] = int(ch[key])
    if not 200 <= ch["target_chars"] <= ch["max_chars"] <= 20000:
        raise ValueError("chunk sizes must satisfy 200 <= target_chars <= max_chars <= 20000")
    if not 0 <= ch["overlap_chars"] < ch["target_chars"]:
        raise ValueError("chunk.overlap_chars must be between 0 and target_chars")
    em["model"] = str(em["model"]).strip()
    em["base_url"] = str(em["base_url"]).strip().rstrip("/")
    em["dimensions"] = int(em["dimensions"])
    em["batch_size"] = int(em["batch_size"])
    em["provider"] = (str(em["provider"]).strip() or None) if em["provider"] else None
    em["query_instruction"] = (str(em["query_instruction"]).strip() or None) if em["query_instruction"] else None
    if not isinstance(em["strip_diacritics"], bool):
        raise ValueError("embed.strip_diacritics must be true or false")
    if not em["model"]:
        raise ValueError("embed.model is required")
    if not 32 <= em["dimensions"] <= 8192:
        raise ValueError("embed.dimensions must be between 32 and 8192")
    if not 1 <= em["batch_size"] <= 512:
        raise ValueError("embed.batch_size must be between 1 and 512")
    from .models import check_dims
    check_dims(em["model"], em["dimensions"])
    return cfg


def load_config(path: Path = CONFIG_PATH) -> dict:
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        stored = {}
    return validate(_merge(DEFAULTS, stored))


def save_config(cfg: dict, path: Path = CONFIG_PATH) -> dict:
    cfg = validate(_merge(DEFAULTS, cfg))
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg
