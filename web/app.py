"""The web app: ask questions and search the books; admins also manage the books and their embedding.

    python web/app.py [--port 8765] [--no-browser] [--login]

Asking and searching read content.db and change nothing. Everything below /api/admin/ is in admin.py.
Models come from config.json and the API key from OPENROUTER_API_KEY. Listens on 127.0.0.1 only.
Behind a login such as central-auth (--login), guests open Ask and Search, and only admins get the rest.
"""

from __future__ import annotations

import json
from http import HTTPStatus

from common import Dirs, Quota, serve  # first: makes `pipeline` importable
from admin import JOB, AdminRoutes

from pipeline import answer, apikey, models, search
from pipeline.config import load_config
from pipeline.db import summarize


MAX_QUERY = 4000  # characters
QUOTA = Quota(30)


def book_filter(body: dict) -> str | None:
    book = body.get("book") or None
    if book is not None and not isinstance(book, str):
        raise ValueError("book must be the name of a book")
    return book


def db_meta() -> dict:
    return (summarize(Dirs.db()) or {}).get("meta") or {}


def query_format(meta: dict) -> str | None:
    """The query wrapper content.db was built for (older databases: derived from the registry)."""
    if meta.get("query_format"):
        return meta["query_format"]
    if meta.get("embedding_model"):
        fmt = models.query_format(meta["embedding_model"], load_config()["embed"]["query_instruction"])
        return None if fmt == "{text}" else fmt
    return None


def book_rows() -> list[dict]:
    """The books in content.db. The PDF itself may have been removed from input/ since."""
    rows = []
    for b in search.books(Dirs.db()) if Dirs.db().exists() else []:
        is_text = b["file_name"].lower().endswith(".txt")
        rows.append(b | {"kind": "text" if is_text else "pdf",
                         "has_pdf": not is_text and (Dirs.input / b["file_name"]).is_file()})
    return rows


def get_book(book_id: str) -> dict:
    for book in book_rows():
        if book["id"] == book_id:
            return book
    raise LookupError(f"no book named {book_id!r}")


class Handler(AdminRoutes):
    def api_get(self, parts: list[str], query: dict) -> bool:
        if parts[:2] == ["api", "admin"]:
            return self.admin_get(parts[2:], query)
        if parts == ["api", "info"]:
            meta = db_meta()
            cfg = load_config()["answer"]
            return self._json({
                "books": [{k: b[k] for k in ("id", "title", "kind", "has_pdf")} for b in book_rows()],
                "answer": {k: cfg[k] for k in ("model", "mode", "k", "reasoning")},
                "meta": {k: meta.get(k) for k in ("embedding_model", "embedding_dims")} if meta else None,
                "query_format": query_format(meta),
            })
        if len(parts) == 4 and parts[:2] == ["api", "books"]:
            book = get_book(parts[2])
            if parts[3] == "pages":
                return self._json(search.pages(Dirs.db(), book["id"]))
            if parts[3] == "pdf" and book["has_pdf"]:
                return self._file(Dirs.input / book["file_name"], "application/pdf")
        return False

    def api_post(self, parts: list[str], body: dict) -> bool:
        if parts[:2] == ["api", "admin"]:
            return self.admin_post(parts[2:], body)
        if parts not in (["api", "search"], ["api", "ask"]):
            return False
        if not Dirs.db().exists():
            raise ValueError("there are no books to search yet")
        if self._user() and (wait := QUOTA.wait(self._user())):
            return self._error(HTTPStatus.TOO_MANY_REQUESTS, f"too many requests: try again in {wait} seconds")
        return self._search(body) if parts[1] == "search" else self._ask(body)

    # -- POST /api/search {query, book, mode, k, use_query_format}
    def _search(self, body: dict) -> bool:
        query = str(body.get("query", ""))
        if len(query) > MAX_QUERY:
            raise ValueError(f"search too long ({MAX_QUERY} characters at most)")
        fmt = query_format(db_meta()) if body.get("use_query_format", True) else None
        try:
            return self._json(search.search(
                Dirs.db(), query, book_filter(body),
                str(body.get("mode", "hybrid")), max(1, min(50, int(body.get("k", 10)))),
                load_config()["embed"]["base_url"], apikey.get_api_key(), fmt,
            ))
        except search.EmbedError as e:
            return self._error(HTTPStatus.BAD_GATEWAY, str(e))

    # -- POST /api/ask {question, book}: retrieve → augment → generate, streamed as NDJSON events
    def _ask(self, body: dict) -> bool:
        question = str(body.get("question", "")).strip()
        if not question:
            raise ValueError("empty question")
        if len(question) > MAX_QUERY:
            raise ValueError(f"question too long ({MAX_QUERY} characters at most)")
        settings = answer.AnswerSettings.from_config(load_config())
        events = answer.ask(Dirs.db(), question, book_filter(body), settings,
                            apikey.get_api_key(), query_format(db_meta()))
        try:
            first = next(events)  # retrieval problems are plain JSON errors, before the stream starts
        except (search.EmbedError, answer.AnswerError) as e:
            return self._error(HTTPStatus.BAD_GATEWAY, str(e))

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def send(event: dict) -> None:
            self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()

        try:
            send(first | {"settings": {k: getattr(settings, k) for k in ("model", "k", "max_context_chars", "reasoning")}})
            try:
                for event in events:
                    send(event)
            except (answer.AnswerError, ValueError) as e:
                send({"type": "error", "error": str(e)})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # the page stopped reading (Stop button): drop the upstream request too
        finally:
            events.close()
        return True


if __name__ == "__main__":
    try:
        serve(Handler, 8765)
    finally:
        JOB.stop()
