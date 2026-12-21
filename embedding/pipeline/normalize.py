"""Arabic text normalization, applied the same way to book chunks (here) and search queries (search.py).

Version "ar-v2" (stored in content.db meta.normalization; queries must follow the same rules):
  1. Harakat written as presentation forms (U+FE70-FE7F, U+FC5E-FC63, common in PDFs) become plain
     combining marks, so step 2 does not turn them into spaces ("ﻣﹸﺤﹶﻤﱠﺪ" -> "محمد", not "م ح م د")
  2. Unicode NFKC: Arabic presentation forms (shaped glyphs from some PDFs) become normal letters
  3. Remove diacritics (optional, see below): harakat, tanween, shadda, sukun, maddah/hamza marks,
     superscript alef, and Quranic annotation marks (U+0610-061A, 064B-065F, 0670, 06D6-06ED, 0897-089F,
     08CA-08E1, 08E3-08FF)
  4. Remove tatweel (ـ)
  5. Unify alef forms: أ إ آ ٱ -> ا
  6. Drop Markdown emphasis/heading markers, collapse whitespace

strip_diacritics=False skips step 3 only. Keyword search (FTS5) always uses the stripped text: its
tokenizer splits words at diacritics. The option only changes what is sent to the embeddings API
(config embed.strip_diacritics, content.db meta.strip_diacritics).
"""

from __future__ import annotations

import re
import unicodedata

VERSION = "ar-v2"

_DIACRITICS = re.compile(
    "[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06DC\u06DF-\u06E8\u06EA-\u06ED"
    "\u0897-\u089F\u08CA-\u08E1\u08E3-\u08FF]"
)
# Isolated/medial presentation forms of harakat: NFKC gives " ُ" (a space + the mark); keep only the mark.
_SPACED_MARKS = {
    cp: unicodedata.normalize("NFKC", chr(cp)).lstrip(" ")
    for cp in [*range(0xFC5E, 0xFC64), *range(0xFE70, 0xFE80)]
    if unicodedata.normalize("NFKC", chr(cp)).startswith(" ")
}
_TATWEEL = "\u0640"
_ALEF = str.maketrans({"\u0623": "\u0627", "\u0625": "\u0627", "\u0622": "\u0627", "\u0671": "\u0627"})
_MD_HEADING = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_MD_EMPHASIS = re.compile(r"(\*\*|__|\*|`)")
_SPACES = re.compile(r"[ \t\u00A0]+")
_NEWLINES = re.compile(r"\s*\n\s*")


def normalize(text: str, strip_diacritics: bool = True) -> str:
    text = text.translate(_SPACED_MARKS)
    text = unicodedata.normalize("NFKC", text)
    if strip_diacritics:
        text = _DIACRITICS.sub("", text)
    text = text.replace(_TATWEEL, "")
    text = text.translate(_ALEF)
    text = _MD_HEADING.sub("", text)
    text = _MD_EMPHASIS.sub("", text)
    text = _SPACES.sub(" ", text)
    text = _NEWLINES.sub("\n", text)
    return text.strip()
