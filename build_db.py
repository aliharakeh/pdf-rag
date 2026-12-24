"""Build output/content.db from the books in input/.

Each PDF, or .txt file of pasted texts, is one book: its file name (without extension) is its id
and title, and it gets its own folder in output/ that nothing else writes to.

Steps:
  1. extract   text, one file per page (Dark Line for PDFs)     -> output/<book>/pages/
  2. chunk     pages -> searchable pieces, Arabic-normalized    -> output/<book>/chunks.jsonl
  3. embed     a vector per piece (cached per book)             -> output/<book>/embeddings.sqlite
  4. assemble  documents, pages, chunks, vectors, keyword index -> output/content.db

Settings come from config.json (the admin app edits part of it); options below override them for one run.
The API key comes from OPENROUTER_API_KEY or .env.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from pipeline import models, normalize
from pipeline.apikey import get_api_key
from pipeline.books import find_books, orphan_folders
from pipeline.chunk import ChunkSettings, chunk_book, write_chunks
from pipeline.config import load_config
from pipeline.db import BookRows, build_database
from pipeline.embed import EmbedError, EmbedSettings, cached_vectors, embed_chunks
from pipeline.extract import ExtractSettings, darkline_path, darkline_version, extract_book, read_pages

HERE = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build output/content.db from the books in input/.")
    parser.add_argument("--input", type=Path, default=HERE / "input", help="folder of books, .pdf or .txt (default: input/)")
    parser.add_argument("--output", type=Path, default=HERE / "output", help="output folder (default: output/)")
    parser.add_argument("--only", nargs="+", metavar="BOOK", help="process only these books (file names, extension optional)")
    parser.add_argument("--force", action="store_true", help="extract again even if a book has not changed")
    parser.add_argument("--no-embed", action="store_true", help="skip the embedding step (no API calls)")
    parser.add_argument("--prune", action="store_true", help="delete output folders whose source file is gone from input/")
    parser.add_argument("--ocr", choices=["off", "auto", "force"], help="OCR for scanned pages (config: extract.ocr)")
    parser.add_argument("--lang", help="OCR language hint, e.g. ar (config: extract.lang)")
    parser.add_argument("--model", help="embedding model (config: embed.model)")
    parser.add_argument("--dims", type=int, help="vector length (config: embed.dimensions)")
    parser.add_argument("--base-url", help="OpenAI-compatible API base URL (config: embed.base_url)")
    parser.add_argument("--strip-diacritics", action=argparse.BooleanOptionalAction, default=None,
                        help="remove Arabic diacritics from the text sent to the embeddings API (config: embed.strip_diacritics)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)  # Arabic names; live log in the admin app

    cfg = load_config()
    extract_settings = ExtractSettings(ocr=args.ocr or cfg["extract"]["ocr"],
                                       lang=args.lang if args.lang is not None else cfg["extract"]["lang"])
    chunk_settings = ChunkSettings(**cfg["chunk"])
    model = args.model or cfg["embed"]["model"]
    dims = args.dims or cfg["embed"]["dimensions"]
    try:
        models.check_dims(model, dims)
    except ValueError as e:
        print(f"Settings error: {e}", file=sys.stderr)
        return 2
    embed_settings = EmbedSettings.for_model(
        model, dims,
        base_url=(args.base_url or cfg["embed"]["base_url"]).rstrip("/"),
        batch_size=cfg["embed"]["batch_size"],
        provider=cfg["embed"]["provider"],
    )
    query_fmt = models.query_format(model, cfg["embed"]["query_instruction"])
    strip_diacritics = cfg["embed"]["strip_diacritics"] if args.strip_diacritics is None else args.strip_diacritics
    price = models.price_per_m(model)

    input_dir: Path = args.input.resolve()
    output_dir: Path = args.output.resolve()
    if not input_dir.is_dir():
        print(f"Input folder not found: {input_dir}", file=sys.stderr)
        return 1

    books = find_books(input_dir, output_dir)
    if args.only:
        wanted = {name.casefold() for name in args.only}
        books = [b for b in books if wanted & {b.id.casefold(), b.source.name.casefold()}]

    darkline = version = None
    if any(not b.is_text for b in books):  # pasted texts need no Dark Line
        darkline = darkline_path()
        version = darkline_version(darkline)

    print(f"{version or 'texts only'}  |  input: {input_dir}  |  {len(books)} book(s)")
    if not books:
        print("Put PDF or .txt files in the input folder and run again.")
        return 0

    failed: list[str] = []

    # 1. extract
    print("\n[1/4] Extract")
    extracted = []
    for book in books:
        try:
            manifest = extract_book(book, extract_settings, darkline, version, force=args.force)
        except Exception as e:  # keep going with the other books
            failed.append(book.id)
            print(f"  FAILED  {book.id}: {e}")
            continue
        state = "unchanged, skipped" if manifest.pop("_skipped", False) else "extracted"
        empty = manifest["pages_without_text"]
        note = f", {len(empty)} page(s) without text" if empty else ""
        print(f"  {book.id}: {manifest['page_count']} {'text(s)' if book.is_text else 'pages'}{note} ({state})")
        extracted.append((book, manifest))

    # 2. chunk (cheap and deterministic: always redone, so setting changes apply)
    print(f"\n[2/4] Chunk  (target {chunk_settings.target_chars}, max {chunk_settings.max_chars},"
          f" overlap {chunk_settings.overlap_chars} chars; normalization {normalize.VERSION},"
          f" diacritics {'removed' if strip_diacritics else 'kept'} in embedded text)")
    rows: list[BookRows] = []
    for book, manifest in extracted:
        pages = read_pages(book)
        chunk_list = chunk_book(book, pages, chunk_settings, strip_diacritics)
        write_chunks(book, chunk_list)
        chunks = [vars(c) for c in chunk_list]
        rows.append(BookRows(manifest, pages, chunks, None))
        print(f"  {book.id}: {len(chunks)} chunks")

    # 3. embed
    price_note = f", ${price:g} per 1M tokens" if price is not None else ""
    print(f"\n[3/4] Embed  ({embed_settings.model}, {embed_settings.dimensions} dimensions{price_note})")
    try:
        api_key = get_api_key()
    except ValueError as e:
        print(f"Settings error: {e}", file=sys.stderr)
        return 2
    if args.no_embed or not api_key:
        if args.no_embed:
            print("  no API calls (--no-embed): using cached vectors only")
        else:
            print("  no API key: using cached vectors only. Set the OPENROUTER_API_KEY"
                  " environment variable or put it in .env")
        for row, (book, _) in zip(rows, extracted):
            row.vectors = cached_vectors(book, row.chunks, embed_settings)
            print(f"  {book.id}: {len(row.vectors)}/{len(row.chunks)} chunks have cached vectors")
    else:
        total_tokens = 0
        for row, (book, _) in zip(rows, extracted):
            if not row.chunks:
                print(f"  {book.id}: nothing to embed")
                continue
            print(f"  {book.id}:")
            try:
                row.vectors, tokens = embed_chunks(book, row.chunks, embed_settings, api_key)
            except EmbedError as e:
                failed.append(book.id)
                print(f"  FAILED  {book.id}: {e}")
                continue
            total_tokens += tokens
            print(f"    {len(row.vectors)}/{len(row.chunks)} chunks have vectors")
        if total_tokens:
            usd = total_tokens * price / 1_000_000 if price is not None else None
            cost = "" if usd is None else (" (less than $0.0001)" if usd < 0.0001 else f" (about ${usd:.4f})")
            print(f"  API tokens used this run: {total_tokens:,}{cost}")

    # 4. assemble. A partial --only run must not drop the other books from content.db.
    print("\n[4/4] Assemble content.db")
    if args.only:
        print("  skipped: --only updates book folders only; run without --only to rebuild content.db")
    else:
        all_embedded = bool(rows) and all(
            r.vectors is not None and all(c["text_sha"] in r.vectors for c in r.chunks) for r in rows
        )
        counts = build_database(
            output_dir / "content.db",
            rows,
            meta={
                "embedding_model": embed_settings.model if all_embedded else None,
                "embedding_dims": str(embed_settings.dimensions) if all_embedded else None,
                "embedding_provider": embed_settings.provider if all_embedded else None,
                # How a search wraps a normalized query / how chunks were wrapped: replace {text}.
                "query_format": query_fmt if all_embedded else None,
                "document_format": embed_settings.document_format if all_embedded else None,
                "normalization": normalize.VERSION,
                # "1": diacritics were removed from the embedded chunk text; remove them from queries too.
                "strip_diacritics": ("1" if strip_diacritics else "0") if all_embedded else None,
            },
        )
        print(f"  {output_dir / 'content.db'}: " + ", ".join(f"{n} {t}" for t, n in counts.items()))
        if not all_embedded:
            print("  note: not every chunk has a vector yet; search is keyword-only until it does")

    orphans = orphan_folders(find_books(input_dir, output_dir), output_dir)
    for folder in orphans:
        if args.prune:
            shutil.rmtree(folder)
            print(f"  removed {folder.name}/ (its source file is no longer in input/)")
        else:
            print(f"  note: {folder.name}/ has no source file in input/ any more (not in content.db; --prune deletes it)")

    if failed:
        print(f"\n{len(failed)} book(s) failed: {', '.join(dict.fromkeys(failed))}", file=sys.stderr)
        return 1
    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
