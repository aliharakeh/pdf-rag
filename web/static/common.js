// Shared by app.js and admin.js: API calls, DOM helpers, hash routing, book viewer.
export const $ = (sel) => document.querySelector(sel);

// ---------------------------------------------------------------- API

// Where this page is mounted: "/pdf-rag" behind the login's path, or "" at the root.
const meta = (name) => document.querySelector(`meta[name="${name}"]`)?.content;
const base = (meta("app-base") || "/").replace(/\/+$/, "");
export const appUrl = (path) => base + "/" + path.replace(/^\/+/, "");

// Behind a login: who is signed in, and whether they are an admin. Without a login everybody is.
// This only decides what the page offers; the server checks every request.
const user = meta("app-user");
export const isAdmin = !user || meta("app-admin") === "1";
const signOut = meta("app-sign-out");

// Like fetch, for this app's API. A 401 means the login has expired: loading the page again leads to it.
export async function send(path, init) {
  const res = await fetch(appUrl(path), init);
  if (res.status === 401 && user) location.reload();
  return res;
}

export async function api(method, path, body) {
  const init = { method, headers: { "X-PDF-RAG": "1" } };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await send(path, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
  return data;
}

// Readers see a book as it is in content.db, the admin views as it is on disk (it may not be in content.db yet).
const bookUrl = (id, what) => `/api/${viewer.admin ? "admin/" : ""}books/${encodeURIComponent(id)}/${what}`;

// ---------------------------------------------------------------- helpers

export function el(tag, props = {}, ...children) {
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
export function icon(name) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

export const isText = (b) => b?.kind === "text"; // a title of pasted texts: its "pages" are the texts, in order

// "page 3", "pages 3–4", or "text 3".
export function pageLabel(book, r) {
  const word = isText(book) ? "text" : "page";
  return r.page_start === r.page_end ? `${word} ${r.page_start}` : `${word}s ${r.page_start}–${r.page_end}`;
}

export const money = (usd) => (usd == null ? "?" : usd === 0 ? "$0" : usd < 0.0001 ? "< $0.0001"
  : usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`);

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

export const closeKeyboard = () => { if (matchMedia("(pointer: coarse)").matches) document.activeElement?.blur(); };

// ---------------------------------------------------------------- viewer

// Opened from the admin views it also has a Chunks tab; readers see pages only.
const viewer = { admin: false, book: null, tab: "pages", pages: [], chunks: [] };

// Wide screens show the PDF beside the text. Phones (most mobile browsers can't render a PDF in a frame)
// show the text full screen, and "Show in PDF" / "Open PDF" open the PDF in the browser's own viewer.
export const wideLayout = matchMedia("(width >= 860px) and (height >= 500px)"); // same query as style.css
const pdfUrl = (id, page) => appUrl(bookUrl(id, "pdf")) + (page ? `#page=${page}` : "");

export async function openViewer(b, page, { admin = false } = {}) {
  Object.assign(viewer, { admin, book: b, tab: admin ? viewer.tab : "pages" });
  $("#viewer-title").textContent = b.id;
  $("#viewer").classList.toggle("text-only", !b.has_pdf);
  if (isAdmin) {
    $("#viewer .tabs").hidden = !admin;
    $("#tab-pages").textContent = isText(b) ? "Texts" : "Pages";
  }
  $("#viewer-list").setAttribute("role", admin ? "tabpanel" : "region");
  $("#viewer-list").setAttribute("aria-labelledby", "viewer-title"); // showTab names the tab instead
  $("#viewer-open-pdf").hidden = !b.has_pdf;
  $("#viewer-open-pdf").href = pdfUrl(b.id, page);
  $("#viewer-pdf").src = wideLayout.matches && b.has_pdf ? pdfUrl(b.id, page) : "about:blank";
  $("#viewer-list").replaceChildren(el("p", { class: "muted" }, "Loading…"));
  $("#viewer").showModal();
  [viewer.pages, viewer.chunks] = await Promise.all([api("GET", bookUrl(b.id, "pages")), admin ? api("GET", bookUrl(b.id, "chunks")) : []]);
  if (page && (!b.has_pdf || !wideLayout.matches)) viewer.tab = "pages"; // no PDF beside the text: show that page's text instead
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
  const list = $("#viewer-list"), text = isText(viewer.book);
  const showInPdf = (page) => (!viewer.book.has_pdf ? null : el("button", { type: "button", class: "link", onclick: () => goToPage(page) }, "Show in PDF"));
  if (viewer.admin) {
    $("#tab-pages").setAttribute("aria-selected", tab === "pages");
    $("#tab-chunks").setAttribute("aria-selected", tab === "chunks");
    list.setAttribute("aria-labelledby", `tab-${tab}`);
  }
  if (tab === "pages") {
    list.replaceChildren(...viewer.pages.map((p) => el("article", { class: `item${p.text ? "" : " empty-page"}`, id: `viewer-page-${p.page}` },
      el("div", { class: "item-head" },
        el("span", {}, `${text ? "Text" : "Page"} ${p.page}`), showInPdf(p.page)),
      el("p", { class: "item-text", dir: "auto" }, p.text || "(no text on this page: a scan or a drawing)"))));
  } else {
    list.replaceChildren(...(viewer.chunks.length ? viewer.chunks.map((c) => el("article", { class: "item" },
      el("div", { class: "item-head" },
        el("span", {}, `#${c.ord} · ${pageLabel(viewer.book, c)} · ${c.text.length} chars${c.heading ? ` · ${c.heading}` : ""}`), showInPdf(c.page_start)),
      el("p", { class: "item-text", dir: "auto" }, c.text))) : [el("p", { class: "muted" }, "No chunks yet: run Process.")]));
  }
  list.scrollTop = 0;
}

// ---------------------------------------------------------------- page shell

// Hash routing: #<view> picks a view; any other #id shows the view that contains it.
// onView(view, target) runs after a view is shown.
function route(views, fallback, onView, moveFocus) {
  const hash = decodeURIComponent(location.hash.slice(1));
  const target = Object.hasOwn(views, hash) || !hash ? null : document.getElementById(hash);
  let view = target?.closest(".view")?.id.replace(/^view-/, "") ?? fallback;
  if (Object.hasOwn(views, hash)) view = hash;
  for (const name of Object.keys(views)) $(`#view-${name}`).hidden = name !== view;
  for (const a of document.querySelectorAll(".nav a")) {
    if (a.dataset.view === view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  document.title = `${views[view]} · ${$(".brand").textContent.trim()}`;
  $("#bar-title").textContent = $(`#${view}-title`).textContent;
  onView?.(view, target);
  if (target) target.scrollIntoView({ block: "start" });
  else if (moveFocus) {
    window.scrollTo({ top: 0 });
    $(`#${view}-title`).focus({ preventScroll: true });
  }
}

// views: {name: title}, one <section id="view-name"> each; fallback: the default one.
export function initShell(views, fallback, onView) {
  if (user) $(".sidebar").append(el("div", { class: "account" },
    el("bdi", { title: "Signed in" }, user), signOut ? el("a", { href: signOut }, "Sign out") : null));

  const syncFolds = () => { for (const fold of document.querySelectorAll(".fold")) fold.open = wideLayout.matches; };
  syncFolds();
  wideLayout.addEventListener("change", syncFolds);

  if (!("closedBy" in HTMLDialogElement.prototype)) { // Safari: tap outside to close
    const outside = (e, r) => e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog.getBoundingClientRect()); });
      dialog.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dialog.getBoundingClientRect())) dialog.close(); });
    }
  }
  watchKeyboard();

  for (const a of document.querySelectorAll(".nav a")) { // tapping the current tab goes back to its top
    a.addEventListener("click", () => { if (a.hasAttribute("aria-current")) window.scrollTo({ top: 0 }); });
  }
  window.addEventListener("hashchange", () => route(views, fallback, onView, true));
  route(views, fallback, onView, false);

  if (isAdmin) for (const tab of ["pages", "chunks"]) $(`#tab-${tab}`).addEventListener("click", () => showTab(tab));
  $("#viewer").addEventListener("close", () => {
    $("#viewer-open-pdf").removeAttribute("href");
    $("#viewer-pdf").src = "about:blank";
  });
}
