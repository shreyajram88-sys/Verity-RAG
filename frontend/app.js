// All text from the server is placed with textContent or as text nodes, never
// parsed as markup: it comes from uploaded PDFs and a language model.
"use strict";

const byId = (id) => document.getElementById(id);
const selected = new Set();
const files = new Map();  // document id -> {name, pages, status}
let timer;
let shown = "";  // what the list was last built from
let confirming = null;  // the document whose delete button was clicked once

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
    refresh();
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
    for (const d of documents) files.set(d.document_id, { name: d.name, title: d.title, pages: d.pages, status: d.status });
    // Rebuild only on change: replacing the rows would drop keyboard focus and clicks.
    const state = JSON.stringify([documents, confirming]);
    if (state !== shown) {
      shown = state;
      byId("documents").replaceChildren(...documents.map(documentRow));
      byId("documents-heading").textContent = `Documents (${documents.length})`;
      updateWorkspace();
    }
    if (documents.some((d) => ACTIVE.includes(d.status))) delay = 1500;
    showHealth(await (await fetch("/health")).json());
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
    else say(response.status === 200 ? "That file has already been added." : "Added. Processing has started.");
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

function renderPage() {
  const image = byId("viewer-image");
  const { source, terms } = current;
  const marks = byId("highlight").getAttribute("aria-pressed") === "true" ? terms : [];
  const query = new URLSearchParams(marks.map((term) => ["mark", term])).toString();
  const url = `/documents/${encodeURIComponent(source.document_id)}/pages/${Number(source.page)}.png`
    + (query ? `?${query}` : "");
  byId("viewer-message").hidden = false;
  byId("viewer-message").textContent = "Loading…";
  image.hidden = false;
  image.onload = () => { byId("viewer-message").hidden = true; };
  image.onerror = () => {
    image.hidden = true;
    byId("viewer-message").textContent = "This page image is not available.";
  };
  image.alt = `Page ${pageNumber(source)} of the cited document`;
  image.src = url;
  byId("viewer-full").href = url;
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
    textContent: `p. ${pageNumber(source)}` });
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

async function ask(question) {
  const messages = byId("messages");
  const time = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const title = element("span", { textContent: "Searching and checking the answer…" });
  const body = element("div", { className: "answer-body" });
  const answer = element("article", { className: "answer" },
    element("div", { className: "answer-title" },
      element("img", { src: "/static/logo.png", alt: "" }), title),
    body);
  messages.append(element("div", { className: "question-row" },
    element("div", { className: "question" }, question, element("time", { textContent: time })),
    personIcon()), answer);
  answer.scrollIntoView({ block: "end" });

  const sentences = [];
  let abstained = false;
  try {
    const response = await fetch("/chat", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, document_ids: selected.size ? [...selected] : null }) });
    if (!response.ok) throw new Error(await detail(response));
    for await (const [name, data] of serverEvents(response)) {
      if (name === "abstain") {
        abstained = true;
        title.textContent = "Not found in the report";
        body.append(element("p", { className: "note", textContent: `Not answered: ${data.message}.` }));
      }
      if (name === "sentence") {
        title.textContent = "Answer";
        data.node = element("p", { className: "sentence", textContent: data.text.replace(CITATION, "") });
        sentences.push(data);
        body.append(data.node);
      }
      if (name === "sources") {
        const sources = new Map(data.map((s) => [s.label, s]));
        for (const sentence of sentences) {
          sentence.node.replaceWith(cited(sentence.text, sources, sentences));
        }
        if (abstained && data.length) {
          body.append(element("div", { className: "closest" },
            element("span", { textContent: "Closest pages:" }),
            ...data.map((s) => reference(s, sentences))));
        }
        const table = abstained ? null : evidenceTable(sources, sentences);
        if (table) body.append(table);
        if (!abstained && data.length) showPage(data[0], termsFor(data[0], sentences));
      }
      if (name === "error") {
        title.textContent = "No answer";
        body.append(element("p", { className: "error", textContent: data.message }));
      }
    }
  } catch (error) {
    title.textContent = "No answer";
    body.append(element("p", { className: "error", textContent: `No answer: ${error.message}` }));
  }
  answer.scrollIntoView({ block: "nearest" });
}

byId("ask").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("question");
  const button = event.target.querySelector(".send");
  const question = input.value.trim();
  if (!question || button.disabled) return;
  byId("welcome")?.remove();
  input.value = "";
  button.disabled = true;
  await ask(question);
  button.disabled = false;
  input.focus();
});

refresh();
