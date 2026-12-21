// All text from the server is placed with textContent, never parsed as markup:
// it comes from uploaded PDFs and a language model.
"use strict";

const byId = (id) => document.getElementById(id);
const selected = new Set();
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

function documentRow(doc) {
  const box = element("input", { type: "checkbox", checked: selected.has(doc.document_id),
    disabled: doc.status !== "ready" });
  box.addEventListener("change", () =>
    box.checked ? selected.add(doc.document_id) : selected.delete(doc.document_id));

  let status = LABELS[doc.status] || doc.status;
  if (doc.status === "parsing" && doc.pages_total) status += `: ${doc.pages_done} of ${doc.pages_total}`;
  if (doc.error) status += `: ${doc.error}`;
  if (doc.warning) status += ` (${doc.warning})`;

  const remove = element("button", { type: "button", className: "link", textContent: confirming === doc.document_id ? "Confirm delete" : "Delete",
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

  const row = element("li", {},
    element("label", {}, box, element("span", { textContent: doc.name })),
    element("div", { className: doc.status === "failed" ? "status error" : "status" },
      element("span", { textContent: status }), remove));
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
    // Rebuild only on change: replacing the rows would drop keyboard focus and clicks.
    const state = JSON.stringify([documents, confirming]);
    if (state !== shown) {
      shown = state;
      byId("documents").replaceChildren(...documents.map(documentRow));
    }
    if (documents.some((d) => ACTIVE.includes(d.status))) delay = 1500;
    const health = await (await fetch("/health")).json();
    showHealth(health.model_server ? "" : "Ollama is not running, so questions cannot be answered.");
  } catch {
    showHealth("The server cannot be reached.");
  }
  timer = setTimeout(refresh, delay);
}

function showHealth(problem) {
  byId("health").textContent = problem || "Running on this computer";
  byId("health").className = problem ? "bad" : "";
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
for (const type of ["dragover", "dragleave", "drop"]) {
  byId("drop").addEventListener(type, (event) => {
    event.preventDefault();
    byId("drop").classList.toggle("over", type === "dragover");
    if (type === "drop") upload(event.dataTransfer.files[0]);
  });
}

// ---- cited pages ----

function showPage(source) {
  const image = byId("viewer-image");
  const shown = source.printed_page ?? source.page;
  byId("viewer").hidden = false;
  byId("viewer-title").textContent = `Page ${shown} (PDF page ${source.page})`;
  byId("viewer-message").textContent = "Loading…";
  image.onload = () => { byId("viewer-message").textContent = ""; };
  image.onerror = () => { byId("viewer-message").textContent = "This page image is not available."; };
  image.alt = `Page ${shown} of the cited document`;
  image.src = `/documents/${encodeURIComponent(source.document_id)}/pages/${Number(source.page)}.png`;
  byId("viewer-full").href = image.src;
}

byId("viewer-close").addEventListener("click", () => { byId("viewer").hidden = true; });

function sourceChips(sources, heading) {
  const line = element("div", { className: "sources" }, element("span", { textContent: heading }));
  for (const source of sources) {
    const chip = element("button", { type: "button", className: "chip",
      textContent: `${source.label} · page ${source.printed_page ?? source.page}` });
    chip.addEventListener("click", () => showPage(source));
    line.append(chip);
  }
  return line;
}

// ---- questions ----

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
  const messages = byId("messages");
  const waiting = element("p", { textContent: "Searching and checking the answer…" });
  const answer = element("div", { className: "answer" }, waiting);
  messages.append(element("div", { className: "question", textContent: question }), answer);
  answer.scrollIntoView({ block: "end" });
  let abstained = false;
  try {
    const response = await fetch("/chat", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, document_ids: selected.size ? [...selected] : null }) });
    if (!response.ok) throw new Error(await detail(response));
    for await (const [name, data] of serverEvents(response)) {
      waiting.remove();
      if (name === "sentence") answer.append(element("p", { textContent: data.text }));
      if (name === "abstain") {
        abstained = true;
        answer.append(element("p", { className: "note", textContent: `Not answered: ${data.message}.` }));
      }
      if (name === "sources" && data.length) {
        answer.append(sourceChips(data, abstained ? "Closest pages:" : "Sources:"));
      }
      if (name === "error") answer.append(element("p", { className: "error", textContent: data.message }));
    }
  } catch (error) {
    waiting.remove();
    answer.append(element("p", { className: "error", textContent: `No answer: ${error.message}` }));
  }
  answer.scrollIntoView({ block: "end" });
}

byId("ask").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("question");
  const button = event.target.querySelector("button");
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
