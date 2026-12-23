"""Step 2: split a book's pages into chunks (searchable pieces).

Paragraphs (blank-line separated, as Dark Line writes them) are packed into chunks of about
target_chars, never more than max_chars. A chunk may span pages; it records page_start/page_end.
The last paragraphs of a chunk (up to overlap_chars) are repeated at the start of the next one,
so an answer that sits on a boundary is still found. Markdown headings become the chunk heading.

Output: output/<book>/chunks.jsonl, one chunk per line.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace

from .books import Book
from .normalize import normalize

_SENTENCE_END = re.compile(r"(?<=[.!?؟۔…])\s+|\n")


@dataclass(frozen=True)
class ChunkSettings:
    target_chars: int = 1200
    max_chars: int = 2000
    overlap_chars: int = 200


@dataclass
class Chunk:
    ord: int
    page_start: int
    page_end: int
    heading: str | None
    text: str
    text_norm: str   # fully normalized (no diacritics): the keyword index
    text_embed: str  # what is sent to the embeddings API (= text_norm unless diacritics are kept)
    text_sha: str    # sha256 of text_embed: the embedding cache key


@dataclass
class _Para:
    page: int
    text: str


def _split_long(text: str, max_chars: int) -> list[str]:
    """Break one over-long paragraph at sentence ends, then at spaces, then hard."""
    pieces, current = [], ""
    for sentence in (s for s in _SENTENCE_END.split(text) if s.strip()):
        while len(sentence) > max_chars:
            cut = sentence.rfind(" ", 0, max_chars)
            cut = cut if cut > max_chars // 2 else max_chars
            pieces.append((current + " " + sentence[:cut]).strip() if current else sentence[:cut].strip())
            current, sentence = "", sentence[cut:].strip()
        if current and len(current) + 1 + len(sentence) > max_chars:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def _paragraphs(pages: list[tuple[int, str]], max_chars: int) -> list[_Para]:
    paras = []
    for number, text in pages:
        for block in re.split(r"\n\s*\n", text):
            block = block.strip()
            if not block:
                continue
            for piece in (_split_long(block, max_chars) if len(block) > max_chars else [block]):
                paras.append(_Para(number, piece))
    return paras


def _heading_of(text: str) -> str | None:
    match = re.match(r"^#{1,6}\s+(.+)$", text)
    return match.group(1).strip() if match else None


def chunk_pages(pages: list[tuple[int, str]], settings: ChunkSettings,
                strip_diacritics: bool = True) -> list[Chunk]:
    chunks: list[Chunk] = []
    current: list[_Para] = []
    heading: str | None = None
    chunk_heading: str | None = None

    def emit() -> None:
        text = "\n\n".join(p.text for p in current)
        norm = normalize(text)
        embed = norm if strip_diacritics else normalize(text, strip_diacritics=False)
        if norm:
            chunks.append(Chunk(
                ord=len(chunks),
                page_start=current[0].page,
                page_end=current[-1].page,
                heading=chunk_heading,
                text=text,
                text_norm=norm,
                text_embed=embed,
                text_sha=hashlib.sha256(embed.encode("utf-8")).hexdigest(),
            ))

    def size(paras: list[_Para]) -> int:
        return sum(len(p.text) for p in paras) + 2 * max(0, len(paras) - 1)

    for para in _paragraphs(pages, settings.max_chars):
        new_heading = _heading_of(para.text)
        # A heading starts a new chunk (unless the current one is still small),
        # so a section's text stays with its title.
        starts_section = new_heading is not None and size(current) >= settings.target_chars // 3
        too_big = bool(current) and size(current) + 2 + len(para.text) > settings.target_chars
        if current and (starts_section or too_big):
            emit()
            # Overlap: carry the trailing paragraphs that fit in overlap_chars, never into a new section,
            # and only if the next paragraph still fits after them (else the carry alone would be a chunk).
            carry: list[_Para] = []
            if not starts_section:
                for p in reversed(current):
                    if size(carry) + len(p.text) > settings.overlap_chars:
                        break
                    carry.insert(0, p)
                if carry and size(carry) + 2 + len(para.text) > settings.target_chars:
                    carry = []
            current = carry
            chunk_heading = heading
        if new_heading is not None:
            heading = new_heading
        if not current:
            chunk_heading = heading
        current.append(para)
    if current:
        emit()
    return chunks


def chunk_book(book: Book, pages: list[tuple[int, str]], settings: ChunkSettings,
               strip_diacritics: bool = True) -> list[Chunk]:
    """A PDF is chunked as one running text. Pasted texts are chunked one by one: a chunk never mixes
    two of them, and adding a text leaves the earlier chunks (and their cached vectors) as they were."""
    if not book.is_text:
        return chunk_pages(pages, settings, strip_diacritics)
    chunks = [c for page in pages for c in chunk_pages([page], settings, strip_diacritics)]
    return [replace(c, ord=i) for i, c in enumerate(chunks)]


def write_chunks(book: Book, chunks: list[Chunk]) -> None:
    path = book.folder / "chunks.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for chunk in chunks:
            f.write(json.dumps(asdict(chunk), ensure_ascii=False) + "\n")


def read_chunks(book: Book) -> list[dict]:
    path = book.folder / "chunks.jsonl"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        chunks = [json.loads(line) for line in f if line.strip()]
    for c in chunks:
        c.setdefault("text_embed", c["text_norm"])  # written before text_embed existed
    return chunks
