# pdf-rag

Search a set of PDFs (Arabic first) by meaning and by keyword.

The PDFs are processed on a PC into one SQLite database, `content.db`: page text, chunks,
embedding vectors and a keyword index. Only a search query needs the embeddings API; the search
itself runs locally over `content.db`.

```
pdf-rag/
└── embedding/   PDFs → text → chunks → vectors → content.db (Python + Dark Line), with a web UI
```

## Embedding pipeline

```powershell
.\embedding\scripts\web.ps1     # web UI: add PDFs, run extract → chunk → embed, inspect results, try search
.\embedding\scripts\build.ps1   # the same from the command line
```

See [embedding/README.md](embedding/README.md).
