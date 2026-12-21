"""RAG steps 2 and 3: answer a question from the books.

1. Retrieve: search.search() over content.db (hybrid by default) for the question.
2. Augment: the top chunks become numbered sources [1], [2]... in the prompt, in rank order,
   up to answer.max_context_chars characters of chunk text.
3. Generate: an OpenRouter chat model (default DeepSeek V4.1 Flash) answers from those sources
   only, citing them as [n], in the language of the question. Streamed token by token.

Uses the same OpenRouter key and base URL as the embeddings.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import search

DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1214"
MODEL_SUGGESTIONS = [
    ("deepseek/deepseek-v4.1-flash-1214", "DeepSeek V4.1 Flash (Dec 14), pinned"),
    ("~deepseek/deepseek-flash-latest", "always the newest DeepSeek Flash"),
    ("~deepseek/deepseek-pro-latest", "DeepSeek Pro, stronger, ~20x the price"),
]
REASONING = ("off", "low", "medium", "high")
CATALOG_URL = "https://openrouter.ai/api/v1/models"

SYSTEM_PROMPT = """You answer questions about the user's books. You are given numbered sources: passages \
retrieved from those books for this question. Answer from them.

Rules:
- Use only what the sources say. Do not add facts, rulings, dates or quotations from your own knowledge.
- Cite the sources behind every statement with their numbers in square brackets, e.g. [2] or [1][4].
- If the sources do not contain the answer, say so plainly and do not guess. If they answer only part \
of the question, answer that part and say what is missing.
- If sources disagree, give each view with its citation.
- Write the whole answer in the language of the question, with no words from other languages (these \
instructions are in English only for you). For an Arabic question, write clear Modern Standard Arabic.
- Keep exact wording when it matters (definitions, verses, hadith, rulings): quote it briefly, with its citation.
- Start with the direct answer, then supporting detail. Short paragraphs or "- " bullet lists; no tables."""


class AnswerError(RuntimeError):
    pass


@dataclass(frozen=True)
class AnswerSettings:
    model: str = DEFAULT_MODEL
    mode: str = "hybrid"           # retrieval: hybrid | semantic | keyword
    k: int = 8                     # chunks retrieved
    max_context_chars: int = 16000 # chunk text budget in the prompt
    temperature: float = 0.2
    max_tokens: int = 2000
    reasoning: str = "off"         # off | low | medium | high
    base_url: str = "https://openrouter.ai/api/v1"

    @classmethod
    def from_config(cls, cfg: dict, **overrides) -> "AnswerSettings":
        a = cfg["answer"]
        values = {k: a[k] for k in ("model", "mode", "k", "max_context_chars", "temperature", "max_tokens", "reasoning")}
        values["base_url"] = cfg["embed"]["base_url"]
        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**values)


# ---------------------------------------------------------------- step 1: retrieve

def retrieve(db_path: Path, question: str, book: str | None, settings: AnswerSettings,
             api_key: str | None, query_format: str | None) -> dict:
    """search.search() with the answer settings; keyword-only when content.db has no vectors yet."""
    mode = settings.mode
    meta = search.load_index(db_path).meta
    note = None
    if mode != "keyword" and not meta.get("embedding_model"):
        mode, note = "keyword", "content.db has no vectors yet: keyword retrieval only"
    result = search.search(db_path, question, book, mode, settings.k, settings.base_url, api_key, query_format)
    result["mode"] = mode
    result["note"] = note
    return result


# ---------------------------------------------------------------- step 2: augment

def select_sources(results: list[dict], max_chars: int) -> list[dict]:
    """Numbered sources in rank order, within the character budget (always at least one)."""
    sources: list[dict] = []
    used = 0
    for r in results:
        if sources and used + len(r["text"]) > max_chars:
            break
        used += len(r["text"])
        sources.append({**r, "n": len(sources) + 1})
    return sources


def _pages(s: dict) -> str:
    return f"page {s['page_start']}" if s["page_start"] == s["page_end"] else f"pages {s['page_start']}-{s['page_end']}"


def build_messages(question: str, sources: list[dict]) -> list[dict]:
    blocks = []
    for s in sources:
        head = f"[{s['n']}] {s['title']}, {_pages(s)}" + (f", section: {s['heading']}" if s.get("heading") else "")
        blocks.append(f"{head}\n{s['text'].strip()}")
    user = "Sources:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question.strip()}"
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


# ---------------------------------------------------------------- step 3: generate

def _body(settings: AnswerSettings, messages: list[dict]) -> dict:
    body: dict = {
        "model": settings.model, "messages": messages, "stream": True,
        "temperature": settings.temperature, "max_tokens": settings.max_tokens,
        "usage": {"include": True},
    }
    if settings.reasoning == "off":
        body["reasoning"] = {"enabled": False}
    else:
        body["reasoning"] = {"effort": settings.reasoning, "exclude": True}
    return body


def _open(settings: AnswerSettings, api_key: str, body: dict):
    request = urllib.request.Request(
        settings.base_url + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                 "Accept": "text/event-stream"},
        method="POST",
    )
    delay = 2.0
    for attempt in range(4):
        try:
            return urllib.request.urlopen(request, timeout=180)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            if e.code in (408, 429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise AnswerError(f"HTTP {e.code} from the chat API: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise AnswerError(f"cannot reach the chat API: {e}") from None
    raise AnswerError("unreachable")


def generate(settings: AnswerSettings, api_key: str, messages: list[dict]) -> Iterator[dict]:
    """Stream the answer: {"type": "delta", "text"} events, then one {"type": "done", ...}."""
    started = time.perf_counter()
    first_token_ms = None
    usage: dict = {}
    model = settings.model
    finish = None
    response = _open(settings, api_key, _body(settings, messages))
    try:
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue  # blank lines and ": OPENROUTER PROCESSING" keep-alives
            data = line[5:].strip()
            if data == "[DONE]":
                break
            event = json.loads(data)
            if event.get("error"):
                err = event["error"]
                raise AnswerError(f"the chat API failed mid-answer: {err.get('message', err) if isinstance(err, dict) else err}")
            model = event.get("model") or model
            usage = event.get("usage") or usage
            for choice in event.get("choices") or []:
                text = (choice.get("delta") or {}).get("content")
                if text:
                    if first_token_ms is None:
                        first_token_ms = (time.perf_counter() - started) * 1000
                    yield {"type": "delta", "text": text}
                finish = choice.get("finish_reason") or finish
    finally:
        response.close()
    details = usage.get("completion_tokens_details") or {}
    yield {
        "type": "done", "model": model, "finish_reason": finish,
        "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": details.get("reasoning_tokens"), "cost_usd": usage.get("cost"),
        "first_token_ms": round(first_token_ms) if first_token_ms is not None else None,
        "total_ms": round((time.perf_counter() - started) * 1000),
    }


# ---------------------------------------------------------------- all three steps

def ask(db_path: Path, question: str, book: str | None, settings: AnswerSettings,
        api_key: str | None, query_format: str | None) -> Iterator[dict]:
    """Events: "retrieval" (sources), "delta"*, "done". Retrieval errors raise before the first event."""
    if not api_key:
        raise ValueError("no API key: answering needs an OpenRouter key (Settings)")
    t = time.perf_counter()
    found = retrieve(db_path, question, book, settings, api_key, query_format)
    sources = select_sources(found["results"], settings.max_context_chars)
    yield {
        "type": "retrieval", "mode": found["mode"], "note": found["note"],
        "retrieval_ms": round((time.perf_counter() - t) * 1000),
        "query_normalized": found["query_normalized"],
        "sources": [{k: s[k] for k in ("n", "doc_id", "title", "page_start", "page_end", "heading", "text",
                                        "score", "semantic_rank", "keyword_rank")} for s in sources],
    }
    if not sources:
        yield {"type": "done", "model": None, "no_sources": True}
        return
    yield from generate(settings, api_key, build_messages(question, sources))


# ---------------------------------------------------------------- model price (for the settings)

_catalog: dict = {"at": 0.0, "data": None, "error": None}


def model_info(model_id: str) -> dict:
    """Live OpenRouter price and context for a chat model; cached for an hour."""
    age = time.time() - _catalog["at"]
    if _catalog["data"] is None or age > 3600:
        if _catalog["error"] is None or age > 300:
            try:
                with urllib.request.urlopen(CATALOG_URL, timeout=15) as response:
                    rows = json.loads(response.read().decode("utf-8"))["data"]
                _catalog.update(at=time.time(), error=None, data={
                    m["id"]: {"name": m.get("name"), "context_tokens": m.get("context_length"),
                              "input_usd_per_m": float(m["pricing"]["prompt"]) * 1e6,
                              "output_usd_per_m": float(m["pricing"]["completion"]) * 1e6}
                    for m in rows if m.get("pricing")})
            except (OSError, ValueError, KeyError) as e:
                _catalog.update(at=time.time(), error=str(e))
    data = _catalog["data"] or {}
    info = data.get(model_id)
    return {"id": model_id, "found": info is not None, **(info or {}),
            "error": None if data else _catalog["error"],
            "suggestions": [{"id": i, "note": n} for i, n in MODEL_SUGGESTIONS]}
