// All text from the server is placed with textContent or as text nodes, never
// parsed as markup: it comes from uploaded PDFs and a language model.
"use strict";

const byId = (id) => document.getElementById(id);
const selected = new Set();
const files = new Map();  // document id -> {name, title, pages, status}
let timer;
let shown = "";  // what the document list was last built from
let confirming = null;  // the document whose delete button was clicked once
let context = null;  // the earlier question being followed up: {id, documents}

function element(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, options);
  node.append(...children);
  return node;
}

async function detail(response) {
  try {
    const body = await response.json();
    return typeof body.detail === "string" ? body.detail : "the request was not accepted";
  } catch {
    return `the server answered ${response.status}`;
  }
}

const dateTime = (iso) => new Date(iso).toLocaleString([],
  { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

// ---- documents ----

const ACTIVE = ["queued", "parsing", "parsed", "indexing"];
const LABELS = { queued: "Waiting", parsing: "Reading pages", parsed: "Waiting to be indexed",
  indexing: "Indexing", ready: "Ready", failed: "Failed" };

function size(bytes) {
  return bytes < 1048576 ? `${Math.max(1, Math.round(bytes / 1024))} KB`
    : `${(bytes / 1048576).toFixed(1)} MB`;
}

function updateWorkspace() {
  const ready = [...files].filter(([, file]) => file.status === "ready");
  const chosen = ready.filter(([id]) => selected.has(id));
  const active = chosen.length ? chosen : ready;
  let title = "All documents";
  if (active.length === 1) title = active[0][1].title || active[0][1].name;
  else if (chosen.length) title = "Selected documents";
  byId("workspace-title").textContent = title;
  byId("active-count").textContent = `${active.length} document${active.length === 1 ? "" : "s"} active`;
}

function documentRow(doc) {
  const box = element("input", { type: "checkbox", checked: selected.has(doc.document_id),
    disabled: doc.status !== "ready" });
  const meta = [doc.pages ? `${doc.pages} pages` : "", doc.size_bytes ? size(doc.size_bytes) : ""];

  let status = LABELS[doc.status] || doc.status;
  if (doc.status === "ready" && doc.pages) status += ` · ${doc.pages}p`;
  if (doc.status === "parsing" && doc.pages_total) status += `: ${doc.pages_done} of ${doc.pages_total}`;
  if (doc.error) status += `: ${doc.error}`;
  if (doc.warning) status += ` (${doc.warning})`;

  const armed = confirming === doc.document_id;
  const remove = element("button", { type: "button", className: armed ? "delete armed" : "delete",
    textContent: armed ? "Confirm delete" : "Delete",
    disabled: ["parsing", "indexing"].includes(doc.status) });
  remove.setAttribute("aria-label", `Delete ${doc.name}`);
  remove.addEventListener("click", async () => {
    if (confirming !== doc.document_id) {  // a second click confirms
      confirming = doc.document_id;
      refresh();
      return;
    }
    confirming = null;
    const response = await fetch(`/documents/${doc.document_id}`, { method: "DELETE" });
    if (!response.ok) say(await detail(response), true);
    selected.delete(doc.document_id);
    await refresh();
    loadHistory();
    showContext();
  });

  const row = element("li", { className: selected.has(doc.document_id) ? "selected" : "" },
    element("label", {}, box, element("span", { className: "pdf-icon", textContent: "PDF" }),
      element("span", {},
        element("span", { className: "doc-name", textContent: doc.name }),
        element("span", { className: "doc-meta", textContent: meta.filter(Boolean).join(" • ") }))),
    element("span", { className: doc.status === "failed" ? "badge failed" : "badge", textContent: status }),
    remove);
  box.addEventListener("change", () => {
    if (box.checked) selected.add(doc.document_id);
    else selected.delete(doc.document_id);
    row.classList.toggle("selected", box.checked);
    updateWorkspace();
  });
  if (doc.status === "parsing" && doc.pages_total) {
    row.append(element("progress", { max: doc.pages_total, value: doc.pages_done }));
  }
  return row;
}

async function refresh() {
  clearTimeout(timer);
  let delay = 10000;
  try {
    const documents = await (await fetch("/documents")).json();
    files.clear();
    for (const d of documents) {
      files.set(d.document_id, { name: d.name, title: d.title, pages: d.pages, status: d.status });
    }
    // Rebuild only on change: replacing the rows would drop keyboard focus and clicks.
    const state = JSON.stringify([documents, confirming]);
    if (state !== shown) {
      shown = state;
      byId("documents").replaceChildren(...documents.map(documentRow));
      byId("documents-heading").textContent = `Documents (${documents.length})`;
      updateWorkspace();
      showContext();
    }
    if (documents.some((d) => ACTIVE.includes(d.status))) delay = 1500;
    // Not awaited: a slow status check must not delay the next list refresh.
    fetch("/health").then((r) => r.json()).then(showHealth, () => showHealth(null));
  } catch {
    showHealth(null);
  }
  timer = setTimeout(refresh, delay);
}

function showHealth(health) {
  const line = byId("health");
  line.className = health?.model_server ? "" : "bad";
  if (!health) {
    line.textContent = "The server cannot be reached.";
    return;
  }
  line.textContent = health.model_server
    ? `Local Engine${health.model_version ? ` • Ollama v${health.model_version}` : ""}`
    : "Ollama is not running, so questions cannot be answered.";
  byId("storage").textContent = health.storage;
  byId("database").textContent = `SQLite (WAL) · ${health.vector_store}`;
  byId("engine").textContent = `${health.model_server ? "Online" : "Offline"} (${health.device})`;
}

function say(text, bad = false) {
  byId("upload-message").textContent = text;
  byId("upload-message").className = bad ? "bad" : "";
}

async function upload(file) {
  if (!file) return;
  say(`Uploading ${file.name}…`);
  const body = new FormData();
  body.append("file", file);
  try {
    const response = await fetch("/documents", { method: "POST", body });
    if (!response.ok) say(`Not added: ${await detail(response)}`, true);
    else say(response.status === 200 ? "That file has already been added."
      : "Thank you! Your PDF is being processed.");
  } catch {
    say("Not added: the server cannot be reached.", true);
  }
  byId("file").value = "";
  refresh();
}

byId("file").addEventListener("change", (event) => upload(event.target.files[0]));
byId("attach").addEventListener("click", () => byId("file").click());
for (const type of ["dragover", "dragleave", "drop"]) {
  byId("drop").addEventListener(type, (event) => {
    event.preventDefault();
    byId("drop").classList.toggle("over", type === "dragover");
    if (type === "drop") upload(event.dataTransfer.files[0]);
  });
}

// ---- cited pages ----

let current = null;  // {source, terms} being viewed
let zoom = 100;

const pageNumber = (source) => source.printed_page ?? source.page;
const isAvailable = (id) => files.get(id)?.status === "ready";
const GONE = "This PDF is no longer available. Please add it again to view the page.";

function renderPage() {
  const image = byId("viewer-image");
  const { source, terms } = current;
  const base = `/documents/${encodeURIComponent(source.document_id)}`;
  const marks = byId("highlight").getAttribute("aria-pressed") === "true" ? terms : [];
  const query = new URLSearchParams(marks.map((term) => ["mark", term])).toString();
  const url = `${base}/pages/${Number(source.page)}.png` + (query ? `?${query}` : "");
  byId("viewer-message").hidden = false;
  byId("viewer-message").textContent = "Loading…";
  image.hidden = false;
  image.onload = () => { byId("viewer-message").hidden = true; };
  image.onerror = () => {
    image.hidden = true;
    byId("viewer-full").hidden = true;
    byId("viewer-message").textContent = isAvailable(source.document_id)
      ? "This page image is not available." : GONE;
  };
  image.alt = `Page ${pageNumber(source)} of the cited document`;
  image.src = url;
  byId("viewer-full").href = `${base}/file#page=${Number(source.page)}`;
  byId("viewer-full").hidden = false;
}

function showPage(source, terms) {
  current = { source, terms };
  const file = files.get(source.document_id);
  const total = file?.pages ? ` of ${file.pages}` : "";
  byId("viewer").hidden = false;
  byId("viewer-title").textContent = `Page ${pageNumber(source)} · PDF page ${source.page}${total}`;
  byId("viewer-source").textContent = `Source: ${file?.name ?? "document"} · Page ${pageNumber(source)}`;
  renderPage();
}

function setZoom(value) {
  zoom = Math.min(300, Math.max(50, value));
  byId("zoom-level").textContent = `${zoom}%`;
  byId("viewer-image").style.width = `${zoom}%`;
}

byId("viewer-close").addEventListener("click", () => { byId("viewer").hidden = true; });
byId("zoom-in").addEventListener("click", () => setZoom(zoom + 25));
byId("zoom-out").addEventListener("click", () => setZoom(zoom - 25));
byId("highlight").addEventListener("click", (event) => {
  const button = event.currentTarget;
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  if (current) renderPage();
});

// ---- answers ----

const CITATION = /\s*\[\s*([EF]\d+(?:\s*,\s*[EF]\d+)*)\s*\]/g;
const FIGURE = /\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+\.\d+|\d{3,}/g;

// The figures to mark on a cited page: those in the sentences and table rows that cite it.
function termsFor(source, sentences) {
  const texts = sentences.filter((s) => s.labels.includes(source.label))
    .map((s) => s.text.replace(CITATION, ""));
  texts.push(...source.figures.map(([, value]) => value));
  const found = texts.flatMap((text) => text.match(FIGURE) ?? []).filter((n) => !/^20\d\d$/.test(n));
  return [...new Set(found)].slice(0, 6);
}

function reference(source, sentences) {
  const button = element("button", { type: "button", className: "ref",
    textContent: `p. ${pageNumber(source)}`, title: files.get(source.document_id)?.name ?? "" });
  button.addEventListener("click", () => showPage(source, termsFor(source, sentences)));
  return button;
}

// Replace each [E1] marker in a sentence with a button for that page.
function cited(text, sources, sentences) {
  const paragraph = element("p", { className: "sentence" });
  let last = 0;
  for (const match of text.matchAll(CITATION)) {
    paragraph.append(text.slice(last, match.index), " ");
    for (const label of match[1].split(",")) {
      const source = sources.get(label.trim());
      if (source) paragraph.append(reference(source, sentences));
    }
    last = match.index + match[0].length;
  }
  paragraph.append(text.slice(last));
  return paragraph;
}

function evidenceTable(sources, sentences) {
  const body = element("tbody");
  const seen = new Set();
  for (const source of sources.values()) {
    for (const [label, value] of source.figures) {
      const key = `${source.page}|${label}|${value}`;
      if (seen.has(key)) continue;
      seen.add(key);
      body.append(element("tr", {}, element("th", { textContent: label }),
        element("td", { textContent: value }), element("td", {}, reference(source, sentences))));
    }
  }
  if (!seen.size) return null;
  body.append(element("tr", {}, element("th", { textContent: "Verification" }),
    element("td", { colSpan: 2 }, element("span", { className: "checked",
      textContent: "Citations and figures found in the source" }))));
  return element("div", { className: "evidence" },
    element("h3", { textContent: "Retrieved financial evidence" }), element("table", {}, body));
}

function personIcon() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon avatar");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0");
  svg.append(path);
  return svg;
}

// A question bubble and an empty answer card, added to the conversation.
function exchange(question, when, heading) {
  byId("welcome")?.remove();
  const title = element("span", { textContent: heading });
  const body = element("div", { className: "answer-body" });
  const answer = element("article", { className: "answer" },
    element("div", { className: "answer-title" },
      element("img", { src: "/static/logo.png", alt: "" }), title),
    body);
  byId("messages").append(element("div", { className: "question-row" },
    element("div", { className: "question" }, question, element("time", { textContent: when })),
    personIcon()), answer);
  return { answer, title, body };
}

// The finished answer, whether it has just arrived or comes from history.
function render({ title, body }, result) {
  const sources = new Map(result.sources.map((s) => [s.label, s]));
  body.replaceChildren();
  if (result.abstained) {
    title.textContent = "Sorry, I couldn't find that";
    body.append(element("p", { className: "note",
      textContent: `I'm sorry, I couldn't answer that: ${result.message}.` }));
    if (result.sources.length) {
      body.append(element("div", { className: "closest" },
        element("span", { textContent: "These pages may help:" }),
        ...result.sources.map((s) => reference(s, []))));
    }
    return;
  }
  title.textContent = "Here's what I found";
  for (const sentence of result.sentences) {
    body.append(cited(sentence.text, sources, result.sentences));
  }
  const table = evidenceTable(sources, result.sentences);
  if (table) body.append(table);
}

async function* serverEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const name = /^event: (.*)$/m.exec(block);
      const data = /^data: (.*)$/m.exec(block);
      if (name && data) yield [name[1], JSON.parse(data[1])];
    }
  }
}

async function ask(question) {
  const time = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const card = exchange(question, time, "One moment, I'm checking the pages…");
  card.answer.scrollIntoView({ block: "end" });
  const result = { sentences: [], sources: [], abstained: false, message: "" };
  const fail = (title, message) => {
    card.title.textContent = title;
    card.body.append(element("p", { className: "error", textContent: message }));
  };
  const request = { question, document_ids: selected.size ? [...selected] : null };
  if (context) {
    request.document_ids = context.documents.map((d) => d.document_id);
    request.history_id = context.id;
  }
  try {
    const response = await fetch("/chat", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(request) });
    if (!response.ok) throw new Error(await detail(response));
    for await (const [name, data] of serverEvents(response)) {
      if (name === "abstain") Object.assign(result, { abstained: true, message: data.message });
      if (name === "sentence") result.sentences.push(data);
      if (name === "sources") {
        result.sources = data;
        render(card, result);
        if (!result.abstained && data.length) showPage(data[0], termsFor(data[0], result.sentences));
      }
      if (name === "saved") loadHistory();
      if (name === "unavailable") fail("That PDF isn't here any more", data.message);
      if (name === "error") fail("Sorry, something went wrong", `I'm sorry: ${data.message}.`);
    }
  } catch (error) {
    fail("Sorry, something went wrong", `I'm sorry, I couldn't answer: ${error.message}`);
  }
  card.answer.scrollIntoView({ block: "nearest" });
}

byId("ask").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("question");
  const button = event.target.querySelector(".send");
  const question = input.value.trim();
  if (!question || button.disabled) return;
  input.value = "";
  button.disabled = true;
  await ask(question);
  button.disabled = false;
  input.focus();
});

// ---- history ----

// Says which PDFs a follow-up will use, or that they have gone.
function showContext() {
  const bar = byId("context");
  bar.hidden = !context;
  if (!context) return;
  const names = context.documents.map((d) => d.name).join(", ");
  const missing = context.documents.filter((d) => !isAvailable(d.document_id));
  byId("context-text").textContent = missing.length
    ? `${missing.map((d) => d.name).join(", ")} is no longer available. Please add it again to get your answers.`
    : `Follow-up questions will use: ${names}`;
  bar.classList.toggle("bad", missing.length > 0);
}

async function openEntry(id) {
  const response = await fetch(`/history/${id}`);
  if (!response.ok) return loadHistory();
  const entry = await response.json();
  byId("messages").replaceChildren();
  const card = exchange(entry.question, dateTime(entry.asked_at), "");
  render(card, entry);
  context = { id: entry.id, documents: entry.documents };
  showContext();
  if (!entry.abstained && entry.sources.length) {
    showPage(entry.sources[0], termsFor(entry.sources[0], entry.sentences));
  }
}

function historyRow(entry) {
  const names = entry.documents.map((d) => d.available ? d.name : `${d.name} (deleted)`).join(", ");
  const open = element("button", { type: "button", className: "past" },
    element("span", { className: "past-question", textContent: entry.question }),
    element("span", { className: "doc-meta", textContent: names || "no document" }),
    element("span", { className: "doc-meta", textContent: dateTime(entry.asked_at) }));
  open.addEventListener("click", () => openEntry(entry.id));
  const remove = element("button", { type: "button", className: "delete", textContent: "×" });
  remove.setAttribute("aria-label", `Remove from history: ${entry.question}`);
  remove.addEventListener("click", async () => {
    await fetch(`/history/${entry.id}`, { method: "DELETE" });
    if (context?.id === entry.id) newChat();
    loadHistory();
  });
  return element("li", {}, open, remove);
}

async function loadHistory() {
  try {
    const entries = await (await fetch("/history")).json();
    byId("history").replaceChildren(...entries.map(historyRow));
    byId("history-empty").hidden = entries.length > 0;
  } catch {
    // The health line already says the server cannot be reached.
  }
}

function newChat() {
  context = null;
  showContext();
  byId("messages").replaceChildren(element("p", { id: "welcome",
    textContent: "Hello! Ask me anything about your documents. Please check the cited page before relying on a number." }));
}

byId("new-chat").addEventListener("click", newChat);

newChat();
refresh().then(loadHistory);
