"""Search content.db: semantic, keyword and hybrid (used by the web app and ask.py).

1. Normalize the query with the same rules as the chunks (normalize.py, ar-v2). For the embedded
   query, diacritics are removed only if meta.strip_diacritics is "1" (or absent: older databases).
2. Semantic: wrap it with meta.query_format (replace "{text}"), embed it with the model/dimensions
   recorded in content.db meta, L2-normalize, score every chunk of the chosen book by dot product
   (= cosine, chunk vectors are normalized), keep the top k.
3. Keyword: FTS5 over chunks.text_norm, each query word as a prefix term, ranked by bm25.
4. Hybrid: Reciprocal Rank Fusion of both lists: score = sum(1 / (60 + rank)).
"""

from __future__ import annotations

import re
import sqlite3
import struct
import time
from dataclasses import dataclass, field
from operator import mul
from pathlib import Path

from .embed import EmbedError, EmbedSettings, _fit, _request  # noqa: F401 (EmbedError re-exported)
from .normalize import normalize

RRF_K = 60


@dataclass
class _Index:
    mtime: float
    meta: dict
    # doc_id -> (chunk ids, vectors)
    vectors: dict[str, tuple[list[int], list[tuple[float, ...]]]] = field(default_factory=dict)


_cache: dict[str, _Index] = {}


def _connect(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)


def load_index(db_path: Path) -> _Index:
    """All vectors in memory, grouped per book; reloaded when content.db changes."""
    key = str(db_path.resolve())
    mtime = db_path.stat().st_mtime
    index = _cache.get(key)
    if index and index.mtime == mtime:
        return index
    con = _connect(db_path)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))
        index = _Index(mtime, meta)
        rows = con.execute(
            "SELECT c.doc_id, c.id, v.embedding FROM chunk_vecs v JOIN chunks c ON c.id = v.chunk_id ORDER BY c.doc_id, c.ord"
        )
        for doc_id, chunk_id, blob in rows:
            ids, vecs = index.vectors.setdefault(doc_id, ([], []))
            ids.append(chunk_id)
            vecs.append(struct.unpack(f"<{len(blob) // 4}f", blob))
    finally:
        con.close()
    _cache[key] = index
    return index


def books(db_path: Path) -> list[dict]:
    con = _connect(db_path)
    try:
        return [
            {"id": doc_id, "title": title, "file_name": file_name, "pages": pages, "chunks": chunks, "vectors": vecs}
            for doc_id, title, file_name, pages, chunks, vecs in con.execute(
                "SELECT d.id, d.title, d.file_name, d.page_count,"
                " (SELECT count(*) FROM chunks c WHERE c.doc_id = d.id),"
                " (SELECT count(*) FROM chunks c JOIN chunk_vecs v ON v.chunk_id = c.id WHERE c.doc_id = d.id)"
                " FROM documents d ORDER BY d.title"
            )
        ]
    finally:
        con.close()


def pages(db_path: Path, book: str) -> list[dict]:
    """The full text of a book, page by page."""
    con = _connect(db_path)
    try:
        return [{"page": page, "text": text} for page, text in
                con.execute("SELECT page, text FROM pages WHERE doc_id = ? ORDER BY page", (book,))]
    finally:
        con.close()


def strips_diacritics(meta: dict) -> bool:
    return meta.get("strip_diacritics") != "0"


def query_text(query: str, query_format: str | None, strip_diacritics: bool = True) -> str:
    """What gets embedded for a query: normalized, wrapped by meta.query_format ("{text}" placeholder)."""
    norm = normalize(query, strip_diacritics)
    return query_format.replace("{text}", norm) if query_format else norm


_query_cache: dict[tuple, tuple[float, ...]] = {}
MAX_CACHED = 1000  # queries


def embed_query(query: str, meta: dict, base_url: str, api_key: str, query_format: str | None) -> tuple[tuple[float, ...], int, bool]:
    """(vector, tokens used, from cache). Uses the model and size that built content.db."""
    model, dims = meta.get("embedding_model"), meta.get("embedding_dims")
    if not model or not dims:
        raise ValueError("content.db has no vectors yet (meta.embedding_model is empty): run Process all with an API key")
    text = query_text(query, query_format, strips_diacritics(meta))
    key = (model, int(dims), meta.get("embedding_provider"), text)
    if key in _query_cache:
        return _query_cache[key], 0, True
    settings = EmbedSettings.for_model(model, int(dims), base_url, batch_size=1,
                                       provider=meta.get("embedding_provider") or None)
    raw, tokens = _request(settings, api_key, [text], kind="query")
    vec = tuple(_fit(raw[0], int(dims), settings.matryoshka))
    while len(_query_cache) >= MAX_CACHED:
        _query_cache.pop(next(iter(_query_cache), None), None)
    _query_cache[key] = vec
    return vec, tokens, False


def semantic(index: _Index, qvec: tuple[float, ...], book: str | None, k: int) -> list[tuple[int, float]]:
    scored: list[tuple[float, int]] = []
    for doc_id, (ids, vecs) in index.vectors.items():
        if book and doc_id != book:
            continue
        scored.extend((sum(map(mul, qvec, v)), cid) for cid, v in zip(ids, vecs))
    scored.sort(reverse=True)
    return [(cid, score) for score, cid in scored[:k]]


def fts_query(query: str) -> str | None:
    """'الصلاة الطهارة' -> '"الصلاة"* OR "الطهارة"*' (prefix terms, quotes escaped)."""
    words = [w for w in re.split(r"[^\w]+", normalize(query)) if w]
    if not words:
        return None
    return " OR ".join('"' + w.replace('"', '""') + '"*' for w in words)


def keyword(db_path: Path, query: str, book: str | None, k: int) -> list[tuple[int, float]]:
    match = fts_query(query)
    if not match:
        return []
    con = _connect(db_path)
    try:
        sql = ("SELECT c.id, bm25(chunks_fts) AS score FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"
               " WHERE chunks_fts MATCH ?" + (" AND c.doc_id = ?" if book else "") + " ORDER BY score LIMIT ?")
        params = [match, book, k] if book else [match, k]
        return [(cid, -score) for cid, score in con.execute(sql, params)]  # bm25: lower is better
    finally:
        con.close()


def rrf(*lists: list[tuple[int, float]]) -> list[tuple[int, float]]:
    scores: dict[int, float] = {}
    for results in lists:
        for rank, (cid, _) in enumerate(results, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def search(db_path: Path, query: str, book: str | None, mode: str, k: int,
           base_url: str, api_key: str | None, query_format: str | None) -> dict:
    if mode not in ("hybrid", "semantic", "keyword"):
        raise ValueError("mode must be hybrid, semantic or keyword")
    if not query.strip():
        raise ValueError("empty query")
    index = load_index(db_path)
    timings: dict[str, float] = {}
    tokens, cached = 0, None
    sem: list[tuple[int, float]] = []
    key: list[tuple[int, float]] = []
    pool = max(k * 3, 30)  # wider candidate lists make the fusion more stable

    if mode in ("hybrid", "semantic"):
        if not api_key:
            raise ValueError("no API key: semantic search needs one to embed the query (or use keyword mode)")
        t = time.perf_counter()
        qvec, tokens, cached = embed_query(query, index.meta, base_url, api_key, query_format)
        timings["embed_ms"] = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        sem = semantic(index, qvec, book, pool)
        timings["vector_ms"] = (time.perf_counter() - t) * 1000
    if mode in ("hybrid", "keyword"):
        t = time.perf_counter()
        key = keyword(db_path, query, book, pool)
        timings["keyword_ms"] = (time.perf_counter() - t) * 1000

    if mode == "semantic":
        ranked = sem[:k]
    elif mode == "keyword":
        ranked = key[:k]
    else:
        ranked = rrf(sem, key)[:k]

    sem_rank = {cid: (i + 1, s) for i, (cid, s) in enumerate(sem)}
    key_rank = {cid: (i + 1, s) for i, (cid, s) in enumerate(key)}
    con = _connect(db_path)
    try:
        rows = {}
        if ranked:
            ids = [cid for cid, _ in ranked]
            for row in con.execute(
                f"SELECT c.id, c.doc_id, d.title, c.ord, c.page_start, c.page_end, c.heading, c.text"
                f" FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE c.id IN ({','.join('?' * len(ids))})", ids
            ):
                rows[row[0]] = row
    finally:
        con.close()

    results = []
    for rank, (cid, score) in enumerate(ranked, start=1):
        _, doc_id, title, ord_, p1, p2, heading, text = rows[cid]
        results.append({
            "rank": rank, "chunk_id": cid, "doc_id": doc_id, "title": title, "ord": ord_,
            "page_start": p1, "page_end": p2, "heading": heading, "text": text, "score": score,
            "cosine": sem_rank[cid][1] if cid in sem_rank else None,
            "semantic_rank": sem_rank[cid][0] if cid in sem_rank else None,
            "keyword_rank": key_rank[cid][0] if cid in key_rank else None,
        })
    return {
        "query_normalized": normalize(query),
        "embedded_text": query_text(query, query_format, strips_diacritics(index.meta)) if mode != "keyword" else None,
        "model": index.meta.get("embedding_model"),
        "dims": index.meta.get("embedding_dims"),
        "tokens": tokens, "query_cached": cached,
        "timings": {k_: round(v, 1) for k_, v in timings.items()},
        "results": results,
    }
