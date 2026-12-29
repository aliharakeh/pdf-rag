# pdf-rag reference

Everything in detail. For what the app is and how to start it, see the [README](../README.md).

- [Books and pasted texts](#books-and-pasted-texts)
- [Web app](#web-app): access, central-auth, other logins, pages
- [Embedding models](#embedding-models-pipelinemodelspy)
- [Command line](#command-line)
- [Settings and API key](#settings-configjson-and-api-key)
- [What each step does](#what-each-step-does), [Search](#search), [Answers](#answers-rag)
- [Output](#output), [content.db](#contentdb-schema-v1), [Code](#code)

## Books and pasted texts

Each PDF is one **book**. Its file name without `.pdf` is the book's **id and title**
(`input/كتاب الفقه.pdf` → book `كتاب الفقه`). Every book gets its own folder in `output/`,
so two books never share an output.

**Pasted texts** are grouped by title: `input/<title>.txt` holds every text added under that title
(separated by form feeds), and the title is a book like any other. Each text counts as one "page"
and is chunked on its own, so a chunk never mixes two texts. A title cannot be shared with a PDF
(if both files are put in `input/` by hand, the PDF is used).

## Web app

```
.\scripts\web.ps1                            # Windows
python web/app.py --no-browser               # Linux
```

One app at http://127.0.0.1:8765 with four pages:

| Page | Who may open it |
|---|---|
| Ask, Search | App guests and app admins |
| Embedding, Settings | Admins only |

Used directly on a PC there is no login, and you see all four. On a server, central-auth says who is an admin.

Ask and Search read `output/content.db` and show only the books in it. Anyone who can open the app can read those
books in full, PDFs included. Embedding builds that file; a rebuilt one is picked up without a restart.

### Access

The app listens on 127.0.0.1 only, and there is no option to change that: on a PC or a VPS, only that
machine can open it. It has no login of its own. To open it from elsewhere, put it behind
[central-auth](#behind-central-auth) or [another login](#behind-another-login), never behind a plain public reverse proxy. Started without
`--login`, it refuses requests made under any host name but `127.0.0.1` or `localhost`.

For yourself alone, an SSH tunnel to the machine also works, with the same address:

```
ssh -L 8765:127.0.0.1:8765 user@server
```

### Behind central-auth

[central-auth](https://github.com/aliharakeh/central-auth) and NGINX sign people in and tell the app who
they are and which roles they have. On the server, start the app with `--login`:

```
python web/app.py --login
```

Then, in the central-auth dashboard: **Apps**, **Add an app**, a name, and the local address `8765`. It works
below a path (`/pdf-rag`) and on a hostname of its own. PDFs over 100 MB need a higher "Largest upload" there.

The app uses the two roles that central-auth has in each app. Extra roles that you add to it there change nothing here:

| Who | Role the app receives | Ask, Search | Embedding, Settings |
|---|---|---|---|
| Super admins of central-auth | `app-admin` | yes | yes |
| App admins of this app | `app-admin` | yes | yes |
| Guests who were added to this app | `app-guest` | yes | no |
| Guests who were not | | no | no |

The server checks this on every request, and leaves the admin part out of the page for everyone else. With
`--login`, requests that name no user are refused. Every program on the server can still reach the port directly
and claim to be anyone, so run only programs you trust there.

Protection beyond the login: a Content-Security-Policy that runs only the app's own scripts and lets no other site frame it,
and at most 30 questions and searches per person and minute, because they cost money. Uploads must be PDFs with a plain file name.
PDFs come from admins only, but Dark Line still reads them with the rights of this app: run it as a user of its own, without access to other data.

**Coming from the two separate apps** (`web/public.py` on 8765, `web/admin.py` on 8766): start `web/app.py` in
place of the first, stop the second and remove it from the dashboard.

**Coming from the roles `viewer`, `editor` and `manager`**: upgrade central-auth first. It turns everyone who had
one of them into an app guest, and keeps app admins. Then update this app, which no longer knows the old names.

### Behind another login

Any login proxy works that puts the signed-in user in a request header, such as oauth2-proxy or Authelia. Start the app with
`--login`, and describe the headers in `config.json`. Without this section, the app expects central-auth.

```json
"login": {
  "preset": "custom",
  "user_header": "Remote-User",
  "roles_header": "Remote-Groups",
  "admin_roles": ["library-admins"],
  "guest_roles": ["readers"],
  "sign_out": "https://login.example.com/logout"
}
```

| Setting | Meaning |
|---|---|
| `preset` | `central-auth` (default) needs no other setting. `custom` uses the ones below, and ignores the headers of central-auth |
| `user_header` | Header with the user. Required |
| `roles_header` | Header with the user's roles or groups |
| `roles_separator` | What separates them. `,` by default |
| `admin_roles` | Roles that get Embedding and Settings too |
| `admin_users` | The same for single users, exactly as the header names them. For logins without roles |
| `guest_roles` | Roles that get Ask and Search. Without this setting, everyone the login lets through |
| `sign_out` | Where "Sign out" leads. Without it there is no such link |

The proxy **must replace these headers** in every request, or remove them, so that a browser cannot send its own. The app
refuses a header that arrives twice, but cannot recognize a single forged one. The settings are read at the start, and
the app does not start with a wrong one. Restart it after a change.

Tests: `python -m unittest discover tests`

### Pages

The pages are built for phones first: tabs in a bottom tab bar on a phone, a sidebar on a wide screen
(links like `#search` open a tab directly). For admins, the status of the models, API key and
`content.db` is behind the button at the top right on a phone, and always in the sidebar on a wide screen.

On a phone, filters and pipeline options are folded, the Ask box is pinned above the tab bar, a
citation opens its source as a bottom sheet, and Settings shows one section at a time. "View page" shows a page's extracted text full screen; **Open PDF**
opens the PDF in the browser's own viewer.

For admins:

- **Embedding**: totals (books, chunks, % embedded, `content.db` size), then the books.
  - **Add PDFs** (button, or drop files anywhere) into `input/`; the trash icon deletes a PDF and its output folder.
  - **Add text** takes a title and a text, saves it, then runs Process all so it lands in `content.db`.
    A title that already exists (ignoring case) gets the text added to it; the same text twice is ignored.
  - Each book's status: pages, extracted, chunks, embedded (`cached/total`), in `content.db`.
  - **View**: the PDF next to its extracted pages or its chunks, to check extraction quality.
  - **Pipeline**: **Process selected** runs extract → chunk → embed on those books without touching
    `content.db`; **Process all & build content.db** runs every book, then rebuilds `content.db`.
    Shows the estimated cost of the next run and a live log. A dot on the tab means a run is in progress.
- **Settings**: chunk sizes and OCR. **Save changes** writes them to `config.json`; **Revert** undoes
  unsaved edits. Unsaved edits stay while you switch tabs. **Appearance** (System / Light / Dark) is
  saved in the browser (for everyone else, the page follows the system). Models, retrieval settings and the API key are not in the UI: see
  [Settings and API key](#settings-configjson-and-api-key).

For everyone:

- **Search**: query `content.db` per book (or all books) as **Hybrid**, **Semantic** (embeddings)
  or **Keyword** (normal full-text search, free), with scores, ranks, timings, highlighted matches
  and "Show in PDF". Toggle the query prefix to compare.
- **Ask (RAG)**: ask a question; the answer model replies from the retrieved chunks only. The answer
  streams in, with clickable citations [n] that open the source passage in the Sources column
  (and "Show in PDF"). The status line shows tokens, cost and timings. Ctrl+Enter sends.

## Embedding models (`pipeline/models.py`)

| Model | Price / 1M tokens* | Sizes it can store | Notes |
|---|---|---|---|
| `qwen/qwen3-embedding-8b` | $0.01 | 256 … 4096 (default 1024) | Query instruction prefix; best value |
| `baai/bge-m3` | $0.01 | 1024 only | Most tested on Arabic; no prefixes |
| `intfloat/multilingual-e5-large` | $0.01 | 1024 only | `query:` / `passage:` prefixes; 512-token chunks |
| `openai/text-embedding-3-large` | $0.13 | 256 … 3072 (default 1024) | OpenAI's best; no prefixes |
| `openai/text-embedding-3-small` | $0.02 | 256 … 1536 (default 1536) | Cheap; weaker on Arabic |
| `cohere/embed-5-pro` | $0.12 | 256 … 2048 (default 1024) | Sends `input_type` document/query |
| `google/gemini-embedding-2` | $0.20 | 768 / 1536 / 3072 (default 768) | Google's newest; `task: search result \| query:` / `title: none \| text:` prefixes (no `input_type`) |
| `google/gemini-embedding-001` | $0.15 | 768 / 1536 / 3072 (default 768) | Sends `input_type`; vectors re-normalized |

\*2026-12-21 prices; cost estimates use live prices from OpenRouter's public catalog.
To switch, set `embed.model` and `embed.dimensions` in `config.json`, then run Process all.
`content.db` records the exact `query_format` and `document_format` used, so a search wraps
queries the same way.

## Command line

```powershell
.\scripts\build.ps1                          # all books, then content.db
.\scripts\build.ps1 --only "كتاب الفقه"      # one book's folder only
```

| Option | What it does |
|---|---|
| `--only "Book A" "Book B"` | Process only these books (updates their folders, leaves `content.db` alone) |
| `--force` | Extract again even if the PDF has not changed |
| `--no-embed` | No API calls: use cached vectors only |
| `--prune` | Delete output folders whose source file was removed from `input/` |
| `--ocr off\|auto\|force`, `--lang ar` | Override the extraction settings for this run |
| `--model M`, `--dims N`, `--base-url URL` | Override the embedding settings for this run |
| `--strip-diacritics` / `--no-strip-diacritics` | Override `embed.strip_diacritics` for this run |
| `--input DIR` / `--output DIR` | Use other folders |

## Settings (`config.json`) and API key

| Setting | Default | Meaning |
|---|---|---|
| `extract.ocr` | `auto` | OCR only pages without text (`off`, `force`) |
| `extract.lang` | `null` | OCR language hint, e.g. `ar` |
| `chunk.target_chars` / `max_chars` | 1200 / 2000 | Chunk size (paragraphs packed up to target; never above max) |
| `chunk.overlap_chars` | 200 | Trailing paragraphs repeated at the start of the next chunk |
| `embed.model` | `qwen/qwen3-embedding-8b` | Any OpenRouter embedding model |
| `embed.dimensions` | 1024 | Vector length stored (longer vectors are cut and re-normalized) |
| `embed.provider` | `null` | Pin one OpenRouter provider (`allow_fallbacks: false`) |
| `embed.batch_size` | 64 | Chunks per API request |
| `embed.strip_diacritics` | `true` | Remove Arabic diacritics (harakat, shadda, tanween, sukun, Quranic marks) from the text sent to the embeddings API, for chunks and queries. Changing it re-embeds every book (both versions stay cached). Keyword search always ignores diacritics |
| `embed.query_instruction` | "Given a question, retrieve passages from the book that answer it" | Query-side prefix for instruction-aware models (Qwen3-Embedding); `null` for others (bge-m3, OpenAI) |
| `answer.model` | `deepseek/deepseek-v4.1-flash-1214` | OpenRouter chat model that writes answers (`~deepseek/deepseek-flash-latest` follows the newest Flash) |
| `answer.mode` | `hybrid` | How chunks are retrieved for a question (`semantic`, `keyword`) |
| `answer.k` | 8 | Chunks retrieved per question |
| `answer.max_context_chars` | 16000 | Most chunk text put in the prompt (lower-ranked chunks dropped past it) |
| `answer.temperature` / `max_tokens` | 0.2 / 2000 | Generation settings |
| `answer.reasoning` | `off` | `low`/`medium`/`high`: the model thinks before answering (slower; thinking counts toward `max_tokens`) |

The section `login` is described in [Behind another login](#behind-another-login).

The web app and the command line read this one file. Settings can change only `extract` and `chunk`. The `embed` and `answer` sections are edited in
`config.json` on the server and apply from the next request or run, without a restart. After changing `embed.model`
or `embed.dimensions`, run Process all: until then, searches keep using the model `content.db` was built with.

The key is read from the `OPENROUTER_API_KEY` environment variable, else from a git-ignored `.env`
file (`OPENROUTER_API_KEY=sk-or-...`), by the web app and the command line. They never write it and never send it to the browser;
admins only see whether a key is set.

## What each step does

1. **Extract** (PDFs; pasted texts are used as they are): Dark Line exports Markdown with page markers; one file per page. Skipped when the
   PDF (SHA-256), the settings and the Dark Line version are unchanged.
2. **Chunk**: paragraphs packed into chunks that keep page ranges and the current heading.
   `text_norm` applies normalization **ar-v2** (`pipeline/normalize.py`): harakat in presentation
   forms fixed, NFKC, no diacritics, no tatweel, أ/إ/آ/ٱ → ا, no Markdown marks; it feeds the keyword
   index. `text_embed` is what gets embedded: the same text, keeping the diacritics when
   `embed.strip_diacritics` is off. Queries must be normalized the same way.
3. **Embed**: vectors through the OpenAI-compatible `/embeddings` endpoint, L2-normalized float32.
   Cached per book in `embeddings.sqlite` by (model, dimensions, text hash): re-runs pay only for new text.
4. **Assemble**: `content.db` rebuilt from all book folders, written atomically.

## Search

`pipeline/search.py` searches `content.db` (the web app and `ask.py` use it):

1. `q = normalize(query)` (ar-v2) for keyword search. For the embedded query, remove diacritics
   only when `meta.strip_diacritics` is `"1"` (missing = `"1"`).
2. **Semantic**: embed `meta.query_format` with `{text}` replaced by `q` (e.g.
   `"Instruct: …\nQuery:{text}"` for Qwen3, `"query: {text}"` for e5, `"{text}"` for bge-m3)
   with `meta.embedding_model` at `meta.embedding_dims` (and `meta.embedding_provider` pinned if
   set); cut to `embedding_dims` and L2-normalize; score = dot product with each chunk vector of
   the selected book.
3. **Keyword**: FTS5 `MATCH '"word1"* OR "word2"*'` over `chunks_fts`, ordered by `bm25`.
4. **Hybrid**: Reciprocal Rank Fusion over the top 30 of each list: `score = Σ 1 / (60 + rank)`.

## Answers (RAG)

`pipeline/answer.py` answers a question in three steps:

1. **Retrieve**: `search.search()` with `answer.mode` and `answer.k` (keyword only if `content.db`
   has no vectors yet).
2. **Augment**: the results become sources `[1]…[k]` in rank order (book, pages, heading, original
   text with diacritics), up to `answer.max_context_chars`. The system prompt tells the model to use
   only those sources, cite every statement as `[n]`, say so when the sources do not answer, and
   reply in the question's language.
3. **Generate**: `POST {embed.base_url}/chat/completions` with `answer.model`, streamed. OpenRouter
   reports tokens and cost per answer. No sources found: no LLM call.

```powershell
.\scripts\ask.ps1 "ما حكم الشك بين الثالثة والرابعة؟"
.\scripts\ask.ps1 "..." --book "كتاب الفقه" --k 12 --reasoning low --model "~deepseek/deepseek-flash-latest"
```

A typical answer with the default settings costs about $0.0003 (≈4,500 prompt tokens).

## Output

```
output/
├── content.db                 everything search needs, all books in one file
└── <book>/                    one folder per book
    ├── book.json              id, title, file, sha256, page count, pages without text, settings
    ├── book.md                Dark Line's full Markdown export (for checking; PDFs only)
    ├── pages/0001.md …        one file per page, or per pasted text (empty file = page with no text)
    ├── chunks.jsonl           the chunks (text, text_norm, text_embed, pages, heading, hash)
    └── embeddings.sqlite      cached vectors
```

## content.db (schema v1)

All books share one database; every row carries its book's `doc_id`.

| Table | Contents |
|---|---|
| `meta` | `schema_version`, `built_at`, `embedding_model`, `embedding_dims`, `embedding_provider`, `query_format`, `document_format`, `normalization`, `strip_diacritics` (`1`/`0`) |
| `documents` | One row per book: `id` (= file name), `title`, `file_name`, `page_count`, `sha256` |
| `pages` | `(doc_id, page, text)`: the full text of every page (for pasted texts, page n is the nth text) |
| `chunks` | `doc_id`, `ord`, `page_start`, `page_end`, `heading`, `text`, `text_norm` |
| `chunk_vecs` | `(chunk_id, embedding)`: little-endian float32, L2-normalized (cosine = dot product) |
| `chunks_fts` | FTS5 keyword index over `chunks.text_norm` |

`meta.embedding_model` is set only when every chunk has a vector. A search covers one book
with `WHERE doc_id = ?` (or all books without it).

## Code

| File | Role |
|---|---|
| `build_db.py` | Entry point: runs the steps |
| `pipeline/books.py` | Finds books in `input/`, adds pasted texts, names their folders |
| `pipeline/extract.py` | Dark Line export, page split, `book.json` |
| `pipeline/normalize.py` | Arabic normalization (ar-v2), optional diacritics removal |
| `pipeline/chunk.py` | Chunking |
| `pipeline/embed.py` | Embeddings API client and per-book vector cache |
| `pipeline/db.py` | `content.db` schema and assembly |
| `pipeline/search.py` | Search over `content.db` (semantic, keyword, hybrid) |
| `pipeline/answer.py`, `ask.py` | Answers: retrieve → sources in the prompt → chat model (RAG steps 2–3) |
| `pipeline/models.py` | The model shortlist: sizes, prefixes, live prices |
| `pipeline/config.py`, `pipeline/apikey.py` | `config.json` and the API key |
| `web/app.py`, `web/static/app.js` | The web app: start here; ask, search |
| `web/admin.py`, `web/static/admin.js` | Its admin part: books, pipeline runs, settings. Every route is below `/api/admin/` |
| `web/login.py` | Which headers and roles the login in front uses |
| `web/common.py`, `web/static/common.js` | Under both: request checks, users and admins, start-up, page shell, book viewer (standard library HTTP server + plain HTML/JS) |
| `web/static/index.html`, `style.css` | The page. The server removes what is between `<!-- admin -->` and `<!-- /admin -->` for everyone else |

Requires Python 3.11+ and the Darkline CLI (`darkline`) on `PATH`. No Python packages.
