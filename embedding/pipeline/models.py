"""The embedding models offered in the UI: the Arabic shortlist, with what each one needs.

Prices are fetched live from OpenRouter's public catalog (GET /api/v1/embeddings/models, no key);
`price_usd_per_m` below is the fallback (checked 2026-12-21).

query_format / document_format: how a query or a chunk is wrapped before embedding.
"{text}" is the normalized text; "{instruction}" is config.embed.query_instruction.
"""

from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import asdict, dataclass, field

CATALOG_URL = "https://openrouter.ai/api/v1/embeddings/models"
PRICES_CHECKED = "2026-12-21"


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str
    price_usd_per_m: float          # fallback price per 1M input tokens
    context_tokens: int
    native_dims: int
    dims_options: tuple[int, ...]   # sizes that may be stored
    default_dims: int
    matryoshka: bool                # True: a longer vector may be cut to size (and re-normalized)
    send_dimensions: bool           # pass `dimensions` to the API
    input_type: bool = False        # pass input_type "document"/"query" (asymmetric models)
    query_format: str = "{text}"
    document_format: str = "{text}"
    arabic_notes: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)


MODELS: tuple[ModelInfo, ...] = (
    ModelInfo(
        id="qwen/qwen3-embedding-8b", label="Qwen3 Embedding 8B", price_usd_per_m=0.01,
        context_tokens=40960, native_dims=4096, dims_options=(256, 512, 768, 1024, 2048, 4096),
        default_dims=1024, matryoshka=True, send_dimensions=True,
        query_format="Instruct: {instruction}\nQuery:{text}",
        arabic_notes="Top of multilingual benchmarks (~70.6); main model in a 2026 Saudi legal-Arabic retrieval study. Best value.",
    ),
    ModelInfo(
        id="baai/bge-m3", label="BGE-M3", price_usd_per_m=0.01,
        context_tokens=8194, native_dims=1024, dims_options=(1024,), default_dims=1024,
        matryoshka=False, send_dimensions=False,
        arabic_notes="The most tested on Arabic in independent comparisons (won Arabic→Arabic and Quran tests). Open weights.",
    ),
    ModelInfo(
        id="intfloat/multilingual-e5-large", label="multilingual-e5-large", price_usd_per_m=0.01,
        context_tokens=512, native_dims=1024, dims_options=(1024,), default_dims=1024,
        matryoshka=False, send_dimensions=False,
        query_format="query: {text}", document_format="passage: {text}",
        arabic_notes="Solid older multilingual model (~0.85 nDCG on Arabic in one report).",
        warnings=("Only 512 tokens per chunk: set the chunk target to about 800 characters or text is cut off.",),
    ),
    ModelInfo(
        id="openai/text-embedding-3-large", label="OpenAI Embedding 3 Large", price_usd_per_m=0.13,
        context_tokens=8192, native_dims=3072, dims_options=(256, 512, 1024, 1536, 3072),
        default_dims=1024, matryoshka=True, send_dimensions=True,
        arabic_notes="OpenAI's best embedding model. Good multilingual quality, behind Qwen3 and Gemini on multilingual benchmarks.",
    ),
    ModelInfo(
        id="openai/text-embedding-3-small", label="OpenAI Embedding 3 Small", price_usd_per_m=0.02,
        context_tokens=8192, native_dims=1536, dims_options=(256, 512, 1024, 1536),
        default_dims=1536, matryoshka=True, send_dimensions=True,
        arabic_notes="Cheap and fast; clearly weaker than 3 Large on non-English text.",
    ),
    ModelInfo(
        id="cohere/embed-5-pro", label="Cohere Embed 5 Pro", price_usd_per_m=0.12,
        context_tokens=128000, native_dims=2048, dims_options=(256, 512, 768, 1024, 1536, 2048),
        default_dims=1024, matryoshka=True, send_dimensions=True, input_type=True,
        arabic_notes="Scored 0.94 vs 0.84 (Embed v4) on Arabic questions in a small Saudi finance test. Paid tier.",
    ),
    ModelInfo(
        # No task_type: Google asks for the task in the text itself (query and document prefixes below).
        id="google/gemini-embedding-2", label="Gemini Embedding 2", price_usd_per_m=0.20,
        context_tokens=8192, native_dims=3072, dims_options=(768, 1536, 3072), default_dims=768,
        matryoshka=True, send_dimensions=True,
        query_format="task: search result | query: {text}", document_format="title: none | text: {text}",
        arabic_notes="Google's newest embedding model (successor of 001). Its vectors are not compatible with 001's.",
    ),
    ModelInfo(
        id="google/gemini-embedding-001", label="Gemini Embedding 001", price_usd_per_m=0.15,
        context_tokens=20000, native_dims=3072, dims_options=(768, 1536, 3072), default_dims=768,
        matryoshka=True, send_dimensions=True, input_type=True,
        arabic_notes="Strong on multilingual benchmarks (~68); no Arabic-specific test found.",
    ),
)

_BY_ID = {m.id: m for m in MODELS}


def get(model_id: str) -> ModelInfo | None:
    return _BY_ID.get(model_id)


def query_format(model_id: str, instruction: str | None) -> str:
    """The query wrapper with the instruction filled in ("{text}" when the model takes none)."""
    info = get(model_id)
    fmt = info.query_format if info else "{text}"
    if "{instruction}" in fmt:
        fmt = fmt.replace("{instruction}", instruction) if instruction else "{text}"
    return fmt


def document_format(model_id: str) -> str:
    info = get(model_id)
    return info.document_format if info else "{text}"


def check_dims(model_id: str, dims: int) -> None:
    info = get(model_id)
    if info and dims not in info.dims_options:
        raise ValueError(f"{info.label} stores {', '.join(map(str, info.dims_options))} dimensions, not {dims}")


# ---------------------------------------------------------------- live prices

_live: dict = {"at": 0.0, "data": None, "error": None}


def live_catalog(max_age: float = 3600) -> tuple[dict[str, dict], str | None]:
    """{model id: {price_usd_per_m, context_tokens}} from OpenRouter, cached; (data, error)."""
    age = time.time() - _live["at"]
    if _live["data"] is not None and age < max_age:
        return _live["data"], None
    if _live["error"] is not None and age < 300:  # failed recently: don't block every request on a timeout
        return (_live["data"] or {}), _live["error"]
    try:
        with urllib.request.urlopen(CATALOG_URL, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        data = {
            m["id"]: {
                "price_usd_per_m": round(float(m["pricing"]["prompt"]) * 1_000_000, 6),
                "context_tokens": m.get("context_length"),
            }
            for m in payload.get("data", [])
        }
        _live.update(at=time.time(), data=data, error=None)
        return data, None
    except Exception as e:  # offline: fall back to the stored prices
        _live.update(at=time.time(), error=str(e))
        return (_live["data"] or {}), str(e)


def catalog() -> dict:
    """The shortlist for the UI, with live prices where available."""
    live, error = live_catalog()
    models = []
    for m in MODELS:
        row = asdict(m)
        if m.id in live:
            row["price_usd_per_m"] = live[m.id]["price_usd_per_m"]
            row["context_tokens"] = live[m.id]["context_tokens"] or m.context_tokens
            row["price_source"] = "live"
        else:
            row["price_source"] = f"as of {PRICES_CHECKED}"
        row["available"] = (m.id in live) if live else None
        models.append(row)
    return {"models": models, "error": error}


def price_per_m(model_id: str) -> float | None:
    live, _ = live_catalog()
    if model_id in live:
        return live[model_id]["price_usd_per_m"]
    info = get(model_id)
    return info.price_usd_per_m if info else None
