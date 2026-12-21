"""Finding the books in input/ and naming their folders in output/."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Book:
    """One PDF in input/. Its file name (without .pdf) is its id and its title."""

    pdf: Path
    output_root: Path

    @property
    def id(self) -> str:
        return self.pdf.stem

    @property
    def title(self) -> str:
        return self.pdf.stem

    @property
    def folder(self) -> Path:
        return self.output_root / self.id

    @property
    def pages_dir(self) -> Path:
        return self.folder / "pages"

    @property
    def manifest_path(self) -> Path:
        return self.folder / "book.json"

    @property
    def markdown_path(self) -> Path:
        return self.folder / "book.md"


def find_books(input_dir: Path, output_root: Path) -> list[Book]:
    """Every *.pdf directly inside input_dir (not subfolders), sorted by name."""
    pdfs = sorted(
        (p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"),
        key=lambda p: p.name.casefold(),
    )
    return [Book(pdf, output_root) for pdf in pdfs]


def orphan_folders(books: list[Book], output_root: Path) -> list[Path]:
    """Book folders in output/ whose PDF is no longer in input/."""
    if not output_root.exists():
        return []
    known = {b.folder.name.casefold() for b in books}
    return sorted(
        p for p in output_root.iterdir()
        if p.is_dir() and (p / "book.json").exists() and p.name.casefold() not in known
    )


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
