"""The admin part of the app: add/remove books (PDFs, pasted texts), run the embedding pipeline, edit its settings.

Every route is below /api/admin/ and only for admins: see AdminRoutes and BaseHandler._is_admin.
Models come from config.json and the API key from OPENROUTER_API_KEY.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from http import HTTPStatus
from pathlib import Path

from common import ROOT_DIR, BaseHandler, Dirs  # first: makes `pipeline` importable

from pipeline import apikey, models
from pipeline.books import INVALID_NAME, MAX_NAME_BYTES, Book, add_text, find_books, orphan_folders, sha256_of
from pipeline.chunk import read_chunks
from pipeline.config import UI_SECTIONS, load_config, save_ui_config
from pipeline.db import summarize
from pipeline.embed import EmbedSettings, cached_shas
from pipeline.extract import read_pages

CHARS_PER_TOKEN = 3.0  # rough, for Arabic-heavy text: used only for cost estimates
BUILD_SCRIPT = ROOT_DIR / "build_db.py"
MAX_UPLOAD = 2 * 1024 ** 3  # 2 GB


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
                [sys.executable, "-u", str(BUILD_SCRIPT), "--input", str(Dirs.input), "--output", str(Dirs.output), *args],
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
        "has_pdf": not book.is_text,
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
    db = summarize(Dirs.db())
    in_db = set(db.get("documents", [])) if db and "documents" in db else set()
    books = find_books(Dirs.input, Dirs.output)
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
        "orphans": [p.name for p in orphan_folders(books, Dirs.output)],
        "db": db,
        "config": {name: cfg[name] for name in UI_SECTIONS},
        "answer": {k: cfg["answer"][k] for k in ("model", "mode", "k", "reasoning")},
        "has_api_key": apikey.has_api_key(),
        "job": JOB.snapshot(len(JOB.lines)) | {"lines": []},
    }


def get_book(book_id: str) -> Book:
    for book in find_books(Dirs.input, Dirs.output):
        if book.id == book_id:
            return book
    raise LookupError(f"no book named {book_id!r}")


# ---------------------------------------------------------------- HTTP

class AdminRoutes(BaseHandler):
    """Every method checks for an admin first, then takes the path after /api/admin/."""

    @property
    def max_json(self) -> int:  # the largest is a pasted text; questions and searches keep the small limit
        return 5_000_000 if self.path.startswith("/api/admin/") else BaseHandler.max_json

    def admin_get(self, parts: list[str], query: dict) -> bool:
        self._require_admin()
        if parts == ["state"]:
            return self._json(full_state())
        if parts == ["job"]:
            return self._json(JOB.snapshot(int(query.get("since", 0))))
        if len(parts) == 3 and parts[0] == "books":
            book = get_book(parts[1])
            if parts[2] == "pdf" and not book.is_text:
                return self._file(book.source, "application/pdf")
            if parts[2] == "pages":
                return self._json([{"page": n, "text": t} for n, t in read_pages(book)] if book.pages_dir.is_dir() else [])
            if parts[2] == "chunks":
                return self._json([{k: c[k] for k in ("ord", "page_start", "page_end", "heading", "text")}
                                   for c in read_chunks(book)])
        return False

    def admin_post(self, parts: list[str], body: dict) -> bool:
        self._require_admin()
        if parts == ["run"]:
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
        if parts == ["texts"]:  # {title, text}: saved in input/; a run then embeds it
            book_id, number, added = add_text(Dirs.input, str(body.get("title") or ""), str(body.get("text") or ""))
            return self._json({"id": book_id, "number": number, "added": added})
        if parts == ["stop"]:
            return self._json({"stopped": JOB.stop()})
        if parts == ["config"]:
            save_ui_config(body)
            return self._json({"ok": True})
        return False

    def _refuse_upload(self, status: int, message: str) -> bool:
        """Read the file before answering: NGINX turns an answer that comes earlier into a 502."""
        remaining = min(int(self.headers.get("Content-Length") or 0), MAX_UPLOAD)
        while remaining > 0 and (block := self.rfile.read(min(1 << 20, remaining))):
            remaining -= len(block)
        return self._error(status, message)

    # -- PUT /api/admin/upload?name=X.pdf&overwrite=1   (raw PDF bytes as the body)
    def do_PUT(self) -> None:
        self._guard(self._put)

    def _put(self) -> None:
        if not self._allowed(True):
            return
        parts, query = self._route()
        if parts != ["api", "admin", "upload"]:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        try:
            self._require_admin()
        except PermissionError as e:
            return self._refuse_upload(HTTPStatus.FORBIDDEN, str(e))
        name = query.get("name", "").strip()
        # No leading "-": build_db.py would read the book name as an option.
        if (not name.lower().endswith(".pdf") or INVALID_NAME.search(name) or name.startswith((".", "-"))
                or len(name) > 200 or len(name.encode("utf-8")) > MAX_NAME_BYTES):
            return self._refuse_upload(HTTPStatus.BAD_REQUEST, f"not an acceptable PDF file name: {name!r}")
        length = int(self.headers.get("Content-Length") or 0)
        if not 5 <= length <= MAX_UPLOAD:
            return self._refuse_upload(HTTPStatus.BAD_REQUEST, "empty or too large")
        Dirs.input.mkdir(parents=True, exist_ok=True)
        target = Dirs.input / name
        existing = [p for p in Dirs.input.iterdir() if p.name.casefold() == name.casefold()]
        if existing and query.get("overwrite") != "1":
            return self._refuse_upload(HTTPStatus.CONFLICT, f"{existing[0].name} already exists")
        if any(p.name.casefold() == f"{target.stem}.txt".casefold() for p in Dirs.input.iterdir()):
            return self._refuse_upload(HTTPStatus.BAD_REQUEST, f'"{target.stem}" is already a title of added texts: rename the PDF')
        tmp = Dirs.input / f".{uuid.uuid4().hex}.part"  # its own, so that two uploads of one name never mix
        remaining, first = length, b""
        try:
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
                return self._error(HTTPStatus.BAD_REQUEST, "upload incomplete or not a PDF file")
            for p in existing:
                p.unlink(missing_ok=True)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
        return self._json({"ok": True, "id": target.stem})

    # -- DELETE /api/admin/books/<id>   (its file in input/ and its output folder)
    def do_DELETE(self) -> None:
        self._guard(self._delete)

    def _delete(self) -> None:
        if not self._allowed(True):
            return
        parts, _ = self._route()
        if len(parts) != 4 or parts[:3] != ["api", "admin", "books"]:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        try:
            self._require_admin()
        except PermissionError as e:
            return self._error(HTTPStatus.FORBIDDEN, str(e))
        if JOB.running:
            return self._error(HTTPStatus.CONFLICT, "wait for the current run to finish")
        try:
            book = get_book(parts[3])
        except LookupError as e:
            return self._error(HTTPStatus.NOT_FOUND, str(e))
        book.source.unlink()
        if book.folder.is_dir() and book.folder.resolve().parent == Dirs.output.resolve():
            shutil.rmtree(book.folder)
        return self._json({"ok": True})
