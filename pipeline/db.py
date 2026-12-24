"""Assembling output/content.db: one database, every row tagged with its book (option B).

The database is rebuilt from the book folders on every run (cheap), written to a temporary
file and swapped in at the end, so a failed run never leaves a half-written content.db.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
PRAGMA foreign_keys = ON;

-- Build information a search checks: schema version, embedding model, vector length...
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT
) WITHOUT ROWID;

-- One row per book (a PDF or a title of pasted texts). id = its file name without extension (also its title).
CREATE TABLE documents (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    file_name    TEXT NOT NULL,
    page_count   INTEGER NOT NULL,
    sha256       TEXT NOT NULL,
    extracted_at TEXT NOT NULL
) WITHOUT ROWID;

-- Full text of every page, for showing a result's page. In a .txt book, page n is its nth text.
CREATE TABLE pages (
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page   INTEGER NOT NULL,
    text   TEXT NOT NULL,
    PRIMARY KEY (doc_id, page)
) WITHOUT ROWID;

-- The searchable pieces of each book (filled by the chunking step).
CREATE TABLE chunks (
    id         INTEGER PRIMARY KEY,
    doc_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord        INTEGER NOT NULL,            -- position within its book, from 0
    page_start INTEGER NOT NULL,
    page_end   INTEGER NOT NULL,
    heading    TEXT,
    text       TEXT NOT NULL,               -- as shown to the user
    text_norm  TEXT NOT NULL,               -- normalized Arabic without diacritics: the keyword index
    UNIQUE (doc_id, ord)
);

-- One vector per chunk (filled by the embedding step): little-endian float32 BLOB.
CREATE TABLE chunk_vecs (
    chunk_id  INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL
);

-- Keyword search over chunks.text_norm (offline fallback and hybrid search).
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text_norm,
    content = 'chunks',
    content_rowid = 'id',
    tokenize = 'unicode61'
);
"""


@dataclass
class BookRows:
    manifest: dict                       # book.json
    pages: list[tuple[int, str]]         # (page, text)
    chunks: list[dict]                   # chunks.jsonl rows
    vectors: dict[str, bytes] | None     # text_sha -> float32 blob, None when not embedded


def build_database(db_path: Path, books: list[BookRows], meta: dict[str, str | None]) -> dict[str, int]:
    """Write content.db from every book's rows. Returns row counts."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_name(db_path.name + ".tmp")
    tmp_path.unlink(missing_ok=True)

    con = sqlite3.connect(tmp_path)
    try:
        con.executescript(SCHEMA)
        with con:
            all_meta = {
                "schema_version": str(SCHEMA_VERSION),
                "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **meta,
            }
            con.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", all_meta.items())
            for book in books:
                m = book.manifest
                con.execute(
                    "INSERT INTO documents (id, title, file_name, page_count, sha256, extracted_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (m["id"], m["title"], m["file_name"], m["page_count"], m["sha256"], m["extracted_at"]),
                )
                con.executemany(
                    "INSERT INTO pages (doc_id, page, text) VALUES (?, ?, ?)",
                    [(m["id"], number, text) for number, text in book.pages],
                )
                for c in book.chunks:
                    cur = con.execute(
                        "INSERT INTO chunks (doc_id, ord, page_start, page_end, heading, text, text_norm)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (m["id"], c["ord"], c["page_start"], c["page_end"], c["heading"], c["text"], c["text_norm"]),
                    )
                    blob = book.vectors.get(c["text_sha"]) if book.vectors else None
                    if blob is not None:
                        con.execute("INSERT INTO chunk_vecs (chunk_id, embedding) VALUES (?, ?)",
                                    (cur.lastrowid, blob))
            con.execute("INSERT INTO chunks_fts (chunks_fts) VALUES ('rebuild')")
        counts = {
            table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("documents", "pages", "chunks", "chunk_vecs")
        }
        con.execute("VACUUM")
    finally:
        con.close()

    try:
        os.replace(tmp_path, db_path)
    except PermissionError as e:
        raise SystemExit(f"Cannot replace {db_path}: is it open in another program? ({e})")
    return counts


def summarize(db_path: Path) -> dict | None:
    """What an existing content.db holds (for the web apps)."""
    if not db_path.exists():
        return None
    con = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))
        counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("documents", "pages", "chunks", "chunk_vecs")}
        docs = [r[0] for r in con.execute("SELECT id FROM documents")]
        return {"meta": meta, "counts": counts, "documents": docs,
                "size_bytes": db_path.stat().st_size}
    except sqlite3.Error as e:
        return {"error": str(e)}
    finally:
        con.close()
