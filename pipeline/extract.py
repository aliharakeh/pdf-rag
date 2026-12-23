"""Step 1: extract each book's text, one file per page: with Dark Line for a PDF.
A .txt book (pasted texts) needs no extraction: each of its texts becomes one "page".

output/<book>/
    book.json        what was extracted, from which file (sha256) and with which settings
    book.md          Dark Line's full Markdown export, kept for inspection (PDFs only)
    pages/0001.md    the text of each page (empty file for a page with no text)
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .apikey import env_without_key
from .books import Book, sha256_of, split_texts

# Dark Line writes "<!-- page 3 -->", or "<!-- page 3: no text (...) -->" for a page without text.
PAGE_MARKER = re.compile(r"^<!-- page (\d+)(?::[^\n]*?)? -->[ \t]*$", re.MULTILINE)

MANIFEST_VERSION = 1


@dataclass(frozen=True)
class ExtractSettings:
    ocr: str = "auto"        # off | auto | force
    lang: str | None = None  # OCR language hint, e.g. "ar"; None lets Dark Line detect

    def as_dict(self) -> dict:
        return {"ocr": self.ocr, "lang": self.lang}


def darkline_path() -> str:
    path = shutil.which("darkline")
    if not path:
        raise SystemExit("Dark Line CLI (darkline) not found on PATH: install Darkline first.")
    return path


def darkline_version(darkline: str) -> str:
    out = subprocess.run([darkline, "--version"], capture_output=True, text=True, encoding="utf-8",
                         env=env_without_key())
    return out.stdout.strip()


def is_up_to_date(book: Book, sha256: str, settings: dict | None, version: str | None) -> bool:
    """True when book.json says this exact file was already extracted with the same settings."""
    try:
        manifest = json.loads(book.manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        manifest.get("manifest_version") == MANIFEST_VERSION
        and manifest.get("sha256") == sha256
        and manifest.get("extract_settings") == settings
        and manifest.get("darkline_version") == version
        and book.pages_dir.is_dir()
    )


def split_pages(markdown: str) -> dict[int, str]:
    """Page number -> that page's Markdown, from Dark Line's page markers."""
    markers = list(PAGE_MARKER.finditer(markdown))
    pages: dict[int, str] = {}
    for i, marker in enumerate(markers):
        end = markers[i + 1].start() if i + 1 < len(markers) else len(markdown)
        pages[int(marker.group(1))] = markdown[marker.end():end].strip()
    return pages


def _unchanged_manifest(book: Book) -> dict:
    return json.loads(book.manifest_path.read_text(encoding="utf-8")) | {"_skipped": True}


def extract_book(book: Book, settings: ExtractSettings, darkline: str | None, version: str | None,
                 force: bool = False) -> dict:
    """Extract one book into its folder. Returns its manifest (book.json contents)."""
    if book.is_text:
        raw = book.source.read_bytes()  # read once: a text may be added while this runs
        sha256 = hashlib.sha256(raw).hexdigest()
        if not force and is_up_to_date(book, sha256, None, None):
            return _unchanged_manifest(book)
        pages = dict(enumerate(split_texts(raw.decode("utf-8-sig")), start=1))
        if not pages:
            raise RuntimeError("the file has no text")
        return _write_book(book, pages, sha256, len(raw), None, None)

    assert darkline
    sha256 = sha256_of(book.source)
    if not force and is_up_to_date(book, sha256, settings.as_dict(), version):
        return _unchanged_manifest(book)

    book.folder.mkdir(parents=True, exist_ok=True)
    cmd = [darkline, "export", "--to", "md", "--page-markers", "--images", "none",
           "--ocr", settings.ocr, "-q", "-o", str(book.markdown_path)]
    if settings.lang:
        cmd += ["--lang", settings.lang]
    cmd.append(str(book.source))

    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                         env=env_without_key())
    if result.returncode != 0:
        raise RuntimeError(f"darkline export failed ({result.returncode}): {result.stderr.strip()}")

    pages = split_pages(book.markdown_path.read_text(encoding="utf-8"))
    if not pages:
        raise RuntimeError("Dark Line returned no page markers; nothing to split.")
    return _write_book(book, pages, sha256, book.source.stat().st_size, settings.as_dict(), version)


def _write_book(book: Book, pages: dict[int, str], sha256: str, size_bytes: int,
                settings: dict | None, version: str | None) -> dict:
    """Write pages/ and book.json."""
    book.folder.mkdir(parents=True, exist_ok=True)
    # Rewrite pages/ from scratch so a shorter new version leaves no stale pages behind.
    if book.pages_dir.exists():
        shutil.rmtree(book.pages_dir)
    book.pages_dir.mkdir()
    width = max(4, len(str(max(pages))))
    for number, text in pages.items():
        (book.pages_dir / f"{number:0{width}d}.md").write_text(text + "\n" if text else "", encoding="utf-8")

    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "id": book.id,
        "title": book.title,
        "file_name": book.source.name,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "page_count": len(pages),
        "pages_without_text": [n for n, t in pages.items() if not t],
        "extract_settings": settings,
        "darkline_version": version,
        "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    book.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def read_pages(book: Book) -> list[tuple[int, str]]:
    """The extracted pages of a book, in order: [(page_number, text), ...]."""
    pages = []
    for path in sorted(book.pages_dir.glob("*.md")):
        pages.append((int(path.stem), path.read_text(encoding="utf-8").strip()))
    return pages
