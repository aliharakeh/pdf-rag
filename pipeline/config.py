"""Settings for the web app and the command line, stored in config.json.

The web app's admins may change only the UI_SECTIONS. Models, endpoints and everything else about API usage
is edited by hand in the file: the API key is sent to embed.base_url, so a browser must never set it.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
UI_SECTIONS = ("extract", "chunk")
# It becomes an argument of the OCR program, so nothing that looks like an option or a path.
LANG_RE = re.compile(r"[A-Za-z]+([-_][A-Za-z0-9]+)*([+,] ?[A-Za-z]+([-_][A-Za-z0-9]+)*)*")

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
    # Answering questions (RAG steps 2-3): retrieve chunks, put them in the prompt, ask a chat model.
    # Same OpenRouter key and base_url as the embeddings.
    "answer": {
        "model": "deepseek/deepseek-v4.1-flash-1214",
        "mode": "hybrid",            # how chunks are retrieved: hybrid, semantic or keyword
        "k": 8,                      # chunks retrieved per question
        "max_context_chars": 16000,  # chunk text sent to the model at most
        "temperature": 0.2,
        "max_tokens": 2000,
        "reasoning": "off",          # off, low, medium or high (thinking before answering: slower, costlier)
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
    if ex["lang"] and (len(ex["lang"]) > 100 or not LANG_RE.fullmatch(ex["lang"])):
        raise ValueError("extract.lang must be a language code such as ar, or several with + or , between them")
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

    an = cfg["answer"]
    an["model"] = str(an["model"]).strip()
    if not an["model"]:
        raise ValueError("answer.model is required")
    if an["mode"] not in ("hybrid", "semantic", "keyword"):
        raise ValueError("answer.mode must be hybrid, semantic or keyword")
    an["k"] = int(an["k"])
    an["max_context_chars"] = int(an["max_context_chars"])
    an["temperature"] = float(an["temperature"])
    an["max_tokens"] = int(an["max_tokens"])
    if not 1 <= an["k"] <= 50:
        raise ValueError("answer.k must be between 1 and 50")
    if not 1000 <= an["max_context_chars"] <= 400000:
        raise ValueError("answer.max_context_chars must be between 1000 and 400000")
    if not 0 <= an["temperature"] <= 2:
        raise ValueError("answer.temperature must be between 0 and 2")
    if not 64 <= an["max_tokens"] <= 64000:
        raise ValueError("answer.max_tokens must be between 64 and 64000")
    if an["reasoning"] not in ("off", "low", "medium", "high"):
        raise ValueError("answer.reasoning must be off, low, medium or high")
    return cfg


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def load_config(path: Path = CONFIG_PATH) -> dict:
    return validate(_merge(DEFAULTS, _read(path)))


def save_ui_config(changes: dict, path: Path = CONFIG_PATH) -> None:
    """Save the sections the web app may edit; the rest of config.json is kept as it is."""
    if not isinstance(changes, dict) or not all(isinstance(v, dict) for v in changes.values()):
        raise ValueError("settings must be an object of sections")
    refused = sorted(set(changes) - set(UI_SECTIONS))
    if refused:
        raise ValueError(f"only editable in config.json on the server: {', '.join(refused)}")
    stored = _read(path)
    merged = validate(_merge(_merge(DEFAULTS, stored), changes))
    stored.update({name: merged[name] for name in changes})
    path.write_text(json.dumps(stored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
