"""Finding the books in input/, adding pasted texts to them, and naming their folders in output/.

A book is a PDF, or a title holding pasted texts: input/<title>.txt, with a form feed between texts.
"""

from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)  # Windows device names
MAX_TITLE = 120
MAX_NAME_BYTES = 244  # file systems allow 255, and a text is first written with ".part" at the end
TEXT_SEPARATOR = "\f"

_add_lock = threading.Lock()


@dataclass(frozen=True)
class Book:
    """One file in input/ (.pdf, or .txt for pasted texts). Its name without extension is its id and title."""

    source: Path
    output_root: Path

    @property
    def is_text(self) -> bool:
        return self.source.suffix.lower() == ".txt"

    @property
    def id(self) -> str:
        return self.source.stem

    @property
    def title(self) -> str:
        return self.source.stem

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
    """Every *.pdf and *.txt directly inside input_dir (not subfolders), sorted by name.

    Two files with the same title would share an output folder: the PDF wins.
    """
    files = [p for p in input_dir.iterdir() if p.is_file()]
    pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
    taken = {p.stem.casefold() for p in pdfs}
    texts = [p for p in files if p.suffix.lower() == ".txt" and p.stem.casefold() not in taken]
    return [Book(p, output_root) for p in sorted(pdfs + texts, key=lambda p: p.name.casefold())]


def split_texts(raw: str) -> list[str]:
    """The texts of a .txt book, in the order they were added."""
    return [t.strip() for t in raw.split(TEXT_SEPARATOR) if t.strip()]


def clean_title(title: str) -> str:
    """A title usable as a file name, or ValueError saying what is wrong with it."""
    title = " ".join(unicodedata.normalize("NFC", title).split())
    if not title:
        raise ValueError("Enter a title.")
    if len(title) > MAX_TITLE:
        raise ValueError(f"The title is too long ({MAX_TITLE} characters at most).")
    if len(title.encode("utf-8")) > MAX_NAME_BYTES - len(".txt"):
        raise ValueError("The title is too long. Use a shorter one.")
    if INVALID_NAME.search(title):
        raise ValueError('The title can\'t contain any of these characters: < > : " / \\ | ? *')
    # No leading "-": build_db.py would read the title as an option. Windows drops a trailing dot in folder names.
    if title.startswith((".", "-")) or title.endswith(".") or _RESERVED.fullmatch(title):
        raise ValueError("The title can't start with a dot or a dash, end with a dot, or be a reserved Windows name.")
    return title


def add_text(input_dir: Path, title: str, text: str) -> tuple[str, int, bool]:
    """Add a text under a title, creating the title if it is new (case is ignored when matching).

    Returns (the title's id, the text's number in it, False if that exact text was already there).
    """
    title = clean_title(title)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(TEXT_SEPARATOR, "\n").replace("\x00", "").strip()
    if not text:
        raise ValueError("Enter some text.")
    with _add_lock:
        input_dir.mkdir(parents=True, exist_ok=True)
        same = [b for b in find_books(input_dir, input_dir)
                if unicodedata.normalize("NFC", b.id).casefold() == title.casefold()]
        if same and not same[0].is_text:
            raise ValueError(f'"{same[0].id}" is already the title of a PDF. Choose another title.')
        path = same[0].source if same else input_dir / f"{title}.txt"
        texts = split_texts(path.read_text(encoding="utf-8-sig")) if same else []
        if text in texts:
            return path.stem, texts.index(text) + 1, False
        texts.append(text)
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(f"\n{TEXT_SEPARATOR}\n".join(texts) + "\n", encoding="utf-8", newline="\n")
        tmp.replace(path)
        return path.stem, len(texts), True


def orphan_folders(books: list[Book], output_root: Path) -> list[Path]:
    """Book folders in output/ whose source file is no longer in input/."""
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
