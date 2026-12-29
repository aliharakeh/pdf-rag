# pdf-rag

**Ask your PDFs a question. Get an answer that shows you the page it came from.**

pdf-rag turns a shelf of PDFs and pasted texts into something you can talk to. Ask in plain
language, and it finds the right passages, writes an answer from them, and links every
statement to its source. It is built for **Arabic first**, where ordinary search so often fails.

## Why you'll want it

A long PDF holds the answer, but finding it means guessing the exact word the author used. A general
chatbot answers at once, but you can't tell where the answer came from. pdf-rag gives you both:
the speed of a chat, and a page you can check.

- **Answers you can verify.** Every statement is cited as [1], [2]… Click a citation to read the passage, then open that page of the PDF.
- **Only your books.** The model is told to answer from your sources alone, and to say so when they don't have the answer.
- **Arabic done properly.** Search ignores diacritics and tatweel, and treats أ, إ, آ and ا as the same letter. Sources still show the original text.
- **Finds meaning, not just words.** Hybrid search combines semantic and keyword search, so a question works even when the book says it differently.
- **Costs next to nothing.** A typical answer costs about $0.0003 with the default answer model. Vectors are cached, so you pay only for text that is new.

## What's inside

| | |
|---|---|
| 💬 **Ask** | Streamed answers with clickable citations, plus the tokens, cost and time of each one |
| 🔎 **Search** | Hybrid, semantic or keyword, in one book or all of them, with highlighted matches. Keyword search is free |
| 📚 **Add books easily** | Drop in PDFs or paste text. Pages without text go through OCR |
| 🔬 **Check the quality** | See each PDF next to the text and chunks that were taken from it |
| 💸 **No surprise bills** | See the estimated cost before a run, and follow it in a live log |
| 🧠 **Choose your models** | Eight embedding models to pick from, from OpenAI, Google, Cohere, Qwen and others, through one OpenRouter key |
| 📱 **Made for phones** | A real mobile layout, with light and dark mode |
| 👥 **Ready to share** | Put it behind [central-auth](https://github.com/aliharakeh/central-auth): guests ask and search, admins manage the books |
| 🪶 **Nothing to maintain** | No Python packages, no vector database, no frontend build. Your whole library is one SQLite file |

## How it works

```
your PDFs ─► extract text ─► split into chunks ─► embed ─► content.db
                                                              │
your question ─► find the best passages ◄─────────────────────┘
                          │
                          └─► the model answers from them, with citations
```

Your files, the search index and the database stay on your machine. The text of your books is sent to
OpenRouter to be embedded, and your question goes there with the passages it needs to be answered.

## Get started

You need Python 3.11 or newer, the Dark Line CLI (`darkline`) on your `PATH` to read PDFs, and an
[OpenRouter](https://openrouter.ai) API key.

```sh
git clone https://github.com/aliharakeh/pdf-rag.git
cd pdf-rag
echo "OPENROUTER_API_KEY=sk-or-..." > .env     # on Windows, create this file in an editor
python web/app.py                              # on Windows: .\scripts\web.ps1
```

Open <http://127.0.0.1:8765>, go to **Embedding**, add your PDFs and choose
**Process all & build content.db**. Then go to **Ask**.

Prefer the terminal? Put the files in `input/`, then:

```sh
python build_db.py
python ask.py "ما حكم الشك بين الثالثة والرابعة؟"
```

## Share it with others

On your own computer there is no login, and nobody else can reach the app. To share it, put it on a
server behind [central-auth](https://github.com/aliharakeh/central-auth), which signs people in:

| Who | Ask, Search | Add books, change settings |
|---|---|---|
| Super admins and admins of this app | yes | yes |
| Guests you added to this app | yes | no |
| Everyone else | no | no |

Start it there with `python web/app.py --login`. The [access guide](docs/reference.md#access) has the details.

Already have a login, such as oauth2-proxy or Authelia? [Use that instead](docs/reference.md#behind-another-login). It takes a few lines in `config.json`.

## Learn more

- [Reference](docs/reference.md): every page, setting, model and command, the database schema and a map of the code
- [How search works](docs/reference.md#search) and [how answers are made](docs/reference.md#answers-rag)
- Run the tests with `python -m unittest discover tests`
