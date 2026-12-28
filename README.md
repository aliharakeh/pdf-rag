# pdf-rag

Ask questions about a set of PDFs and pasted texts (Arabic first) and get answers that cite the pages they come from.

They are processed on a PC into one SQLite database, `output/content.db`: page text, chunks,
embedding vectors and a keyword index.

```
input/<book>.pdf ─► extract (Dark Line) ─► chunk (+ Arabic normalization) ─► embed (OpenRouter) ─► output/content.db
```

A question then goes through the three RAG steps:

1. **Retrieve**: hybrid search (meaning + keywords) over `content.db` finds the best chunks.
2. **Augment**: those chunks go into the prompt as numbered sources.
3. **Generate**: an LLM (DeepSeek V4.1 Flash through OpenRouter) answers from those sources only, citing them as [1], [2]…

```powershell
.\scripts\public.ps1            # public app: ask and search
.\scripts\admin.ps1             # admin app: add PDFs, run extract → chunk → embed, inspect results, settings
.\scripts\build.ps1             # build content.db from the command line
.\scripts\ask.ps1 "سؤالك"       # ask a question from the command line
```

Each PDF is one **book**. Its file name without `.pdf` is the book's **id and title**
(`input/كتاب الفقه.pdf` → book `كتاب الفقه`). Every book gets its own folder in `output/`,
so two books never share an output.

**Pasted texts** are grouped by title: `input/<title>.txt` holds every text added under that title
(separated by form feeds), and the title is a book like any other. Each text counts as one "page"
and is chunked on its own, so a chunk never mixes two texts. A title cannot be shared with a PDF
(if both files are put in `input/` by hand, the PDF is used).

## Web apps

| App | Start | Address | Pages |
|---|---|---|---|
| **Public** | `.\scripts\public.ps1` | http://127.0.0.1:8765 | Ask, Search |
| **Admin** | `.\scripts\admin.ps1` | http://127.0.0.1:8766 | Embedding, Settings |

Each app is its own server process with its own API; run either one or both. On Linux:
`python web/public.py --no-browser` and `python web/admin.py --no-browser`.

They share three things:

- **`config.json`**: the embedding model and the answer model, for both apps.
- **`OPENROUTER_API_KEY`**: one environment variable; admin embeds the books with it, public embeds
  questions and writes answers.
- **`output/content.db`**: admin builds it, public reads it (a rebuilt one is picked up without a restart).

The public app has no admin routes: it cannot add, remove or process books or change settings, and it
shows only books that are in `content.db`. Anyone who can open it can read those books in full, PDFs included.

### Access

Both apps listen on 127.0.0.1 only, and there is no option to change that: on a PC or a VPS, only that
machine can open them. They have no login of their own. To open them from elsewhere, put them behind
[central-auth](#behind-central-auth), never behind a plain public reverse proxy. Started without
`--login`, they refuse requests made under any host name but `127.0.0.1` or `localhost`.

For yourself alone, an SSH tunnel to the machine also works, with the same addresses:

```
ssh -L 8765:127.0.0.1:8765 -L 8766:127.0.0.1:8766 user@server
```

### Behind central-auth

[central-auth](https://github.com/aliharakeh/central-auth) and NGINX sign people in and tell the apps who
they are and which roles they have. On the server, start the apps with `--login`:

```
python web/public.py --login
python web/admin.py --login
```

Then add each in the central-auth dashboard, **Apps**, **Add an app**: a name, and the local address `8765` or
`8766`. They work below a path (`/pdf-rag`) and on a hostname of their own. PDFs over 100 MB need a higher
"Largest upload" there. The two are separate apps in the dashboard, so everyone gets their own roles in each:

| Role | Public app | Admin app |
|---|---|---|
| `viewer`, or any other role | Ask, search, read the books | Look at books, status and settings |
| `editor` | the same | Also add PDFs and texts, run and stop the pipeline |
| `manager` | the same | Also replace and delete books, change settings |
| none | no access | no access |

central-auth shows a hint with every role. Its usual hints are general, so give each app its own: in the
dashboard, open the app's **People and roles**, then the role, and paste:

| Role | Hint for the public app | Hint for the admin app |
|---|---|---|
| Viewer | Can ask questions, search and read all books. | Can look at the books, their status and the settings. Cannot change anything. |
| Editor | Can ask questions, search and read all books. | Can look, add PDFs and texts, and run or stop the processing. Cannot delete books or change settings. |
| Manager | Can ask questions, search and read all books. | Can add, replace and delete books, run the processing, and change the settings. |

System admins, and the app admins of an app, have every role in it. The server checks the role on every
request, and the page leaves out what the user may not do. With `--login`, requests that name no user are
refused. Every program on the server can still reach the ports directly and claim to be anyone, so run only
programs you trust there.

Tests: `python -m unittest discover tests`

### Pages

The pages are built for phones first: tabs in a bottom tab bar on a phone, a sidebar on a wide screen
(links like `#search` open a tab directly). In the admin app, the status of the models, API key and
`content.db` is behind the button at the top right on a phone, and always in the sidebar on a wide screen.

On a phone, filters and pipeline options are folded, the Ask box is pinned above the tab bar, a
citation opens its source as a bottom sheet, and Settings shows one section at a time. "View page" shows a page's extracted text full screen; **Open PDF**
opens the PDF in the browser's own viewer.

Admin:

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
  saved in the browser (the public app follows the system). Models, retrieval settings and the API key are not in the UI: see
  [Settings and API key](#settings-configjson-and-api-key).

Public:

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

Both apps and the command line read this one file. The admin app can change only `extract` and `chunk`. The `embed` and `answer` sections are edited in
`config.json` on the server and apply from the next request or run, without a restart. After changing `embed.model`
or `embed.dimensions`, run Process all: until then, searches keep using the model `content.db` was built with.

The key is read from the `OPENROUTER_API_KEY` environment variable, else from a git-ignored `.env`
file (`OPENROUTER_API_KEY=sk-or-...`), by both apps. They never write it and never send it to the browser;
the admin page only sees whether a key is set.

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

`pipeline/search.py` searches `content.db` (the public app and `ask.py` use it):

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
| `web/admin.py`, `web/static/admin/` | The admin app: books, pipeline runs, settings |
| `web/public.py`, `web/static/public/` | The public app: ask, search |
| `web/common.py`, `web/static/shared/` | What both share: request checks, users and roles, start-up, styles, book viewer (standard library HTTP server + plain HTML/JS) |

Requires Python 3.11+ and the Darkline CLI (`darkline`) on `PATH`. No Python packages.
