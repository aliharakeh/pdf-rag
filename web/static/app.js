// pdf-rag embedding UI: plain JS, talks to web/server.py.
const $ = (sel) => document.querySelector(sel);

const state = { books: [], selected: new Set(), config: null, logNext: 0, runId: 0, running: false, polling: null };

// ---------------------------------------------------------------- API

async function api(method, path, body) {
  const init = { method, headers: { "X-PDF-RAG": "1" } };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
  return data;
}

const bookUrl = (id, what) => `/api/books/${encodeURIComponent(id)}/${what}`;

// ---------------------------------------------------------------- helpers

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v === true) node.setAttribute(k, "");
    else if (v !== false && v != null) node.setAttribute(k, v);
  }
  node.append(...children.flat().filter((c) => c != null));
  return node;
}

// <svg class="icon"><use href="#i-name"/></svg>, decorative.
function icon(name) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function formatBytes(n) {
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}

function confirmDialog(title, text, okLabel = "OK") {
  const dialog = $("#confirm-dialog");
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-ok").textContent = okLabel;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      const ok = dialog.returnValue === "ok";
      dialog.returnValue = "";
      resolve(ok);
    }, { once: true });
  });
}

// ---------------------------------------------------------------- state & rendering

async function refresh() {
  const s = await api("GET", "/api/state");
  state.last = s;
  state.books = s.books;
  state.config = s.config;
  for (const id of [...state.selected]) if (!s.books.some((b) => b.id === id)) state.selected.delete(id);
  renderHeader(s);
  renderStats(s);
  renderBooks(s);
  if (!settings.dirty) fillSettings();
  const dbStamp = s.db?.meta?.built_at ?? null;
  if (dbStamp !== state.dbStamp) {
    state.dbStamp = dbStamp;
    loadSearchBooks().catch((e) => { $("#search-meta").textContent = e.message; });
  }
  if (s.job.running && !state.polling) startPolling(s.job.run_id, true);
}

const money = (usd) => (usd == null ? "?" : usd === 0 ? "$0" : usd < 0.0001 ? "< $0.0001"
  : usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`);
const perM = (usd) => (usd == null ? "price unknown" : `$${+usd.toFixed(4)} / 1M tokens`);

// Sidebar status entry: text, tooltip and ok/warn state.
function setStatus(id, text, title, kind) {
  const node = $(id);
  node.querySelector(".status-text").textContent = text;
  node.title = title ?? text;
  node.className = `status${kind ? ` ${kind}` : ""}`;
}

function renderHeader(s) {
  const m = s.model;
  setStatus("#model-chip", `${m.label} · ${m.dims}d`, `Embedding model: ${m.id} · ${perM(m.price_usd_per_m)} (${m.price_source})`);

  const est = s.estimate;
  const estimate = $("#estimate");
  if (!s.books.length) estimate.textContent = "";
  else if (!s.books.some((b) => b.extracted)) estimate.textContent = "Process the books once to see what embedding them will cost.";
  else if (!est.chunks) estimate.replaceChildren(`Every chunk already has a vector for ${m.label} (${m.dims}d): rebuilding costs nothing.`);
  else estimate.replaceChildren(
    `To embed: ${est.chunks.toLocaleString()} chunks ≈ ${est.tokens.toLocaleString()} tokens ≈ `,
    el("strong", {}, money(est.cost_usd)),
    ` with ${m.label} (${perM(m.price_usd_per_m)}, ${m.price_source}). Rough estimate.`);

  const a = s.config.answer;
  const shortModel = a.model.replace(/^~?[^/]+\//, "");
  const answerTitle = `Answer model: ${a.model} · ${a.mode} retrieval · ${a.k} chunks · reasoning ${a.reasoning}`;
  setStatus("#answer-chip", shortModel, answerTitle);
  const askMeta = $("#ask-meta");
  askMeta.textContent = `${shortModel} · ${a.mode} · ${a.k} chunks · reasoning ${a.reasoning}`;
  askMeta.title = `${answerTitle} (change in Settings)`;

  setStatus("#key-chip", s.api_key ? `API key ✓ (${s.api_key})` : "No API key",
    s.api_key ? "OpenRouter API key is set" : "No OpenRouter API key: add one in Settings", s.api_key ? "ok" : "warn");

  if (!s.db) setStatus("#db-chip", "content.db not built", null, "warn");
  else if (s.db.error) setStatus("#db-chip", "content.db error", s.db.error, "warn");
  else {
    const c = s.db.counts, dm = s.db.meta;
    const vec = dm.embedding_model ? `${dm.embedding_model} ${dm.embedding_dims}d` : "no vectors";
    setStatus("#db-chip", `content.db · ${c.chunks.toLocaleString()} chunks`,
      `content.db: ${c.documents} books · ${c.chunks} chunks · ${vec} · ${formatBytes(s.db.size_bytes)} · built ${dm.built_at}`,
      dm.embedding_model ? "ok" : "warn");
  }

  // Phones show the status list behind a button: a warning dot on it says something needs attention.
  const warn = !!document.querySelector("#status-list .status.warn");
  $("#status-button").classList.toggle("warn", warn);
  $("#status-button").setAttribute("aria-label", warn ? "Status (needs attention)" : "Status");
}

function formatDate(value) {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function renderStats(s) {
  const sum = (key) => s.books.reduce((n, b) => n + (b[key] || 0), 0);
  const extracted = s.books.filter((b) => b.extracted).length;
  $("#stat-books").textContent = s.books.length.toLocaleString();
  $("#stat-pages").textContent = s.books.length ? `${sum("page_count").toLocaleString()} pages` : "add PDFs to start";
  $("#stat-chunks").textContent = extracted ? sum("chunks").toLocaleString() : "–";
  $("#stat-extracted").textContent = s.books.length ? `${extracted}/${s.books.length} books extracted` : "";

  const total = sum("unique_chunks"), done = Math.min(sum("embedded"), total);
  $("#stat-embedded").textContent = total ? `${Math.round((done / total) * 100)}%` : "–";
  $("#stat-embedded").title = total ? `${done.toLocaleString()} of ${total.toLocaleString()} chunks have a vector` : "";
  $("#stat-meter").style.inlineSize = total ? `${(done / total) * 100}%` : "0";

  if (!s.db || s.db.error) {
    $("#stat-db").textContent = s.db?.error ? "error" : "not built";
    $("#stat-db-sub").textContent = s.db?.error ?? "Process all to build it";
  } else {
    $("#stat-db").textContent = formatBytes(s.db.size_bytes);
    const n = s.db.counts.documents;
    $("#stat-db-sub").textContent = `${n} book${n === 1 ? "" : "s"} · built ${formatDate(s.db.meta.built_at)}`;
  }
}

function statusCell(text, kind) {
  return el("td", {}, el("span", { class: `status-${kind}` }, text));
}

// Narrow cards: one status instead of five columns, naming the next step when there is one.
function bookState(b) {
  if (!b.extracted) return ["Not processed yet", "none"];
  if (b.changed) return ["PDF changed: process again", "warn"];
  if (!b.unique_chunks) return ["No text found", "warn"];
  if (b.embedded < b.unique_chunks) return [`Embedded ${b.embedded}/${b.unique_chunks}`, "warn"];
  if (!b.in_db) return ["Not in content.db: run Process all", "warn"];
  return ["✓ Ready to search", "ok"];
}

function renderBooks(s) {
  const tbody = $("#books tbody");
  const shown = tbody.children[bookPager.settled]?.dataset.book; // stay on this card after the re-render
  tbody.replaceChildren();
  $("#book-count").textContent = s.books.length ? `(${s.books.length})` : "";
  $("#empty-books").hidden = s.books.length > 0;

  for (const b of s.books) {
    const check = el("input", { type: "checkbox", "aria-label": `Select ${b.id}` });
    check.checked = state.selected.has(b.id);
    check.addEventListener("change", () => {
      check.checked ? state.selected.add(b.id) : state.selected.delete(b.id);
      updateSelectionUi();
    });

    let extracted;
    if (!b.extracted) extracted = statusCell("not yet", "none");
    else if (b.changed) extracted = statusCell("PDF changed", "warn");
    else extracted = statusCell(b.pages_without_text.length ? `✓ (${b.pages_without_text.length} empty pages)` : "✓", b.pages_without_text.length ? "warn" : "ok");

    let embedded;
    if (!b.unique_chunks) embedded = statusCell("–", "none");
    else if (b.embedded >= b.unique_chunks) embedded = statusCell(`✓ ${b.embedded}/${b.unique_chunks}`, "ok");
    else embedded = statusCell(`${b.embedded}/${b.unique_chunks}`, b.embedded ? "warn" : "none");

    const count = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
    const meta = [b.page_count != null ? count(b.page_count, "page") : null, b.extracted ? count(b.chunks, "chunk") : null].filter(Boolean);
    const [stateText, stateKind] = bookState(b);
    const emptyPages = b.extracted ? b.pages_without_text.length : 0;

    tbody.append(el("tr", { dataset: { book: b.id } },
      el("td", {}, el("label", { class: "row-check" }, check)),
      el("td", {}, el("div", { class: "book-cell" }, el("span", { class: "book-icon" }, icon("file")),
        el("div", {},
          el("div", { class: "book-title" }, el("bdi", {}, b.id)),
          el("div", { class: "book-file" }, formatBytes(b.size_bytes),
            el("span", { class: "narrow-only" }, meta.map((m) => ` · ${m}`).join(""))),
          el("div", { class: "narrow-only book-state" },
            el("span", { class: `status-${stateKind}` }, stateText),
            emptyPages ? el("span", { class: "status-warn" }, count(emptyPages, "empty page")) : null)))),
      el("td", { class: "num" }, b.page_count ?? "–"),
      extracted,
      el("td", { class: "num" }, b.extracted ? String(b.chunks) : "–"),
      embedded,
      b.in_db ? statusCell("✓", "ok") : statusCell("–", "none"),
      el("td", { class: "actions" },
        el("button", { type: "button", class: "ghost", "aria-label": `View ${b.id}`, disabled: !b.extracted, onclick: () => openViewer(b) },
          icon("eye"), el("span", { class: "btn-label", "aria-hidden": "true" }, "View")),
        el("button", { type: "button", class: "ghost danger", "aria-label": `Remove ${b.id}`, title: "Remove", onclick: () => removeBook(b) }, icon("trash"), el("span", { class: "narrow-only", "aria-hidden": "true" }, "Remove"))),
    ));
  }

  const keep = [...tbody.children].findIndex((tr) => tr.dataset.book === shown);
  goToBook(keep >= 0 ? keep : Math.min(bookPager.settled, s.books.length - 1), "instant");
  syncBookPager(false);

  const orphans = $("#orphans");
  orphans.hidden = !s.orphans.length;
  orphans.textContent = s.orphans.length
    ? `Output folders without a PDF in input/: ${s.orphans.join(", ")}. They are left out of content.db.`
    : "";
  updateSelectionUi();
}

// ---------------------------------------------------------------- book cards: prev / next (narrow layout)

// settled: the card at rest; target: the card a button press is scrolling to, so quick presses add up.
const bookPager = { settled: 0, target: null };

function nearestBook() {
  const track = $("#books tbody");
  const middle = track.scrollLeft + track.clientWidth / 2;
  const distance = (tr) => Math.abs(tr.offsetLeft - track.firstElementChild.offsetLeft + tr.offsetWidth / 2 - middle);
  const cards = [...track.children];
  return cards.reduce((best, tr, i) => (distance(tr) < distance(cards[best]) ? i : best), 0);
}

function goToBook(i, behavior) {
  const track = $("#books tbody"), card = track.children[i];
  if (!card || track.scrollWidth <= track.clientWidth) return; // the wide table doesn't scroll
  track.scrollTo({ left: card.offsetLeft - track.firstElementChild.offsetLeft, behavior });
}

function showBookPosition(i) {
  $("#book-pos").textContent = `${i + 1} / ${$("#books tbody").children.length}`;
}

function stepBook(delta) {
  const last = $("#books tbody").children.length - 1;
  const i = Math.max(0, Math.min(last, (bookPager.target ?? nearestBook()) + delta));
  bookPager.target = i;
  showBookPosition(i);
  goToBook(i, matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth");
}

// Once scrolling rests (or the layout changed): position, disabled ends, and an announcement if the card changed.
function syncBookPager(announce) {
  const track = $("#books tbody"), n = track.children.length;
  bookPager.target = null;
  const cards = n > 1 && getComputedStyle(track).display === "grid";
  $("#book-pager").hidden = !cards;
  if (!cards) return;
  const i = nearestBook(), prev = $("#book-prev"), next = $("#book-next"), focused = document.activeElement;
  prev.disabled = i === 0;
  next.disabled = i === n - 1;
  if (focused === prev && prev.disabled) next.focus(); // a disabled button would drop the focus
  if (focused === next && next.disabled) prev.focus();
  showBookPosition(i);
  if (announce && i !== bookPager.settled) $("#book-pos-status").textContent = `Book ${i + 1} of ${n}: ${track.children[i].dataset.book}`;
  bookPager.settled = i;
}

function initBookPager() {
  const track = $("#books tbody");
  $("#book-prev").addEventListener("click", () => stepBook(-1));
  $("#book-next").addEventListener("click", () => stepBook(1));
  const settle = () => syncBookPager(true);
  let timer = 0;
  if ("onscrollend" in window) track.addEventListener("scrollend", settle);
  track.addEventListener("scroll", () => {
    if (bookPager.target == null) showBookPosition(nearestBook()); // follow the finger
    if (!("onscrollend" in window)) { clearTimeout(timer); timer = setTimeout(settle, 120); }
  }, { passive: true });
  let width = 0;
  new ResizeObserver(([entry]) => { // width only (0 while the tab is hidden): a height change must not cut a scroll short
    if (entry.contentRect.width === width) return;
    width = entry.contentRect.width;
    if (!width) return;
    goToBook(bookPager.settled, "instant");
    syncBookPager(false);
  }).observe($(".table-wrap"));
}

function updateSelectionUi() {
  const all = $("#select-all");
  all.checked = state.books.length > 0 && state.selected.size === state.books.length;
  all.indeterminate = state.selected.size > 0 && state.selected.size < state.books.length;
  const btn = $("#run-selected");
  btn.disabled = state.running || state.selected.size === 0;
  btn.textContent = state.selected.size ? `Process selected (${state.selected.size})` : "Process selected";
  $("#run-all").disabled = state.running || state.books.length === 0;
}

// ---------------------------------------------------------------- upload & remove

async function uploadFiles(files) {
  const pdfs = [...files].filter((f) => f.name.toLowerCase().endsWith(".pdf"));
  const status = $("#upload-status");
  if (!pdfs.length) { status.textContent = "Only .pdf files can be added."; return; }
  let added = 0;
  for (const file of pdfs) {
    status.textContent = `Uploading ${file.name} (${formatBytes(file.size)})…`;
    const send = (overwrite) => fetch(`/api/upload?name=${encodeURIComponent(file.name)}&overwrite=${overwrite ? 1 : 0}`, {
      method: "PUT", headers: { "X-PDF-RAG": "1", "Content-Type": "application/pdf" }, body: file,
    });
    let res = await send(false);
    if (res.status === 409) {
      const ok = await confirmDialog("Replace book?", `"${file.name}" is already in input/. Replace it with the new file?`, "Replace");
      if (!ok) continue;
      res = await send(true);
    }
    if (res.ok) added++;
    else status.textContent = `${file.name}: ${(await res.json().catch(() => ({}))).error || res.statusText}`;
  }
  if (added) status.textContent = `Added ${added} book(s). Select them and press Process.`;
  await refresh();
}

async function removeBook(b) {
  const ok = await confirmDialog("Remove book?",
    `This deletes "${b.file_name}" from input/ and its output folder (pages, chunks, cached vectors). content.db keeps it until the next "Process all".`,
    "Remove");
  if (!ok) return;
  try {
    await api("DELETE", `/api/books/${encodeURIComponent(b.id)}`);
    state.selected.delete(b.id);
  } catch (e) {
    alert(e.message);
  }
  await refresh();
}

// ---------------------------------------------------------------- run & log

async function run(books) {
  const body = { books, force: $("#opt-force").checked, no_embed: $("#opt-no-embed").checked };
  try {
    const { run_id } = await api("POST", "/api/run", body);
    startPolling(run_id, false);
  } catch (e) {
    appendLog(`! ${e.message}`);
  }
}

function setRunning(running) {
  state.running = running;
  $("#run-progress").hidden = !running;
  $("#run-stop").hidden = !running;
  $("#nav-running").hidden = !running;
  updateSelectionUi();
}

function appendLog(...lines) {
  const log = $("#log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.append(lines.join("\n") + "\n");
  if (atBottom) log.scrollTop = log.scrollHeight;
}

function startPolling(runId, resume) {
  if (state.polling) clearInterval(state.polling);
  if (state.runId !== runId) {
    state.runId = runId;
    state.logNext = 0;
    if (!resume) $("#log").textContent = "";
  }
  setRunning(true);
  const tick = async () => {
    try {
      const job = await api("GET", `/api/job?since=${state.logNext}`);
      if (job.lines.length) appendLog(...job.lines);
      state.logNext = job.next;
      if (!job.running) {
        clearInterval(state.polling);
        state.polling = null;
        setRunning(false);
        await refresh();
      }
    } catch (e) {
      appendLog(`! ${e.message}`);
    }
  };
  state.polling = setInterval(tick, 700);
  tick();
}

// ---------------------------------------------------------------- settings

let modelCatalog = null;

function selectedModel() {
  const id = $("#settings-form").querySelector("input[name=model]:checked")?.value;
  return modelCatalog?.models.find((m) => m.id === id) ?? null;
}

function onModelChange(keepDims) {
  const f = $("#settings-form");
  const m = selectedModel();
  if (!m) return;
  const previous = keepDims ?? +f.dimensions.value;
  f.dimensions.replaceChildren(...m.dims_options.map((d) =>
    el("option", { value: d }, `${d}${d === m.native_dims ? " (full)" : ""}${d === m.default_dims ? " · recommended" : ""}`)));
  f.dimensions.value = m.dims_options.includes(previous) ? previous : m.default_dims;
  f.dimensions.disabled = m.dims_options.length === 1;
  $("#instruction-field").hidden = !m.query_format.includes("{instruction}");
}

// The catalog (live prices) is fetched once per page load; the cards are re-rendered from it.
let catalogRequest = null;
function loadModelCatalog() {
  catalogRequest ??= api("GET", "/api/models").then((c) => (modelCatalog = c)).catch((e) => { catalogRequest = null; throw e; });
  return catalogRequest;
}

async function renderModelCards(currentId, currentDims) {
  const box = $("#model-cards");
  if (!modelCatalog) box.replaceChildren(el("p", { class: "muted" }, "Loading prices…"));
  try {
    await loadModelCatalog();
  } catch (e) {
    box.replaceChildren(el("p", { class: "error" }, `Cannot load models: ${e.message}`));
    return;
  }
  $("#models-error").textContent = modelCatalog.error
    ? `Live prices unavailable (${modelCatalog.error}); showing prices as of the last check.` : "";
  const allTokens = state.last?.estimate?.all_tokens ?? 0;
  box.replaceChildren(...modelCatalog.models.map((m) => {
    const radio = el("input", { type: "radio", name: "model", value: m.id, required: true });
    radio.checked = m.id === currentId;
    radio.addEventListener("change", () => onModelChange());
    const cost = allTokens ? ` · ≈ ${money((allTokens * m.price_usd_per_m) / 1e6)} for your books` : "";
    const dims = m.dims_options.length > 1 ? `${m.dims_options[0]}–${m.native_dims}d` : `${m.native_dims}d`;
    // Compact: name + price, then one meta line. Notes and warnings show on the selected card (CSS), else on hover.
    return el("label", { class: "model-card", title: [m.arabic_notes, ...m.warnings].join("\n") },
      radio,
      el("span", { class: "model-name" }, m.label, el("code", {}, m.id),
        ...(m.warnings.length ? [el("span", { class: "model-flag" }, " ⚠")] : [])),
      el("span", { class: "price", title: `Price ${m.price_source}` },
        el("strong", {}, `$${+m.price_usd_per_m.toFixed(4)}`), " / 1M"),
      el("span", { class: "model-meta" },
        `${dims} · ${m.context_tokens.toLocaleString()} tokens${cost}` +
        `${m.available === false ? " · not listed on OpenRouter right now" : ""}`),
      el("span", { class: "model-notes" }, m.arabic_notes),
      ...m.warnings.map((w) => el("span", { class: "model-warn" }, `⚠ ${w}`)));
  }));
  if (!selectedModel()) { const first = box.querySelector("input"); if (first) first.checked = true; }
  onModelChange(currentDims);
}

// Settings is a page: the form keeps unsaved edits while you visit other tabs, and is refilled
// from config.json only when it has no unsaved edits and the saved config changed.
const settings = { dirty: false, filled: null };

function setSettingsDirty(dirty, message) {
  settings.dirty = dirty;
  $("#settings-save").disabled = !dirty;
  $("#settings-revert").disabled = !dirty;
  const status = $("#settings-status");
  status.classList.remove("error-text", "ok-text");
  status.textContent = message ?? (dirty ? "Unsaved changes" : "");
  document.querySelector('.nav a[data-view="settings"]').classList.toggle("dirty", dirty);
}

function keySourceText(s) {
  return s?.api_key
    ? `A key is saved (${s.api_key}). Type a new one to replace it.`
    : "No key yet. Create one at openrouter.ai/keys and paste it here; it is stored in .env (git-ignored).";
}

function fillSettings(force = false) {
  const c = state.config;
  if (!c) return;
  const stamp = JSON.stringify(c) + (state.last?.api_key ?? "");
  if (!force && stamp === settings.filled) return;
  settings.filled = stamp;
  const f = $("#settings-form");
  f.api_key.value = "";
  for (const k of ["batch_size", "provider", "base_url", "query_instruction"]) f[k].value = c.embed[k] ?? "";
  f.strip_diacritics.checked = c.embed.strip_diacritics;
  renderModelCards(c.embed.model, c.embed.dimensions);
  for (const k of ["target_chars", "max_chars", "overlap_chars"]) f[k].value = c.chunk[k];
  f.ocr.value = c.extract.ocr;
  f.lang.value = c.extract.lang ?? "";
  for (const k of ["model", "mode", "k", "max_context_chars", "reasoning", "temperature", "max_tokens"]) f[`answer_${k}`].value = c.answer[k];
  showAnswerPrice();
  $("#key-source").textContent = keySourceText(state.last);
  setSettingsDirty(false);
}

async function saveSettings(event) {
  event.preventDefault();
  const f = event.target;
  const cfg = {
    extract: { ocr: f.ocr.value, lang: f.lang.value.trim() || null },
    chunk: { target_chars: +f.target_chars.value, max_chars: +f.max_chars.value, overlap_chars: +f.overlap_chars.value },
    embed: {
      model: selectedModel()?.id ?? state.config.embed.model, dimensions: +f.dimensions.value, batch_size: +f.batch_size.value,
      provider: f.provider.value.trim() || null, base_url: f.base_url.value.trim(),
      query_instruction: f.query_instruction.value.trim() || null,
      strip_diacritics: f.strip_diacritics.checked,
    },
    answer: {
      model: f.answer_model.value.trim(), mode: f.answer_mode.value, k: +f.answer_k.value,
      max_context_chars: +f.answer_max_context_chars.value, reasoning: f.answer_reasoning.value,
      temperature: +f.answer_temperature.value, max_tokens: +f.answer_max_tokens.value,
    },
  };
  const status = $("#settings-status");
  $("#settings-save").disabled = true;
  status.textContent = "Saving…";
  try {
    await api("POST", "/api/config", cfg);
    if (f.api_key.value.trim()) await api("POST", "/api/key", { key: f.api_key.value.trim() });
    f.api_key.value = "";
    settings.dirty = false;
    await refresh();
    fillSettings(true);
    setSettingsDirty(false, "Saved ✓");
    status.classList.add("ok-text");
  } catch (e) {
    $("#settings-save").disabled = false;
    status.classList.add("error-text");
    status.textContent = e.message;
  }
}

let answerPriceTimer = null;
function showAnswerPrice() {
  clearTimeout(answerPriceTimer);
  answerPriceTimer = setTimeout(async () => {
    const id = $("#settings-form").answer_model.value.trim();
    const out = $("#answer-price");
    if (!id) { out.textContent = ""; return; }
    out.textContent = "Looking up the price…";
    try {
      const m = await api("GET", `/api/answer-model?id=${encodeURIComponent(id)}`);
      const list = $("#answer-models");
      if (!list.children.length) list.replaceChildren(...m.suggestions.map((s) => el("option", { value: s.id }, s.note)));
      if ($("#settings-form").answer_model.value.trim() !== id) return;
      out.textContent = m.found
        ? `${m.name}: $${+m.input_usd_per_m.toFixed(4)} in / $${+m.output_usd_per_m.toFixed(4)} out per 1M tokens · ${m.context_tokens.toLocaleString()}-token context (live).`
        : m.error ? `Price unavailable (${m.error}).` : "Not in OpenRouter's catalog: check the model id.";
    } catch (e) {
      out.textContent = e.message;
    }
  }, 300);
}

async function clearKey() {
  const ok = await confirmDialog("Remove the saved API key?", "The key is deleted from .env. A key set as an environment variable is not affected.", "Remove");
  if (!ok) return;
  await api("POST", "/api/key", { key: null });
  await refresh();
  $("#key-source").textContent = state.last?.api_key ? "A key is still set in the environment." : "No key saved.";
}

// ---------------------------------------------------------------- appearance (light / dark / system)

const schemeMeta = document.querySelector('meta[name="color-scheme"]');
const systemDark = matchMedia("(prefers-color-scheme: dark)");

// Browser toolbar color on phones: each theme-color meta follows the system scheme, unless a scheme is pinned.
const themeColors = [...document.querySelectorAll('meta[name="theme-color"]')].map((m) => ({ m, own: m.content }));
const THEME_BG = { light: themeColors[0]?.own, dark: themeColors[1]?.own };

function applyTheme(value) {
  schemeMeta.content = value;
  for (const { m, own } of themeColors) m.content = THEME_BG[value] ?? own;
  for (const r of document.querySelectorAll("#theme-choice input")) r.checked = r.value === value;
}

function setTheme(value) {
  applyTheme(value);
  try {
    if (value === "light dark") localStorage.removeItem("color-scheme");
    else localStorage.setItem("color-scheme", value);
  } catch { /* storage blocked: the theme still applies to this page */ }
}

function showSystemScheme() {
  $("#theme-system").textContent = `(currently ${systemDark.matches ? "dark" : "light"})`;
}

// ---------------------------------------------------------------- views (hash routing)

const VIEWS = { embedding: "Embedding", search: "Search", ask: "Ask", settings: "Settings" };

// #embedding, #search, #ask, #settings pick a view; any other #id shows the view that contains it.
function route(moveFocus) {
  const hash = decodeURIComponent(location.hash.slice(1));
  let view = hash in VIEWS ? hash : null;
  const target = view || !hash ? null : document.getElementById(hash);
  view ??= target?.closest(".view")?.id.replace(/^view-/, "") ?? "ask"; // the default page
  for (const name of Object.keys(VIEWS)) $(`#view-${name}`).hidden = name !== view;
  for (const a of document.querySelectorAll(".nav a")) {
    if (a.dataset.view === view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  document.title = `${VIEWS[view]} · pdf-rag`;
  $("#bar-title").textContent = $(`#${view}-title`).textContent;
  if (view === "settings") fillSettings();
  const section = target?.closest(".settings-form > .card");
  if (section) showSettingsSection(section.id);
  if (target) target.scrollIntoView({ block: "start" });
  else if (moveFocus) {
    window.scrollTo({ top: 0 });
    $(`#${view}-title`).focus({ preventScroll: true });
  }
}

// Phones show one settings section at a time (the chips pick it); wide screens show them all.
function showSettingsSection(id) {
  for (const card of document.querySelectorAll(".settings-form > .card")) card.classList.toggle("active", card.id === id);
  for (const a of document.querySelectorAll(".settings-nav a")) {
    const current = a.hash === `#${id}`;
    a.classList.toggle("active", current);
    if (current && !wideLayout.matches) {
      a.setAttribute("aria-current", "true");
      a.scrollIntoView({ block: "nearest", inline: "center" });
    } else a.removeAttribute("aria-current");
  }
}

// ---------------------------------------------------------------- on-screen keyboard

// While the keyboard is up the tab bar gives its space to the page (CSS: .kb-open). There is no direct
// signal for the keyboard: it is open when a text field has focus and the viewport is much shorter than
// the tallest it has been at this width. Focus alone isn't enough, Android's back key hides the keyboard
// and leaves the field focused.
function watchKeyboard() {
  const vv = window.visualViewport;
  if (!vv || !matchMedia("(pointer: coarse)").matches) return;
  const tallest = new Map(); // viewport width → height without the keyboard
  const update = () => {
    const width = Math.round(window.innerWidth), height = vv.height * vv.scale;
    tallest.set(width, Math.max(tallest.get(width) ?? 0, height));
    const typing = !!document.activeElement?.matches("textarea, select, input:not([type=checkbox], [type=radio])");
    document.documentElement.classList.toggle("kb-open", typing && tallest.get(width) - height > 150);
  };
  vv.addEventListener("resize", update);
  document.addEventListener("focusin", update);
  document.addEventListener("focusout", () => setTimeout(update)); // after focus has moved
  update();
}

const closeKeyboard = () => { if (matchMedia("(pointer: coarse)").matches) document.activeElement?.blur(); };

// ---------------------------------------------------------------- viewer

const viewer = { book: null, tab: "pages", pages: [], chunks: [] };

// Wide screens show the PDF beside the text. Phones (most mobile browsers can't render a PDF in a frame)
// show the text full screen, and "Show in PDF" / "Open PDF" open the PDF in the browser's own viewer.
const wideLayout = matchMedia("(width >= 860px) and (height >= 500px)"); // same query as style.css
const pdfUrl = (id, page) => bookUrl(id, "pdf") + (page ? `#page=${page}` : "");

async function openViewer(b, page) {
  viewer.book = b;
  $("#viewer-title").textContent = b.id;
  $("#viewer-open-pdf").href = pdfUrl(b.id, page);
  $("#viewer-pdf").src = wideLayout.matches ? pdfUrl(b.id, page) : "about:blank";
  $("#viewer-list").replaceChildren(el("p", { class: "muted" }, "Loading…"));
  $("#viewer").showModal();
  [viewer.pages, viewer.chunks] = await Promise.all([api("GET", bookUrl(b.id, "pages")), api("GET", bookUrl(b.id, "chunks"))]);
  if (page && !wideLayout.matches) viewer.tab = "pages"; // no PDF beside the text: show that page's text instead
  showTab(viewer.tab);
  if (page && viewer.tab === "pages") document.getElementById(`viewer-page-${page}`)?.scrollIntoView({ block: "start" });
}

function goToPage(page) {
  const url = pdfUrl(viewer.book.id, page);
  $("#viewer-open-pdf").href = url;
  if (wideLayout.matches) $("#viewer-pdf").src = url;
  else window.open(url, "_blank", "noopener");
}

function showTab(tab) {
  viewer.tab = tab;
  $("#tab-pages").setAttribute("aria-selected", tab === "pages");
  $("#tab-chunks").setAttribute("aria-selected", tab === "chunks");
  const list = $("#viewer-list");
  list.setAttribute("aria-labelledby", tab === "pages" ? "tab-pages" : "tab-chunks");
  if (tab === "pages") {
    list.replaceChildren(...viewer.pages.map((p) => el("article", { class: `item${p.text ? "" : " empty-page"}`, id: `viewer-page-${p.page}` },
      el("div", { class: "item-head" },
        el("span", {}, `Page ${p.page}`),
        el("button", { type: "button", class: "link", onclick: () => goToPage(p.page) }, "Show in PDF")),
      el("p", { class: "item-text", dir: "auto" }, p.text || "(no text on this page: a scan or a drawing)"))));
  } else {
    list.replaceChildren(...(viewer.chunks.length ? viewer.chunks.map((c) => el("article", { class: "item" },
      el("div", { class: "item-head" },
        el("span", {}, `#${c.ord} · page${c.page_start === c.page_end ? ` ${c.page_start}` : `s ${c.page_start}–${c.page_end}`} · ${c.text.length} chars${c.heading ? ` · ${c.heading}` : ""}`),
        el("button", { type: "button", class: "link", onclick: () => goToPage(c.page_start) }, "Show in PDF")),
      el("p", { class: "item-text", dir: "auto" }, c.text))) : [el("p", { class: "muted" }, "No chunks yet: run Process.")]));
  }
  list.scrollTop = 0;
}

// ---------------------------------------------------------------- search

async function loadSearchBooks() {
  const data = await api("GET", "/api/search/books");
  for (const select of [$("#search-form").book, $("#ask-form").book]) {
    const current = select.value;
    select.replaceChildren(el("option", { value: "" }, "All books"),
      ...data.books.map((b) => el("option", { value: b.id }, `${b.title} (${b.vectors}/${b.chunks} vectors)`)));
    if (data.books.some((b) => b.id === current)) select.value = current;
  }
  showFilterSummary();

  const m = data.meta;
  const meta = $("#search-meta");
  if (!m) meta.textContent = "content.db not built yet";
  else if (!m.embedding_model) meta.textContent = "content.db has no vectors yet: keyword mode only";
  else meta.textContent = `${m.embedding_model} · ${m.embedding_dims}d · normalization ${m.normalization}`
    + (m.strip_diacritics === "0" ? " · diacritics kept" : " · no diacritics");
  const prefix = $("#search-form").use_query_format;
  const fmt = data.query_format && data.query_format !== "{text}" ? data.query_format : null;
  prefix.disabled = !fmt;
  prefix.closest("label").title = fmt
    ? `Query sent as: ${fmt.replace("{text}", "<your query>")}`
    : "This model takes the query as it is (no prefix).";
}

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

const viewPageLabel = () => (wideLayout.matches ? "Show in PDF" : "View page"); // phones open the page's text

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
      const pages = r.page_start === r.page_end ? `page ${r.page_start}` : `pages ${r.page_start}–${r.page_end}`;
      return el("article", { class: "result" },
        el("div", { class: "result-head" },
          el("span", {}, el("strong", {}, `#${r.rank} `), el("bdi", {}, r.title), ` · ${pages}`,
            r.heading ? [" · ", el("bdi", {}, r.heading)] : null),
          el("span", {}, el("span", { class: "badge" }, scoreLabel(r, mode)),
            book ? el("button", { type: "button", class: "link", onclick: () => openViewer(book, r.page_start) }, viewPageLabel()) : null)),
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
  const pages = s.page_start === s.page_end ? `page ${s.page_start}` : `pages ${s.page_start}–${s.page_end}`;
  $("#sheet-title").replaceChildren(el("span", { class: "cite static" }, String(n)), el("bdi", {}, s.title), ` · ${pages}`);
  $("#sheet-body").replaceChildren(
    ...(s.heading ? [el("p", { class: "muted small", dir: "auto" }, s.heading)] : []),
    el("p", { class: "result-text", dir: "auto" }, highlighted(s.text, highlightPattern(askState.query))));
  const open = $("#sheet-open");
  open.hidden = !book;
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
        title: s ? `${s.title}, ${s.page_start === s.page_end ? `page ${s.page_start}` : `pages ${s.page_start}–${s.page_end}`}` : "unknown source",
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
      const pages = s.page_start === s.page_end ? `page ${s.page_start}` : `pages ${s.page_start}–${s.page_end}`;
      return el("details", { class: "source", id: `source-${s.n}` },
        el("summary", {},
          el("span", { class: "cite static" }, String(s.n)),
          el("bdi", {}, s.title), ` · ${pages}`, s.heading ? [" · ", el("bdi", {}, s.heading)] : null),
        el("div", { class: "source-tools" },
          el("span", { class: "badge" }, [s.semantic_rank ? `semantic #${s.semantic_rank}` : null,
            s.keyword_rank ? `keyword #${s.keyword_rank}` : null].filter(Boolean).join(" · ") || "retrieved"),
          book ? el("button", { type: "button", class: "link", onclick: () => openViewer(book, s.page_start) }, viewPageLabel()) : null),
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
        + (ev.finish_reason === "length" ? " · ⚠ cut off at the max answer tokens (Settings)" : "");
    } else if (ev.type === "error") {
      finished = true;
      info.classList.add("error-text");
      info.textContent = ev.error;
    }
  };

  try {
    const res = await fetch("/api/ask", {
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

// ---------------------------------------------------------------- wiring

function init() {
  $("#file-input").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });

  const zone = $("#drop-zone");
  for (const type of ["dragenter", "dragover"]) {
    document.addEventListener(type, (e) => { if (e.dataTransfer?.types.includes("Files")) { e.preventDefault(); zone.classList.add("over"); } });
  }
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) zone.classList.remove("over"); });
  document.addEventListener("drop", (e) => {
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    zone.classList.remove("over");
    if ($("#view-embedding").hidden) location.hash = "embedding"; // show the upload status and the new books
    uploadFiles(e.dataTransfer.files);
  });

  initBookPager();
  $("#select-all").addEventListener("change", (e) => {
    state.selected = e.target.checked ? new Set(state.books.map((b) => b.id)) : new Set();
    renderBooks(state.last);
  });

  $("#run-selected").addEventListener("click", () => run([...state.selected]));
  $("#run-all").addEventListener("click", () => run([]));
  $("#run-stop").addEventListener("click", () => api("POST", "/api/stop", {}).catch((e) => appendLog(`! ${e.message}`)));

  $("#log-clear").addEventListener("click", () => { $("#log").textContent = ""; });

  // Settings page: any edit (except the browser-only theme) marks the form dirty.
  const settingsForm = $("#settings-form");
  settingsForm.addEventListener("submit", saveSettings);
  for (const type of ["input", "change"]) {
    settingsForm.addEventListener(type, (e) => { if (e.target.name !== "theme" && !settings.dirty) setSettingsDirty(true); });
  }
  $("#settings-revert").addEventListener("click", () => fillSettings(true));
  $("#clear-key").addEventListener("click", clearKey);
  for (const a of document.querySelectorAll(".settings-nav a")) {
    a.addEventListener("click", (e) => {  // jump within the page without changing the view's URL
      e.preventDefault();
      showSettingsSection(a.hash.slice(1));
      if (wideLayout.matches) document.querySelector(a.hash).scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
    });
  }

  showSettingsSection("set-appearance");
  settingsForm.addEventListener("invalid", (e) => { // the browser can only point at a field that is showing
    const first = settingsForm.querySelector(":is(input, select):invalid");
    if (e.target === first) showSettingsSection(first.closest(".card").id);
  }, true);

  // Appearance
  applyTheme(schemeMeta.content);
  showSystemScheme();
  systemDark.addEventListener("change", showSystemScheme);
  for (const r of document.querySelectorAll("#theme-choice input")) r.addEventListener("change", () => setTheme(r.value));
  window.addEventListener("storage", (e) => { if (e.key === "color-scheme") applyTheme(e.newValue ?? "light dark"); });

  // Status list: a popover on phones, part of the sidebar on wide screens.
  const statusList = $("#status-list");
  const syncStatusLayout = () => {
    if (wideLayout.matches) statusList.removeAttribute("popover");
    else statusList.setAttribute("popover", "auto");
    for (const fold of document.querySelectorAll(".fold")) fold.open = wideLayout.matches;
  };
  syncStatusLayout();
  wideLayout.addEventListener("change", syncStatusLayout);
  const hasPopover = Object.hasOwn(HTMLElement.prototype, "popover");
  if (!hasPopover) { // old browsers: a plain show/hide toggle (CSS: .status-list.open)
    $("#status-button").addEventListener("click", () => statusList.classList.toggle("open"));
  }
  statusList.addEventListener("click", (e) => { // following a status link closes the list
    if (!e.target.closest("a")) return;
    if (hasPopover && statusList.matches(":popover-open")) statusList.hidePopover();
    statusList.classList.remove("open");
  });
  $("#viewer").addEventListener("close", () => { $("#viewer-open-pdf").removeAttribute("href"); });

  if (!("closedBy" in HTMLDialogElement.prototype)) { // Safari: tap outside to close
    const outside = (e, r) => e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog.getBoundingClientRect()); });
      dialog.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dialog.getBoundingClientRect())) dialog.close(); });
    }
  }
  watchKeyboard();

  // Views
  for (const a of document.querySelectorAll(".nav a")) { // tapping the current tab goes back to its top
    a.addEventListener("click", () => { if (a.hasAttribute("aria-current")) window.scrollTo({ top: 0 }); });
  }
  window.addEventListener("hashchange", () => route(true));
  route(false);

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
  $("#settings-form").answer_model.addEventListener("input", showAnswerPrice);

  $("#tab-pages").addEventListener("click", () => showTab("pages"));
  $("#tab-chunks").addEventListener("click", () => showTab("chunks"));
  $("#viewer").addEventListener("close", () => { $("#viewer-pdf").src = "about:blank"; });

  refresh().catch((e) => appendLog(`! cannot load state: ${e.message}`));
}

init();
