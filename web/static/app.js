// pdf-rag page: ask and search, and for admins the views of admin.js. Talks to web/app.py.
import { $, api, closeKeyboard, el, initShell, isAdmin, isText, money, openViewer, pageLabel, send, wideLayout } from "./common.js";

const state = { books: [] }; // the books in content.db

// ---------------------------------------------------------------- books & models

async function loadInfo() {
  const data = await api("GET", "/api/info");
  state.books = data.books;
  for (const select of [$("#search-form").book, $("#ask-form").book]) {
    const current = select.value;
    select.replaceChildren(el("option", { value: "" }, "All books"),
      ...data.books.map((b) => el("option", { value: b.id }, b.title)));
    if (data.books.some((b) => b.id === current)) select.value = current;
  }
  showFilterSummary();

  const a = data.answer;
  $("#ask-meta").textContent = `${a.model.replace(/^~?[^/]+\//, "")} · ${a.mode} · ${a.k} chunks · reasoning ${a.reasoning}`;
  $("#ask-meta").title = `Answer model: ${a.model}`;

  const m = data.meta;
  const meta = $("#search-meta");
  $("#not-ready").hidden = !!m;
  if (!m) meta.textContent = "No books yet";
  else if (!m.embedding_model) meta.textContent = "No vectors yet: keyword mode only";
  else meta.textContent = `${m.embedding_model} · ${m.embedding_dims}d`;
  const prefix = $("#search-form").use_query_format;
  const fmt = data.query_format && data.query_format !== "{text}" ? data.query_format : null;
  prefix.disabled = !fmt;
  prefix.closest("label").title = fmt
    ? `Query sent as: ${fmt.replace("{text}", "<your query>")}`
    : "This model takes the query as it is (no prefix).";
}

// ---------------------------------------------------------------- search

// Arabic-aware highlight: match the normalized query words in the original text,
// allowing diacritics/tatweel between letters and any alef form for ا.
const ARABIC_MARKS = "[\\u0610-\\u061A\\u064B-\\u065F\\u0670\\u06D6-\\u06ED\\u0640]*";
function highlightPattern(normalizedQuery) {
  const words = normalizedQuery.split(/[^\p{L}\p{N}]+/u).filter((w) => w.length >= 2);
  if (!words.length) return null;
  const toPattern = (w) => [...w].map((ch) => {
    const base = ch === "ا" ? "[اأإآٱ]" : ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return base + ARABIC_MARKS;
  }).join("");
  return new RegExp(`(${words.sort((a, b) => b.length - a.length).map(toPattern).join("|")})`, "giu");
}

function highlighted(text, pattern) {
  if (!pattern) return [text];
  const parts = text.split(pattern);
  return parts.map((part, i) => (i % 2 ? el("mark", {}, part) : part));
}

const MODE_HELP = {
  hybrid: "Hybrid: semantic and keyword results merged with Reciprocal Rank Fusion. Usually the best of both.",
  semantic: "Semantic (embedding) search: the query is embedded with the model content.db was built with and compared to every chunk by cosine. Finds passages with the same meaning, even in other words.",
  keyword: "Keyword (normal) search: SQLite FTS5 over the normalized text. Matches the words themselves; no API call, no cost.",
};

function onSearchModeChange() {
  const f = $("#search-form");
  $("#mode-help").textContent = MODE_HELP[f.mode.value];
  f.use_query_format.closest("label").hidden = f.mode.value === "keyword"; // keyword search never embeds the query
}

// Phones: the closed filters say what they are set to.
function showFilterSummary() {
  const f = $("#search-form");
  const book = f.book.value ? state.books.find((b) => b.id === f.book.value)?.id ?? f.book.value : "All books";
  $("#filter-summary").replaceChildren(el("bdi", {}, book), ` · ${f.k.value} results`);
}

// Long passages: phones clamp them behind "Show more" (CSS), wide screens scroll them in place.
function addShowMore(card) {
  const text = card.querySelector(".result-text");
  if (text.scrollHeight <= text.clientHeight + 4) return;
  const more = el("button", { type: "button", class: "link more", "aria-expanded": "false" }, "Show more");
  more.addEventListener("click", () => {
    const open = card.classList.toggle("expanded");
    more.textContent = open ? "Show less" : "Show more";
    more.setAttribute("aria-expanded", open);
    if (!open) card.scrollIntoView({ block: "nearest" });
  });
  card.append(more);
}

const viewPageLabel = (book) => (isText(book) ? "View text" : book.has_pdf && wideLayout.matches ? "Show in PDF" : "View page"); // phones open the page's text

function scoreLabel(r, mode) {
  const bits = [];
  if (mode === "hybrid") bits.push(`RRF ${r.score.toFixed(4)}`);
  if (r.semantic_rank) bits.push(`semantic #${r.semantic_rank} · cos ${r.cosine.toFixed(3)}`);
  if (r.keyword_rank) bits.push(`keyword #${r.keyword_rank}`);
  return bits.join(" · ");
}

async function runSearch(event) {
  event.preventDefault();
  const f = event.target;
  const info = $("#search-info");
  const out = $("#search-results");
  const mode = f.mode.value;
  info.classList.remove("error-text");
  info.textContent = "Searching…";
  closeKeyboard(); // so the results show
  out.replaceChildren();
  try {
    const res = await api("POST", "/api/search", {
      query: f.query.value, book: f.book.value || null, mode, k: +f.k.value,
      use_query_format: f.use_query_format.checked && !f.use_query_format.disabled,
    });
    const t = res.timings;
    const timing = [
      t.embed_ms != null ? `query embedding ${res.query_cached ? "cached" : `${Math.round(t.embed_ms)} ms, ${res.tokens} tokens`}` : null,
      t.vector_ms != null ? `vectors ${Math.round(t.vector_ms)} ms` : null,
      t.keyword_ms != null ? `keyword ${Math.round(t.keyword_ms)} ms` : null,
    ].filter(Boolean).join(" · ");
    info.textContent = `${res.results.length} result(s) for “${res.query_normalized}” — ${timing}`;
    const pattern = highlightPattern(res.query_normalized);
    out.replaceChildren(...res.results.map((r) => {
      const book = state.books.find((b) => b.id === r.doc_id);
      const pages = pageLabel(book, r);
      return el("article", { class: "result" },
        el("div", { class: "result-head" },
          el("span", {}, el("strong", {}, `#${r.rank} `), el("bdi", {}, r.title), ` · ${pages}`,
            r.heading ? [" · ", el("bdi", {}, r.heading)] : null),
          el("span", {}, el("span", { class: "badge" }, scoreLabel(r, mode)),
            book ? el("button", { type: "button", class: "link", onclick: () => openViewer(book, r.page_start) }, viewPageLabel(book)) : null)),
        el("p", { class: "result-text", dir: "auto" }, highlighted(r.text, pattern)));
    }));
    out.querySelectorAll(".result").forEach(addShowMore);
    if (!res.results.length) out.replaceChildren(el("p", { class: "empty" }, "No results."));
  } catch (e) {
    info.classList.add("error-text");
    info.textContent = e.message;
  }
}

// ---------------------------------------------------------------- ask (RAG: retrieve → augment → generate)

const askState = { controller: null, text: "", sources: [], query: "", frame: 0 };
const DIGITS = "0-9\u0660-\u0669\u06F0-\u06F9"; // ASCII, Arabic-Indic and Persian digits
const toInt = (s) => +s.replace(/[\u0660-\u0669]/g, (d) => d.charCodeAt(0) - 0x0660)
  .replace(/[\u06F0-\u06F9]/g, (d) => d.charCodeAt(0) - 0x06F0);
const INLINE = new RegExp(`\\*\\*(.+?)\\*\\*|\\[([${DIGITS}]+(?:\\s*[,،]\\s*[${DIGITS}]+)*)\\]`, "gu");

// Phones: the source slides up over the answer instead of scrolling away from it.
function openSourceSheet(n) {
  const s = askState.sources.find((x) => x.n === n);
  if (!s) return;
  const book = state.books.find((b) => b.id === s.doc_id);
  const pages = pageLabel(book, s);
  $("#sheet-title").replaceChildren(el("span", { class: "cite static" }, String(n)), el("bdi", {}, s.title), ` · ${pages}`);
  $("#sheet-body").replaceChildren(
    ...(s.heading ? [el("p", { class: "muted small", dir: "auto" }, s.heading)] : []),
    el("p", { class: "result-text", dir: "auto" }, highlighted(s.text, highlightPattern(askState.query))));
  const open = $("#sheet-open");
  open.hidden = !book;
  open.textContent = viewPageLabel(book);
  open.onclick = () => { $("#source-sheet").close(); openViewer(book, s.page_start); };
  $("#source-sheet").showModal();
  $("#sheet-body").scrollTop = 0;
}

function focusSource(n) {
  if (!wideLayout.matches) { openSourceSheet(n); return; }
  const card = document.getElementById(`source-${n}`);
  if (!card) return;
  card.open = true;
  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  card.classList.remove("flash");
  void card.offsetWidth; // restart the animation
  card.classList.add("flash");
}

// Answer text → DOM: **bold**, citations [n] as buttons. No HTML from the model is ever parsed.
function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(last, m.index));
    if (m[1] != null) out.push(el("strong", {}, inline(m[1])));
    else for (const part of m[2].split(/\s*[,،]\s*/)) {
      const n = toInt(part);
      const s = askState.sources.find((x) => x.n === n);
      out.push(el("button", {
        type: "button", class: "cite", onclick: () => focusSource(n),
        title: s ? `${s.title}, ${pageLabel(state.books.find((b) => b.id === s.doc_id), s)}` : "unknown source",
      }, String(n)));
    }
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

function renderAnswer() {
  askState.frame = 0;
  const blocks = [];
  let list = null;
  for (const line of askState.text.split("\n")) {
    const t = line.trim();
    const item = t.match(new RegExp(`^(?:[-*•]|[${DIGITS}]+[.)])\\s+(.*)`, "u"));
    if (item) {
      if (!list) blocks.push(list = el(/^[-*•]/.test(t) ? "ul" : "ol"));
      list.append(el("li", {}, inline(item[1])));
      continue;
    }
    list = null;
    if (!t) continue;
    const heading = t.match(/^#{1,6}\s+(.*)/);
    blocks.push(heading ? el("p", { class: "answer-h" }, el("strong", {}, inline(heading[1]))) : el("p", {}, inline(t)));
  }
  $("#answer").replaceChildren(...blocks);
}

function renderSources(sources, query) {
  const pattern = highlightPattern(query);
  $("#ask-sources").replaceChildren(...(sources.length ? [el("h3", {}, `Sources (${sources.length})`)] : []),
    ...sources.map((s) => {
      const book = state.books.find((b) => b.id === s.doc_id);
      const pages = pageLabel(book, s);
      return el("details", { class: "source", id: `source-${s.n}` },
        el("summary", {},
          el("span", { class: "cite static" }, String(s.n)),
          el("bdi", {}, s.title), ` · ${pages}`, s.heading ? [" · ", el("bdi", {}, s.heading)] : null),
        el("div", { class: "source-tools" },
          el("span", { class: "badge" }, [s.semantic_rank ? `semantic #${s.semantic_rank}` : null,
            s.keyword_rank ? `keyword #${s.keyword_rank}` : null].filter(Boolean).join(" · ") || "retrieved"),
          book ? el("button", { type: "button", class: "link", onclick: () => openViewer(book, s.page_start) }, viewPageLabel(book)) : null),
        el("p", { class: "result-text", dir: "auto" }, highlighted(s.text, pattern)));
    }));
}

function markCited() {
  const cited = new Set([...$("#answer").querySelectorAll(".cite")].map((b) => +b.textContent));
  for (const s of askState.sources) document.getElementById(`source-${s.n}`)?.classList.toggle("cited", cited.has(s.n));
}

function setAsking(on) {
  $("#ask-form").querySelector("button[type=submit]").disabled = on;
  $("#ask-stop").hidden = !on;
}

function doneInfo(ev, retrieval) {
  const secs = (ms) => `${(ms / 1000).toFixed(1)} s`;
  const tokens = ev.prompt_tokens != null
    ? `${ev.prompt_tokens.toLocaleString()} in / ${ev.completion_tokens.toLocaleString()} out tokens`
      + (ev.reasoning_tokens ? ` (${ev.reasoning_tokens.toLocaleString()} reasoning)` : "") : null;
  return [ev.model, `${askState.sources.length} sources (${retrieval.mode}, ${retrieval.retrieval_ms} ms)`, tokens,
    ev.cost_usd != null ? money(ev.cost_usd) : null,
    ev.first_token_ms != null ? `first words ${secs(ev.first_token_ms)}` : null,
    ev.total_ms != null ? `answer ${secs(ev.total_ms)}` : null].filter(Boolean).join(" · ");
}

async function askQuestion(event) {
  event.preventDefault();
  const f = $("#ask-form");
  const info = $("#ask-info");
  const answer = $("#answer");
  const question = f.question.value;
  askState.controller?.abort();
  const controller = askState.controller = new AbortController();
  Object.assign(askState, { text: "", sources: [] });
  answer.hidden = true;
  answer.replaceChildren();
  $("#ask-empty").hidden = true;
  $("#ask-question span").textContent = question;
  $("#ask-question").hidden = false; // CSS: phones only
  closeKeyboard(); // so the answer shows
  if (!wideLayout.matches) { f.question.value = ""; window.scrollTo({ top: 0 }); }
  $("#ask-sources").replaceChildren();
  info.classList.remove("error-text");
  info.textContent = "Retrieving passages…";
  setAsking(true);
  let retrieval = null, finished = false;

  const handle = (ev) => {
    if (ev.type === "retrieval") {
      retrieval = ev;
      askState.sources = ev.sources;
      askState.query = ev.query_normalized;
      renderSources(ev.sources, ev.query_normalized);
      info.textContent = `${ev.sources.length} sources found (${ev.mode}, ${ev.retrieval_ms} ms)`
        + (ev.note ? ` · ${ev.note}` : "") + ` · ${ev.settings.model} is writing…`;
      $("#ask-meta").textContent = `${ev.settings.model} · ${ev.settings.k} chunks · reasoning ${ev.settings.reasoning}`;
    } else if (ev.type === "delta") {
      askState.text += ev.text;
      answer.hidden = false;
      askState.frame ||= requestAnimationFrame(renderAnswer);
    } else if (ev.type === "done") {
      finished = true;
      if (ev.no_sources) {
        info.textContent = "No passage matches this question, so nothing was sent to the answer model.";
        return;
      }
      cancelAnimationFrame(askState.frame);
      renderAnswer();
      markCited();
      info.textContent = doneInfo(ev, retrieval)
        + (ev.finish_reason === "length" ? " · ⚠ cut off at the max answer tokens" : "");
    } else if (ev.type === "error") {
      finished = true;
      info.classList.add("error-text");
      info.textContent = ev.error;
    }
  };

  try {
    const res = await send("/api/ask", {
      method: "POST", signal: controller.signal,
      headers: { "X-PDF-RAG": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ question, book: f.book.value || null }),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || res.statusText);
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        if (line) handle(JSON.parse(line));
      }
    }
    if (!finished) throw new Error("The answer stopped before the end (connection closed).");
  } catch (e) {
    if (e.name === "AbortError") {
      info.textContent = "Stopped.";
    } else {
      info.classList.add("error-text");
      info.textContent = e.message;
      if (!askState.text) f.question.value ||= question; // nothing came back: ready to resend
    }
    if (askState.text) { renderAnswer(); markCited(); }
  } finally {
    if (askState.controller === controller) {
      askState.controller = null;
      setAsking(false);
    }
  }
}

async function init() {
  $("#search-form").addEventListener("submit", runSearch);
  for (const r of $("#search-form").querySelectorAll("input[name=mode]")) r.addEventListener("change", onSearchModeChange);
  onSearchModeChange();
  $("#search-form").addEventListener("change", showFilterSummary);
  $("#ask-question").addEventListener("click", () => {
    const box = $("#ask-form").question;
    box.value = $("#ask-question span").textContent;
    box.focus();
  });
  $("#ask-form").addEventListener("submit", askQuestion);
  $("#ask-form").question.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#ask-form").requestSubmit(); }
  });
  $("#ask-stop").addEventListener("click", () => askState.controller?.abort());

  const load = () => loadInfo().catch((e) => { $("#search-meta").textContent = $("#ask-meta").textContent = e.message; });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); }); // books may have been rebuilt

  const admin = isAdmin ? await import("./admin.js") : null;
  admin?.init(load);
  initShell({ ask: "Ask", search: "Search", ...admin?.views }, "ask", admin?.onView);
  load();
}

init();
