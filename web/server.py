"""Local web UI for the embedding pipeline: add/remove books (PDFs, pasted texts), run the pipeline, inspect results.

    python web/server.py [--port 8765] [--no-browser]

Standard library only. Listens on 127.0.0.1 only. Requests that change anything must carry the
X-PDF-RAG header, which a page from another site cannot send to this server without CORS.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from pipeline import answer, apikey, models, search  # noqa: E402
from pipeline.books import INVALID_NAME, Book, add_text, find_books, orphan_folders, sha256_of  # noqa: E402
from pipeline.chunk import read_chunks  # noqa: E402
from pipeline.config import UI_SECTIONS, load_config, save_ui_config  # noqa: E402
from pipeline.db import summarize  # noqa: E402
from pipeline.embed import EmbedSettings, cached_shas  # noqa: E402

CHARS_PER_TOKEN = 3.0  # rough, for Arabic-heavy text: used only for cost estimates
from pipeline.extract import read_pages  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
INPUT_DIR = ROOT_DIR / "input"
OUTPUT_DIR = ROOT_DIR / "output"
BUILD_SCRIPT = ROOT_DIR / "build_db.py"
MAX_UPLOAD = 2 * 1024 ** 3  # 2 GB
MAX_JSON = 5_000_000  # bytes; the largest is a pasted text


# ---------------------------------------------------------------- pipeline job (one at a time)

class Job:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.lines: list[str] = []
        self.args: list[str] = []
        self.exit_code: int | None = None
        self.run_id = 0

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, args: list[str]) -> int:
        with self.lock:
            if self.running:
                raise RuntimeError("a run is already in progress")
            self.run_id += 1
            self.lines, self.args, self.exit_code = [], args, None
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            self.proc = subprocess.Popen(
                [sys.executable, "-u", str(BUILD_SCRIPT), "--input", str(INPUT_DIR), "--output", str(OUTPUT_DIR), *args],
                cwd=ROOT_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
            self.lines.append("$ build_db.py " + " ".join(args))
            return self.run_id

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout
        for line in proc.stdout:
            self.lines.append(line.rstrip("\n"))
        proc.wait()
        self.exit_code = proc.returncode
        self.lines.append(f"[finished with exit code {proc.returncode}]")

    def stop(self) -> bool:
        with self.lock:
            if self.running and self.proc:
                self.proc.terminate()
                return True
            return False

    def snapshot(self, since: int) -> dict:
        lines = self.lines
        return {"run_id": self.run_id, "running": self.running, "exit_code": self.exit_code,
                "args": self.args, "lines": lines[since:], "next": len(lines)}


JOB = Job()


# ---------------------------------------------------------------- state

_sha_cache: dict[str, tuple[float, int, str]] = {}


def _source_sha(source: Path) -> str:
    st = source.stat()
    key = str(source)
    cached = _sha_cache.get(key)
    if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
        return cached[2]
    digest = sha256_of(source)
    _sha_cache[key] = (st.st_mtime, st.st_size, digest)
    return digest


def book_state(book: Book, settings: EmbedSettings, in_db: set[str]) -> dict:
    manifest = None
    if book.manifest_path.exists():
        try:
            manifest = json.loads(book.manifest_path.read_text(encoding="utf-8"))
        except ValueError:
            manifest = None
    chunks = read_chunks(book) if manifest else []
    text_of = {c["text_sha"]: c["text_embed"] for c in chunks}
    shas = list(text_of)
    done = cached_shas(book, settings, shas)
    missing_chars = sum(len(settings.document_format.replace("{text}", text_of[s])) for s in shas if s not in done)
    return {
        "id": book.id,
        "kind": "text" if book.is_text else "pdf",
        "file_name": book.source.name,
        "size_bytes": book.source.stat().st_size,
        "extracted": manifest is not None,
        "changed": manifest is not None and manifest.get("sha256") != _source_sha(book.source),
        "page_count": manifest["page_count"] if manifest else None,
        "pages_without_text": manifest["pages_without_text"] if manifest else [],
        "extracted_at": manifest["extracted_at"] if manifest else None,
        "chunks": len(chunks),
        "embedded": len(done),
        "unique_chunks": len(shas),
        "missing_chars": missing_chars,
        "in_db": book.id in in_db,
    }


def full_state() -> dict:
    cfg = load_config()
    em = cfg["embed"]
    settings = EmbedSettings.for_model(em["model"], em["dimensions"], em["base_url"])
    db = summarize(OUTPUT_DIR / "content.db")
    in_db = set(db.get("documents", [])) if db and "documents" in db else set()
    books = find_books(INPUT_DIR, OUTPUT_DIR)
    book_rows = [book_state(b, settings, in_db) for b in books]
    info = models.get(em["model"])
    price = models.price_per_m(em["model"])
    live, _ = models.live_catalog()
    missing_tokens = sum(b["missing_chars"] for b in book_rows) / CHARS_PER_TOKEN
    return {
        "books": book_rows,
        "model": {
            "id": em["model"], "label": info.label if info else em["model"], "dims": em["dimensions"],
            "price_usd_per_m": price,
            "price_source": "live" if em["model"] in live else f"as of {models.PRICES_CHECKED}",
        },
        "estimate": {
            "chunks": sum(b["unique_chunks"] - b["embedded"] for b in book_rows if b["extracted"]),
            "tokens": round(missing_tokens),
            "cost_usd": round(missing_tokens * price / 1_000_000, 6) if price is not None else None,
        },
        "orphans": [p.name for p in orphan_folders(books, OUTPUT_DIR)],
        "db": db,
        "config": {name: cfg[name] for name in UI_SECTIONS},
        "answer": {k: cfg["answer"][k] for k in ("model", "mode", "k", "reasoning")},
        "has_api_key": apikey.has_api_key(),
        "job": JOB.snapshot(len(JOB.lines)) | {"lines": []},
    }


def get_book(book_id: str) -> Book:
    for book in find_books(INPUT_DIR, OUTPUT_DIR):
        if book.id == book_id:
            return book
    raise LookupError(f"no book named {book_id!r}")


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "pdf-rag-ui"

    # -- helpers
    def _json(self, data, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    def _file(self, path: Path, content_type: str | None = None) -> None:
        ctype = content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with path.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_JSON:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def _allowed(self, mutating: bool) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self._error(HTTPStatus.FORBIDDEN, "bad host")
            return False
        if mutating and self.headers.get("X-PDF-RAG") != "1":
            self._error(HTTPStatus.FORBIDDEN, "missing X-PDF-RAG header")
            return False
        return True

    def log_message(self, fmt, *args) -> None:  # quiet console
        pass

    @staticmethod
    def _query_format(meta: dict) -> str | None:
        """The query wrapper content.db was built for (older databases: derived from the registry)."""
        if meta.get("query_format"):
            return meta["query_format"]
        if meta.get("embedding_model"):
            fmt = models.query_format(meta["embedding_model"], load_config()["embed"]["query_instruction"])
            return None if fmt == "{text}" else fmt
        return None

    def _route(self) -> tuple[list[str], dict]:
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.split("/") if p]
        return parts, {k: v[-1] for k, v in parse_qs(url.query).items()}

    # -- GET
    def do_GET(self) -> None:
        if not self._allowed(False):
            return
        parts, query = self._route()
        try:
            if not parts or parts == ["index.html"]:
                return self._file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            if parts[0] == "static" and len(parts) == 2:
                # Match real file names: a decoded "../" or drive path must never reach the file system.
                for path in STATIC_DIR.iterdir():
                    if path.name == parts[1] and path.is_file():
                        return self._file(path)
            if parts == ["api", "state"]:
                return self._json(full_state())
            if parts == ["api", "job"]:
                return self._json(JOB.snapshot(int(query.get("since", 0))))
            if parts == ["api", "search", "books"]:
                db_path = OUTPUT_DIR / "content.db"
                if not db_path.exists():
                    return self._json({"books": [], "meta": None})
                meta = (summarize(db_path) or {}).get("meta") or {}
                return self._json({"books": search.books(db_path), "meta": meta or None,
                                   "query_format": self._query_format(meta)})
            if len(parts) == 4 and parts[:2] == ["api", "books"]:
                book = get_book(parts[2])
                if parts[3] == "pdf" and not book.is_text:
                    return self._file(book.source, "application/pdf")
                if parts[3] == "pages":
                    return self._json([{"page": n, "text": t} for n, t in read_pages(book)] if book.pages_dir.is_dir() else [])
                if parts[3] == "chunks":
                    return self._json([{k: c[k] for k in ("ord", "page_start", "page_end", "heading", "text")}
                                       for c in read_chunks(book)])
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        except LookupError as e:
            return self._error(HTTPStatus.NOT_FOUND, str(e))

    # -- PUT /api/upload?name=X.pdf&overwrite=1   (raw PDF bytes as the body)
    def do_PUT(self) -> None:
        if not self._allowed(True):
            return
        parts, query = self._route()
        if parts != ["api", "upload"]:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        name = query.get("name", "").strip()
        # No leading "-": build_db.py would read the book name as an option.
        if (not name.lower().endswith(".pdf") or INVALID_NAME.search(name) or name.startswith((".", "-"))
                or name in (".pdf",) or len(name) > 200):
            return self._error(HTTPStatus.BAD_REQUEST, f"not an acceptable PDF file name: {name!r}")
        length = int(self.headers.get("Content-Length") or 0)
        if not 5 <= length <= MAX_UPLOAD:
            return self._error(HTTPStatus.BAD_REQUEST, "empty or too large")
        INPUT_DIR.mkdir(parents=True, exist_ok=True)
        target = INPUT_DIR / name
        existing = [p for p in INPUT_DIR.iterdir() if p.name.casefold() == name.casefold()]
        if existing and query.get("overwrite") != "1":
            return self._error(HTTPStatus.CONFLICT, f"{existing[0].name} already exists")
        if any(p.name.casefold() == f"{target.stem}.txt".casefold() for p in INPUT_DIR.iterdir()):
            return self._error(HTTPStatus.BAD_REQUEST, f'"{target.stem}" is already a title of added texts: rename the PDF')
        tmp = INPUT_DIR / (name + ".part")
        remaining, first = length, b""
        with tmp.open("wb") as f:
            while remaining:
                block = self.rfile.read(min(1 << 20, remaining))
                if not block:
                    break
                if not first:
                    first = block[:5]
                f.write(block)
                remaining -= len(block)
        if remaining or first != b"%PDF-":
            tmp.unlink(missing_ok=True)
            return self._error(HTTPStatus.BAD_REQUEST, "upload incomplete or not a PDF file")
        for p in existing:
            p.unlink()
        tmp.replace(target)
        return self._json({"ok": True, "id": target.stem})

    # -- POST
    def do_POST(self) -> None:
        if not self._allowed(True):
            return
        parts, _ = self._route()
        try:
            body = self._body_json()
            if parts == ["api", "run"]:
                args: list[str] = []
                books = body.get("books") or []
                if books:
                    args += ["--only", *[get_book(b).id for b in books]]
                if body.get("force"):
                    args.append("--force")
                if body.get("no_embed"):
                    args.append("--no-embed")
                if body.get("prune"):
                    args.append("--prune")
                return self._json({"run_id": JOB.start(args)})
            if parts == ["api", "texts"]:  # {title, text}: saved in input/; a run then embeds it
                book_id, number, added = add_text(INPUT_DIR, str(body.get("title") or ""), str(body.get("text") or ""))
                return self._json({"id": book_id, "number": number, "added": added})
            if parts == ["api", "stop"]:
                return self._json({"stopped": JOB.stop()})
            if parts == ["api", "search"]:
                db_path = OUTPUT_DIR / "content.db"
                if not db_path.exists():
                    raise ValueError("content.db is not built yet: run Process all")
                cfg = load_config()
                meta = (summarize(db_path) or {}).get("meta") or {}
                query_format = self._query_format(meta) if body.get("use_query_format", True) else None
                try:
                    return self._json(search.search(
                        db_path, str(body.get("query", "")), body.get("book") or None,
                        str(body.get("mode", "hybrid")), max(1, min(50, int(body.get("k", 10)))),
                        cfg["embed"]["base_url"], apikey.get_api_key(), query_format,
                    ))
                except search.EmbedError as e:
                    return self._error(HTTPStatus.BAD_GATEWAY, str(e))
            if parts == ["api", "ask"]:
                return self._ask(body)
            if parts == ["api", "config"]:
                save_ui_config(body)
                return self._json({"ok": True})
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        except LookupError as e:
            return self._error(HTTPStatus.NOT_FOUND, str(e))
        except RuntimeError as e:
            return self._error(HTTPStatus.CONFLICT, str(e))
        except (ValueError, KeyError, TypeError) as e:
            return self._error(HTTPStatus.BAD_REQUEST, str(e))

    # -- POST /api/ask {question, book}: retrieve → augment → generate, streamed as NDJSON events
    def _ask(self, body: dict) -> None:
        db_path = OUTPUT_DIR / "content.db"
        if not db_path.exists():
            raise ValueError("content.db is not built yet: run Process all")
        question = str(body.get("question", "")).strip()
        if not question:
            raise ValueError("empty question")
        if len(question) > 4000:
            raise ValueError("question too long (4000 characters at most)")
        cfg = load_config()
        settings = answer.AnswerSettings.from_config(cfg)
        meta = (summarize(db_path) or {}).get("meta") or {}
        events = answer.ask(db_path, question, body.get("book") or None, settings,
                            apikey.get_api_key(), self._query_format(meta))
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

    # -- DELETE /api/books/<id>   (its file in input/ and its output folder)
    def do_DELETE(self) -> None:
        if not self._allowed(True):
            return
        parts, _ = self._route()
        if len(parts) != 3 or parts[:2] != ["api", "books"]:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        if JOB.running:
            return self._error(HTTPStatus.CONFLICT, "wait for the current run to finish")
        try:
            book = get_book(parts[2])
        except LookupError as e:
            return self._error(HTTPStatus.NOT_FOUND, str(e))
        book.source.unlink()
        if book.folder.is_dir() and book.folder.resolve().parent == OUTPUT_DIR.resolve():
            shutil.rmtree(book.folder)
        return self._json({"ok": True})


def main() -> None:
    global INPUT_DIR, OUTPUT_DIR
    parser = argparse.ArgumentParser(description="Web UI for the pdf-rag embedding pipeline")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--input", type=Path, default=INPUT_DIR, help="folder of books, .pdf or .txt (default: input/)")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="output folder (default: output/)")
    args = parser.parse_args()
    INPUT_DIR, OUTPUT_DIR = args.input.resolve(), args.output.resolve()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"pdf-rag embedding UI: {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        JOB.stop()
        server.server_close()


if __name__ == "__main__":
    main()
