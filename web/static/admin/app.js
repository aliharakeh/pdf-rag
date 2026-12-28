// pdf-rag admin page: books, pipeline and settings. Talks to web/admin.py.
import { $, api, can, el, icon, initShell, isText, money, openViewer, send, wideLayout } from "./common.js";

const state = { books: [], selected: new Set(), config: null, logNext: 0, runId: 0, running: false, polling: null };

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
  if (s.job.running && !state.polling) startPolling(s.job.run_id, true);
}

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

  const a = s.answer;
  const shortModel = a.model.replace(/^~?[^/]+\//, "");
  const answerTitle = `Answer model: ${a.model} · ${a.mode} retrieval · ${a.k} chunks · reasoning ${a.reasoning}`;
  setStatus("#answer-chip", shortModel, answerTitle);

  setStatus("#key-chip", s.has_api_key ? "API key ✓" : "No API key",
    s.has_api_key ? "OpenRouter API key is set on the server" : "No valid OPENROUTER_API_KEY on the server", s.has_api_key ? "ok" : "warn");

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
  $("#stat-pages").textContent = s.books.length ? `${sum("page_count").toLocaleString()} pages` : "add PDFs or text to start";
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
  if (b.changed) return [isText(b) ? "New text: process again" : "PDF changed: process again", "warn"];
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
    else if (b.changed) extracted = statusCell(isText(b) ? "new text" : "PDF changed", "warn");
    else extracted = statusCell(b.pages_without_text.length ? `✓ (${b.pages_without_text.length} empty pages)` : "✓", b.pages_without_text.length ? "warn" : "ok");

    let embedded;
    if (!b.unique_chunks) embedded = statusCell("–", "none");
    else if (b.embedded >= b.unique_chunks) embedded = statusCell(`✓ ${b.embedded}/${b.unique_chunks}`, "ok");
    else embedded = statusCell(`${b.embedded}/${b.unique_chunks}`, b.embedded ? "warn" : "none");

    const count = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
    const meta = [b.page_count != null ? count(b.page_count, isText(b) ? "text" : "page") : null, b.extracted ? count(b.chunks, "chunk") : null].filter(Boolean);
    const [stateText, stateKind] = bookState(b);
    const emptyPages = b.extracted ? b.pages_without_text.length : 0;

    tbody.append(el("tr", { dataset: { book: b.id } },
      el("td", { hidden: !can("edit") }, el("label", { class: "row-check" }, check)),
      el("td", {}, el("div", { class: "book-cell" }, el("span", { class: "book-icon" }, icon(isText(b) ? "text" : "file")),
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
        !can("manage") ? null : el("button", { type: "button", class: "ghost danger", "aria-label": `Remove ${b.id}`, title: "Remove", onclick: () => removeBook(b) }, icon("trash"), el("span", { class: "narrow-only", "aria-hidden": "true" }, "Remove"))),
    ));
  }

  const keep = [...tbody.children].findIndex((tr) => tr.dataset.book === shown);
  goToBook(keep >= 0 ? keep : Math.min(bookPager.settled, s.books.length - 1), "instant");
  syncBookPager(false);

  const orphans = $("#orphans");
  orphans.hidden = !s.orphans.length;
  orphans.textContent = s.orphans.length
    ? `Output folders without a file in input/: ${s.orphans.join(", ")}. They are left out of content.db.`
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
    const upload = (overwrite) => send(`/api/upload?name=${encodeURIComponent(file.name)}&overwrite=${overwrite ? 1 : 0}`, {
      method: "PUT", headers: { "X-PDF-RAG": "1", "Content-Type": "application/pdf" }, body: file,
    });
    let res = await upload(false);
    if (res.status === 409 && can("manage")) {
      const ok = await confirmDialog("Replace book?", `"${file.name}" is already in input/. Replace it with the new file?`, "Replace");
      if (!ok) continue;
      res = await upload(true);
    }
    if (res.ok) added++;
    else status.textContent = `${file.name}: ${(await res.json().catch(() => ({}))).error || res.statusText}`;
  }
  if (added) status.textContent = `Added ${added} book(s). Select them and press Process.`;
  await refresh();
}

// Existing titles as suggestions, and a hint saying whether this title is one of them.
function openTextDialog() {
  $("#text-titles").replaceChildren(...state.books.filter(isText).map((b) => el("option", { value: b.id })));
  $("#text-error").textContent = "";
  showTitleHint();
  $("#text-dialog").showModal();
}

function showTitleHint() {
  const title = $("#text-title").value.normalize("NFC").trim().replace(/\s+/g, " ").toLowerCase();
  const book = title && state.books.find((b) => b.id.normalize("NFC").toLowerCase() === title);
  $("#text-title-hint").textContent = !book ? "Use the same title again to group texts together."
    : isText(book) ? "This title exists: the text will be added to it."
    : "A PDF already has this title: choose another one.";
}

async function submitText(event) {
  event.preventDefault();
  const f = event.target, error = $("#text-error"), submit = f.querySelector("button[type=submit]");
  error.textContent = "";
  submit.disabled = true;
  let saved;
  try {
    saved = await api("POST", "/api/texts", { title: f.title.value, text: f.text.value });
  } catch (e) {
    error.textContent = e.message;
    return;
  } finally {
    submit.disabled = false;
  }
  f.reset();
  $("#text-dialog").close();
  const status = $("#upload-status"), where = `“${saved.id}” (text ${saved.number})`;
  status.textContent = saved.added ? `Saved in ${where}.` : `This exact text is already in ${where}.`;
  await refresh();
  goToBook(state.books.findIndex((b) => b.id === saved.id), "instant");
  if (!saved.added) return;
  const started = await run([], { force: false, no_embed: false }); // cached vectors: only new text is paid for
  status.textContent += started ? " Adding it to content.db: progress is under Pipeline."
    : " Not in content.db yet: press Process all once the pipeline is free.";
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

async function run(books, options = { force: $("#opt-force").checked, no_embed: $("#opt-no-embed").checked }) {
  const body = { books, ...options };
  try {
    const { run_id } = await api("POST", "/api/run", body);
    startPolling(run_id, false);
    return true;
  } catch (e) {
    appendLog(`! ${e.message}`);
    return false;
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

function fillSettings(force = false) {
  const c = state.config;
  if (!c) return;
  const stamp = JSON.stringify(c);
  if (!force && stamp === settings.filled) return;
  settings.filled = stamp;
  const f = $("#settings-form");
  for (const k of ["target_chars", "max_chars", "overlap_chars"]) f[k].value = c.chunk[k];
  f.ocr.value = c.extract.ocr;
  f.lang.value = c.extract.lang ?? "";
  setSettingsDirty(false);
}

async function saveSettings(event) {
  event.preventDefault();
  const f = event.target;
  const cfg = {
    extract: { ocr: f.ocr.value, lang: f.lang.value.trim() || null },
    chunk: { target_chars: +f.target_chars.value, max_chars: +f.max_chars.value, overlap_chars: +f.overlap_chars.value },
  };
  const status = $("#settings-status");
  $("#settings-save").disabled = true;
  status.textContent = "Saving…";
  try {
    await api("POST", "/api/config", cfg);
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

// ---------------------------------------------------------------- wiring

function init() {
  for (const node of document.querySelectorAll("[data-needs]")) node.hidden = !can(node.dataset.needs);
  $("#read-only").hidden = can("edit");
  if (!can("manage")) for (const input of $("#settings-form").querySelectorAll("#set-chunking input, #set-extraction :is(input, select)")) input.disabled = true;

  $("#file-input").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });

  $("#add-text").addEventListener("click", openTextDialog);
  $("#text-title").addEventListener("input", showTitleHint);
  $("#text-form").addEventListener("submit", submitText);
  $("#text-cancel").addEventListener("click", () => $("#text-dialog").close());

  const zone = $("#drop-zone");
  for (const type of ["dragenter", "dragover"]) {
    document.addEventListener(type, (e) => { if (e.dataTransfer?.types.includes("Files")) { e.preventDefault(); zone.classList.add("over"); } });
  }
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) zone.classList.remove("over"); });
  document.addEventListener("drop", (e) => {
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    if (!can("edit")) return;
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
  initShell({ embedding: "Embedding", settings: "Settings" }, "embedding", (view, target) => {
    if (view === "settings") fillSettings();
    const section = target?.closest(".settings-form > .card");
    if (section) showSettingsSection(section.id);
  });

  refresh().catch((e) => appendLog(`! cannot load state: ${e.message}`));
}

init();
