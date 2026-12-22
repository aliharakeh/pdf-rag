"""Step 3: a vector for every chunk, through an OpenAI-compatible embeddings API (OpenRouter).

Vectors are cached per book in output/<book>/embeddings.sqlite, keyed by (model, dimensions,
sha256 of the chunk's text_embed). Re-running, re-chunking or rebuilding content.db only
calls the API for text that was never embedded with that model and size.

Every stored vector is L2-normalized float32 (little-endian), so cosine similarity
is a plain dot product. If the API returns a longer vector than asked (it ignored
`dimensions`), it is cut to size and re-normalized: valid for Matryoshka-trained models such
as Qwen3-Embedding.
"""

from __future__ import annotations

import json
import math
import sqlite3
import struct
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .apikey import redact
from .books import Book


@dataclass(frozen=True)
class EmbedSettings:
    model: str
    dimensions: int
    base_url: str = "https://openrouter.ai/api/v1"
    batch_size: int = 64
    provider: str | None = None
    document_format: str = "{text}"   # how a chunk is wrapped (e5: "passage: {text}")
    send_dimensions: bool = True      # pass `dimensions` to the API
    matryoshka: bool = True           # a longer vector may be cut to size
    input_type: bool = False          # pass input_type "document"/"query"

    @property
    def cache_model(self) -> str:
        """Cache key for the model: includes the document wrapper, since it changes the vectors."""
        return self.model if self.document_format == "{text}" else f"{self.model}|{self.document_format}"

    @classmethod
    def for_model(cls, model: str, dimensions: int, base_url: str, batch_size: int = 64,
                  provider: str | None = None) -> "EmbedSettings":
        """Settings with the model's needs from the registry (unknown models: plain text, `dimensions` sent)."""
        from .models import get
        info = get(model)
        if info is None:
            return cls(model, dimensions, base_url, batch_size, provider)
        return cls(model, dimensions, base_url, batch_size, provider,
                   document_format=info.document_format, send_dimensions=info.send_dimensions,
                   matryoshka=info.matryoshka, input_type=info.input_type)


class EmbedError(RuntimeError):
    pass


def pack(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _fit(vector: list[float], dims: int, matryoshka: bool = True) -> list[float]:
    if len(vector) < dims:
        raise EmbedError(f"the model returned {len(vector)} dimensions, fewer than the {dims} asked for")
    if len(vector) > dims and not matryoshka:
        raise EmbedError(f"the model returned {len(vector)} dimensions and cannot be cut to {dims}: set dimensions to {len(vector)}")
    vector = vector[:dims]
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


class Cache:
    def __init__(self, book: Book):
        self.con = sqlite3.connect(book.folder / "embeddings.sqlite")
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS vecs (model TEXT NOT NULL, dims INTEGER NOT NULL,"
            " text_sha TEXT NOT NULL, embedding BLOB NOT NULL, created_at TEXT NOT NULL,"
            " PRIMARY KEY (model, dims, text_sha)) WITHOUT ROWID"
        )

    def get(self, model: str, dims: int, shas: list[str]) -> dict[str, bytes]:
        found: dict[str, bytes] = {}
        for i in range(0, len(shas), 500):
            part = shas[i:i + 500]
            rows = self.con.execute(
                f"SELECT text_sha, embedding FROM vecs WHERE model = ? AND dims = ?"
                f" AND text_sha IN ({','.join('?' * len(part))})",
                [model, dims, *part],
            )
            found.update(rows)
        return found

    def put(self, model: str, dims: int, items: list[tuple[str, bytes]]) -> None:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self.con:
            self.con.executemany(
                "INSERT OR REPLACE INTO vecs (model, dims, text_sha, embedding, created_at) VALUES (?, ?, ?, ?, ?)",
                [(model, dims, sha, blob, now) for sha, blob in items],
            )

    def close(self) -> None:
        self.con.close()


def cached_shas(book: Book, settings: EmbedSettings, shas: list[str]) -> set[str]:
    """Which of these chunk hashes already have a vector for this model and size."""
    if not shas or not (book.folder / "embeddings.sqlite").exists():
        return set()
    cache = Cache(book)
    try:
        return set(cache.get(settings.cache_model, settings.dimensions, shas))
    finally:
        cache.close()


def cached_vectors(book: Book, chunks: list[dict], settings: EmbedSettings) -> dict[str, bytes]:
    """Vectors already in the book's cache for these chunks (no API calls)."""
    if not (book.folder / "embeddings.sqlite").exists():
        return {}
    cache = Cache(book)
    try:
        return cache.get(settings.cache_model, settings.dimensions, list(dict.fromkeys(c["text_sha"] for c in chunks)))
    finally:
        cache.close()


def _request(settings: EmbedSettings, api_key: str, texts: list[str],
             kind: str = "document") -> tuple[list[list[float]], int]:
    body: dict = {"model": settings.model, "input": texts, "encoding_format": "float"}
    if settings.send_dimensions:
        body["dimensions"] = settings.dimensions
    if settings.input_type:
        body["input_type"] = kind
    if settings.provider:
        # Pin one provider: the same open model served elsewhere may give slightly different vectors.
        body["provider"] = {"order": [settings.provider], "allow_fallbacks": False}
    try:
        return _post(settings, api_key, body, len(texts))
    except EmbedError as e:
        # input_type is optional: if this model/provider refuses it, retry once without.
        if "input_type" in body and "HTTP 400" in str(e):
            body.pop("input_type")
            return _post(settings, api_key, body, len(texts))
        raise


def _post(settings: EmbedSettings, api_key: str, body: dict, count: int) -> tuple[list[list[float]], int]:
    request = urllib.request.Request(
        settings.base_url + "/embeddings",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    request.add_unredirected_header("Authorization", f"Bearer {api_key}")  # never follows a redirect
    delay = 2.0
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            detail = redact(e.read().decode("utf-8", "replace"), api_key)[:500]
            if e.code in (408, 429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(delay)
                delay *= 2
                continue
            raise EmbedError(f"HTTP {e.code} from the embeddings API: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 4:
                time.sleep(delay)
                delay *= 2
                continue
            raise EmbedError(f"cannot reach the embeddings API: {e}") from None

    if "data" not in payload:
        raise EmbedError(f"unexpected API response: {redact(json.dumps(payload), api_key)[:500]}")
    data = sorted(payload["data"], key=lambda d: d["index"])
    if len(data) != count:
        raise EmbedError(f"asked for {count} vectors, got {len(data)}")
    tokens = int((payload.get("usage") or {}).get("prompt_tokens") or 0)
    return [d["embedding"] for d in data], tokens


def embed_chunks(book: Book, chunks: list[dict], settings: EmbedSettings, api_key: str,
                 log: Callable[[str], None] = print) -> tuple[dict[str, bytes], int]:
    """Vectors for every chunk (by text_sha), from the cache or the API. Returns (vectors, tokens used)."""
    shas = list(dict.fromkeys(c["text_sha"] for c in chunks))
    text_of = {c["text_sha"]: settings.document_format.replace("{text}", c["text_embed"]) for c in chunks}
    cache = Cache(book)
    try:
        vectors = cache.get(settings.cache_model, settings.dimensions, shas)
        missing = [s for s in shas if s not in vectors]
        if missing:
            log(f"    {len(vectors)} cached, {len(missing)} to embed with {settings.model} ({settings.dimensions}d)")
        tokens = 0
        for start in range(0, len(missing), settings.batch_size):
            batch = missing[start:start + settings.batch_size]
            raw, used = _request(settings, api_key, [text_of[s] for s in batch], kind="document")
            tokens += used
            blobs = [(sha, pack(_fit(vec, settings.dimensions, settings.matryoshka))) for sha, vec in zip(batch, raw)]
            cache.put(settings.cache_model, settings.dimensions, blobs)  # saved per batch: an interrupted run loses nothing
            vectors.update(blobs)
            log(f"    embedded {min(start + len(batch), len(missing))}/{len(missing)}")
        return vectors, tokens
    finally:
        cache.close()
