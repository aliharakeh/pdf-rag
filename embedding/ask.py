"""Ask a question about the books in output/content.db (RAG: retrieve → augment → generate).

    python embedding/ask.py "ما هي شروط الصلاة؟"
    python embedding/ask.py "..." --book "كتاب الفقه" --k 12 --reasoning low

The top chunks of content.db become numbered sources; the answer model (config answer.model,
default DeepSeek V4.1 Flash on OpenRouter) answers from them only and cites them as [n].
Settings come from config.json's "answer" section; options below override them for one question.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pipeline import answer, models, search
from pipeline.apikey import get_api_key
from pipeline.config import load_config

HERE = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question about the books in content.db.")
    parser.add_argument("question")
    parser.add_argument("--book", help="only this book (its id = PDF file name without .pdf)")
    parser.add_argument("--db", type=Path, default=HERE / "output" / "content.db")
    parser.add_argument("--model", help="OpenRouter chat model (config: answer.model)")
    parser.add_argument("--mode", choices=["hybrid", "semantic", "keyword"], help="retrieval (config: answer.mode)")
    parser.add_argument("--k", type=int, help="chunks retrieved (config: answer.k)")
    parser.add_argument("--reasoning", choices=answer.REASONING, help="config: answer.reasoning")
    parser.add_argument("--no-sources", action="store_true", help="do not print the source passages")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

    if not args.db.exists():
        print(f"{args.db} does not exist: build it first (build_db.py)", file=sys.stderr)
        return 1
    cfg = load_config()
    settings = answer.AnswerSettings.from_config(cfg, model=args.model, mode=args.mode, k=args.k, reasoning=args.reasoning)
    meta = search.load_index(args.db).meta
    query_format = meta.get("query_format") or (
        models.query_format(meta["embedding_model"], cfg["embed"]["query_instruction"]) if meta.get("embedding_model") else None)

    try:
        for ev in answer.ask(args.db, args.question, args.book, settings, get_api_key(), query_format):
            if ev["type"] == "retrieval":
                sources = ev["sources"]
                note = f" ({ev['note']})" if ev["note"] else ""
                print(f"[{len(sources)} sources, {ev['mode']} retrieval, {ev['retrieval_ms']} ms{note}; {settings.model}]\n",
                      file=sys.stderr)
            elif ev["type"] == "delta":
                print(ev["text"], end="", flush=True)
            elif ev["type"] == "done":
                if ev.get("no_sources"):
                    print("No passage matches this question.")
                    return 0
                print("\n")
                if ev.get("finish_reason") == "length":
                    print("(cut off at answer.max_tokens)", file=sys.stderr)
                cost = f", ${ev['cost_usd']:.5f}" if ev.get("cost_usd") is not None else ""
                print(f"[{ev['model']}: {ev['prompt_tokens']} in / {ev['completion_tokens']} out tokens{cost},"
                      f" {ev['total_ms'] / 1000:.1f} s]", file=sys.stderr)
    except (ValueError, search.EmbedError, answer.AnswerError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if not args.no_sources:
        print("\nSources:")
        for s in sources:
            pages = s["page_start"] if s["page_start"] == s["page_end"] else f"{s['page_start']}-{s['page_end']}"
            heading = f" · {s['heading']}" if s["heading"] else ""
            excerpt = " ".join(s["text"].split())[:160]
            print(f"  [{s['n']}] {s['title']}, p. {pages}{heading}\n      {excerpt}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
