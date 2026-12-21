# pdf-rag

Ask questions about a set of PDFs (Arabic first) and get answers that cite the pages they come from.

The PDFs are processed on a PC into one SQLite database, `content.db`: page text, chunks,
embedding vectors and a keyword index. A question then goes through the three RAG steps:

1. **Retrieve**: hybrid search (meaning + keywords) over `content.db` finds the best chunks.
2. **Augment**: those chunks go into the prompt as numbered sources.
3. **Generate**: an LLM (DeepSeek V4.1 Flash through OpenRouter) answers from those sources only, citing them as [1], [2]…

```
pdf-rag/
└── embedding/   PDFs → text → chunks → vectors → content.db (Python + Dark Line), search and answers, with a web UI
```

## Embedding pipeline

```powershell
.\embedding\scripts\web.ps1     # web UI: add PDFs, run extract → chunk → embed, inspect results, ask, try search
.\embedding\scripts\build.ps1   # build content.db from the command line
.\embedding\scripts\ask.ps1 "سؤالك"   # ask a question from the command line
```

See [embedding/README.md](embedding/README.md).
