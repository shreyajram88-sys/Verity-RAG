// All text from the server is placed with textContent or as text nodes, never
// parsed as markup: it comes from uploaded PDFs and a language model.
"use strict";

const byId = (id) => document.getElementById(id);
const onPhone = matchMedia("(max-width: 980px)");
const files = new Map();  // document id -> {name, title, pages, status}
let timer;
let shown = "";  // what the document list was last built from
let confirming = null;  // the document whose delete button was clicked once
let listed = [];  // the documents as last reported by the server
const opened = new Map();  // chat id -> chat, for every chat used since the page was loaded
let chat = freshChat();  // the one on screen

// A chat keeps its own messages, ticked PDFs, cited page and half-typed question.
function freshChat() {
  return { id: null, thread: document.createElement("div"), selected: new Set(), documents: [],
    view: null, draft: "", busy: false };
}

function element(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, options);
  node.append(...children);
  return node;
}

// A login can end elsewhere (another tab, a month passing). Reloading shows the login screen
// and clears the last person's chats from this page.
function showLogin() {
  history.replaceState(null, "", "/#log-in");  // not the sign-up form new visitors see
  location.reload();
}

async function api(url, options) {
  const response = await fetch(url, options);
  if (response.status === 401) {
    showLogin();
    return new Promise(() => {});  // nothing more happens on this page
  }
  return response;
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
  const chosen = ready.filter(([id]) => chat.selected.has(id));
  const active = chosen.length ? chosen : ready;
  let title = "All documents";
  if (active.length === 1) title = active[0][1].title || active[0][1].name;
  else if (chosen.length) title = "Selected documents";
  byId("workspace-title").textContent = title;
  byId("active-count").textContent = `${active.length} document${active.length === 1 ? "" : "s"} active`;
}

function documentRow(doc) {
  const box = element("input", { type: "checkbox", checked: chat.selected.has(doc.document_id),
    disabled: doc.status !== "ready" });
  const meta = [doc.pages ? `${doc.pages} pages` : "", doc.size_bytes ? size(doc.size_bytes) : ""];

  let status = LABELS[doc.status] || doc.status;
  if (doc.status === "ready" && doc.pages) status += ` · ${doc.pages}p`;
  if (doc.status === "parsing" && doc.pages_total) status += `: ${doc.pages_done} of ${doc.pages_total}`;
  if (doc.error) status += `: ${doc.error}`;
  if (doc.warning) status += ` (${doc.warning})`;

  if (doc.shared) meta.push("Shared");

  const armed = confirming === doc.document_id;
  const remove = element("button", { type: "button", className: armed ? "delete armed" : "delete",
    textContent: !armed ? "Delete" : doc.shared ? "Delete for everyone?" : "Confirm delete",
    hidden: !doc.can_delete,
    disabled: ["parsing", "indexing"].includes(doc.status) });
  remove.setAttribute("aria-label", `Delete ${doc.name}`);
  remove.addEventListener("click", async () => {
    if (confirming !== doc.document_id) {  // a second click confirms
      confirming = doc.document_id;
      refresh();
      return;
    }
    confirming = null;
    const response = await api(`/documents/${doc.document_id}`, { method: "DELETE" });
    if (!response.ok) say(await detail(response), true);
    for (const each of [chat, ...opened.values()]) each.selected.delete(doc.document_id);
    await refresh();
    loadHistory();
  });

  const row = element("li", { className: chat.selected.has(doc.document_id) ? "selected" : "" },
    element("label", {}, box, element("span", { className: "pdf-icon", textContent: "PDF" }),
      element("span", {},
        element("span", { className: "doc-name", textContent: doc.name, title: doc.name }),
        element("span", { className: "doc-meta", textContent: meta.filter(Boolean).join(" • ") }))),
    element("span", { className: doc.status === "failed" ? "badge failed" : "badge", textContent: status }),
    remove);
  box.addEventListener("change", () => {
    if (box.checked) chat.selected.add(doc.document_id);
    else chat.selected.delete(doc.document_id);
    row.classList.toggle("selected", box.checked);
    updateWorkspace();
    showContext();
  });
  if (doc.status === "parsing" && doc.pages_total) {
    row.append(element("progress", { max: doc.pages_total, value: doc.pages_done }));
  }
  return row;
}

// Rebuild only on change: replacing the rows would drop keyboard focus and clicks.
function showDocuments() {
  const state = JSON.stringify([listed, confirming, [...chat.selected]]);
  if (state === shown) return;
  shown = state;
  byId("documents").replaceChildren(...listed.map(documentRow));
  byId("documents-heading").textContent = `Documents (${listed.length})`;
  updateWorkspace();
  showContext();
}

async function refresh() {
  clearTimeout(timer);
  let delay = 10000;
  try {
    listed = await (await api("/documents")).json();
    files.clear();
    for (const d of listed) {
      files.set(d.document_id, { name: d.name, title: d.title, pages: d.pages, status: d.status });
    }
    showDocuments();
    if (listed.some((d) => ACTIVE.includes(d.status))) delay = 1500;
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
  if (health.ready === false) line.textContent = "Verity is still starting. You can ask now; the answer comes when it's ready.";
  else line.textContent = health.model_server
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
    const response = await api("/documents", { method: "POST", body });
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

let zoom = 100;

const pageNumber = (source) => source.printed_page ?? source.page;
const isAvailable = (id) => files.get(id)?.status === "ready";
const GONE = "This PDF is no longer available. Please add it again to view the page.";

function note(text, weak = false) {
  byId("viewer-note").hidden = !text;
  byId("viewer-note").textContent = text;
  byId("viewer-note").classList.toggle("weak", weak);
}

function describe(found, view) {
  if (!found.has_text) return note("This page is a picture, so its text can't be highlighted.", true);
  if (!found.passages.length && !found.figures) {
    return note("I couldn't find matching text on this page. Please read it to check.", true);
  }
  if (view.related) return note("Highlighted: the parts of this page related to your question.");
  if (found.close) return note("Highlighted: the text this answer came from.");
  return note("The wording here differs from the answer. Highlighted: the closest related parts.");
}

async function renderPage() {
  const view = chat.view;
  const { source, terms, claims } = view;
  const image = byId("viewer-image");
  const base = `/documents/${encodeURIComponent(source.document_id)}`;
  const page = `${base}/pages/${Number(source.page)}`;
  const on = byId("highlight").getAttribute("aria-pressed") === "true";
  const marks = on ? [...terms.map((term) => ["mark", term]), ...claims.map((claim) => ["about", claim])] : [];
  const query = new URLSearchParams(marks).toString();
  byId("viewer-message").hidden = false;
  byId("viewer-message").textContent = "Loading…";
  note("");
  image.hidden = false;
  image.alt = `Page ${pageNumber(source)} of the cited document`;
  const loaded = new Promise((resolve) => {
    image.onload = () => { byId("viewer-message").hidden = true; resolve(true); };
    image.onerror = () => {
      image.hidden = true;
      byId("viewer-full").hidden = true;
      byId("viewer-message").textContent = isAvailable(source.document_id)
        ? "This page image is not available." : GONE;
      resolve(false);
    };
  });
  image.src = `${page}.png` + (query ? `?${query}` : "");
  byId("viewer-full").href = `${base}/file#page=${Number(source.page)}`;
  byId("viewer-full").hidden = false;
  if (!marks.length) return;
  try {
    const response = await api(`${page}/evidence?${query}`);
    if (!response.ok || !(await loaded)) return;
    const found = await response.json();
    if (chat.view !== view) return;  // another page has been opened since
    describe(found, view);
    if (found.top !== null) {
      const box = document.querySelector(".viewer-body");
      box.scrollTop = found.top * image.clientHeight - 90;
    }
  } catch {
    // The page itself is still shown.
  }
}

function showPage(view) {
  chat.view = view;
  const { source } = view;
  const file = files.get(source.document_id);
  const total = file?.pages ? ` of ${file.pages}` : "";
  byId("viewer").hidden = false;
  byId("viewer-title").textContent = `Page ${pageNumber(source)} · PDF page ${source.page}${total}`;
  byId("viewer-source").textContent = `Source: ${file?.name ?? "document"} · Page ${pageNumber(source)}`;
  renderPage();
}

function clearViewer() {
  note("");
  byId("viewer-image").hidden = true;
  byId("viewer-full").hidden = true;
  byId("viewer-title").textContent = "No page open";
  byId("viewer-source").textContent = "";
  byId("viewer-message").hidden = false;
  byId("viewer-message").textContent = "Click a page reference in an answer to see it here.";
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
  if (chat.view) renderPage();
});

// ---- answers ----

const CITATION = /\s*\[\s*([EF]\d+(?:\s*,\s*[EF]\d+)*)\s*\]/g;
const FIGURE = /\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+\.\d+|\d{3,}/g;

// What to show for a source: the page, and what to highlight on it. That is the sentences
// citing it with their figures or, when nothing was answered, whatever relates to the question.
function viewOf(source, result) {
  const citing = result.sentences.filter((s) => s.labels.includes(source.label))
    .map((s) => s.text.replace(CITATION, ""));
  const texts = [...citing, ...source.figures.map(([, value]) => value)];
  const found = texts.flatMap((text) => text.match(FIGURE) ?? []).filter((n) => !/^20\d\d$/.test(n));
  return { source, terms: [...new Set(found)].slice(0, 6), related: result.abstained,
    claims: (citing.length ? citing : [result.question]).slice(0, 6).map((text) => text.slice(0, 600)) };
}

function reference(source, result) {
  const button = element("button", { type: "button", className: "ref",
    textContent: `p. ${pageNumber(source)}`, title: files.get(source.document_id)?.name ?? "" });
  button.addEventListener("click", () => {
    showPage(viewOf(source, result));
    if (onPhone.matches) byId("viewer").scrollIntoView();  // it is below the chat there
  });
  return button;
}

// Replace each [E1] marker in a sentence with a button for that page.
function cited(text, sources, result) {
  const paragraph = element("p", { className: "sentence" });
  let last = 0;
  for (const match of text.matchAll(CITATION)) {
    paragraph.append(text.slice(last, match.index), " ");
    for (const label of match[1].split(",")) {
      const source = sources.get(label.trim());
      if (source) paragraph.append(reference(source, result));
    }
    last = match.index + match[0].length;
  }
  paragraph.append(text.slice(last));
  return paragraph;
}

function evidenceTable(sources, result) {
  const body = element("tbody");
  const seen = new Set();
  for (const source of sources.values()) {
    for (const [label, value] of source.figures) {
      const key = `${source.page}|${label}|${value}`;
      if (seen.has(key)) continue;
      seen.add(key);
      body.append(element("tr", {}, element("th", { textContent: label }),
        element("td", { textContent: value }), element("td", {}, reference(source, result))));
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

// A question bubble and an empty answer card, added to a chat.
function exchange(home, question, when, heading) {
  home.thread.querySelector(".welcome")?.remove();
  const title = element("span", { textContent: heading });
  const body = element("div", { className: "answer-body" });
  const answer = element("article", { className: "answer" },
    element("div", { className: "answer-title" },
      element("img", { src: "/static/logo.png", alt: "" }), title),
    body);
  home.thread.append(element("div", { className: "question-row" },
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
        ...result.sources.map((s) => reference(s, result))));
    }
    return;
  }
  title.textContent = "Here's what I found";
  for (const sentence of result.sentences) {
    body.append(cited(sentence.text, sources, result));
  }
  const table = evidenceTable(sources, result);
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
  const home = chat;  // the answer belongs here even if another chat is opened meanwhile
  const time = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const card = exchange(home, question, time, "One moment, I'm checking the pages…");
  const reveal = (block) => { if (home === chat) card.answer.scrollIntoView({ block }); };
  reveal("end");
  const result = { question, sentences: [], sources: [], abstained: false, message: "" };
  const fail = (title, message) => {
    card.title.textContent = title;
    card.body.append(element("p", { className: "error", textContent: message }));
  };
  const request = { question, chat_id: home.id,
    document_ids: home.selected.size ? [...home.selected] : null };
  try {
    const response = await api("/chat", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(request) });
    if (!response.ok) throw new Error(await detail(response));
    for await (const [name, data] of serverEvents(response)) {
      if (name === "starting") card.title.textContent = "Verity is still starting. Your answer will appear here by itself…";
      if (name === "abstain") Object.assign(result, { abstained: true, message: data.message });
      if (name === "sentence") result.sentences.push(data);
      if (name === "sources") {
        result.sources = data;
        render(card, result);
        if (!result.abstained && data.length) {
          const view = viewOf(data[0], result);
          if (home === chat) showPage(view);
          else home.view = view;
        }
      }
      if (name === "saved") {
        home.id = data.chat_id;
        opened.set(home.id, home);
        loadHistory();
      }
      if (name === "unavailable") fail("That PDF isn't here any more", data.message);
      if (name === "error") fail("Sorry, something went wrong", `I'm sorry: ${data.message}.`);
    }
  } catch (error) {
    fail("Sorry, something went wrong", `I'm sorry, I couldn't answer: ${error.message}`);
  }
  reveal("nearest");
}

const sendButton = () => byId("ask").querySelector(".send");

byId("ask").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("question");
  const question = input.value.trim();
  const home = chat;
  if (!question || home.busy) return;
  input.value = "";
  home.busy = true;
  sendButton().disabled = true;
  await ask(question);
  home.busy = false;
  if (home === chat) {
    sendButton().disabled = false;
    input.focus();
  }
});

// ---- chats ----

// Says which PDFs the next question will use, or that they have gone.
function showContext() {
  const ticked = [...chat.selected].map((id) => files.get(id)?.name).filter(Boolean);
  const missing = chat.documents.filter((d) => !isAvailable(d.document_id));
  const gone = !ticked.length && missing.length > 0 && missing.length === chat.documents.length;
  const names = (list) => list.map((d) => d.name).join(", ");
  let text = "";
  if (gone) text = `${names(missing)} is no longer available. Please add it again to get your answers.`;
  else if (ticked.length) text = `This chat uses only: ${ticked.join(", ")}`;
  else if (chat.documents.length) {
    text = `This chat is about: ${names(chat.documents.filter((d) => isAvailable(d.document_id)))}`;
  }
  byId("context").hidden = !text;
  byId("context-text").textContent = text;
  byId("context").classList.toggle("bad", gone);
}

// Put a chat on screen, exactly as it was left.
function switchTo(next) {
  openMenu(false);
  chat.draft = byId("question").value;
  chat = next;
  byId("question").value = chat.draft;
  sendButton().disabled = chat.busy;
  byId("messages").replaceChildren(chat.thread);
  byId("messages").scrollTop = byId("messages").scrollHeight;
  shown = "";  // the ticks on screen are the other chat's
  showDocuments();
  showContext();
  if (chat.view) showPage(chat.view);
  else clearViewer();
  markOpenChat();
}

function markOpenChat() {
  for (const row of byId("history").children) {
    row.classList.toggle("open", Number(row.dataset.chat) === chat.id);
  }
}

async function openChat(id) {
  if (!opened.has(id)) {
    const response = await api(`/chats/${id}`);
    if (!response.ok) return loadHistory();
    const saved = await response.json();
    const next = freshChat();
    Object.assign(next, { id, documents: saved.documents,
      selected: new Set(saved.selected.filter(isAvailable)) });
    for (const entry of saved.entries) {
      render(exchange(next, entry.question, dateTime(entry.asked_at), ""), entry);
      if (!entry.abstained && entry.sources.length) next.view = viewOf(entry.sources[0], entry);
    }
    if (!opened.has(id)) opened.set(id, next);  // a second click may have got here first
  }
  switchTo(opened.get(id));
}

function newChat() {
  const next = freshChat();
  next.thread.append(element("p", { className: "welcome",
    textContent: "Hello! Ask me anything about your documents. Please check the cited page before relying on a number." }));
  switchTo(next);
  byId("question").focus();
}

function chatRow(saved) {
  const names = saved.documents.map((d) => d.available ? d.name : `${d.name} (deleted)`).join(", ");
  const count = saved.questions > 1 ? ` · ${saved.questions} questions` : "";
  const open = element("button", { type: "button", className: "past", title: saved.title },
    element("span", { className: "past-question", textContent: saved.title }),
    element("span", { className: "doc-meta", textContent: names || "no document" }),
    element("span", { className: "doc-meta", textContent: dateTime(saved.updated_at) + count }));
  open.addEventListener("click", () => openChat(saved.id));
  const remove = element("button", { type: "button", className: "delete", textContent: "×" });
  remove.setAttribute("aria-label", `Delete chat: ${saved.title}`);
  remove.addEventListener("click", async () => {
    if (!remove.classList.contains("armed")) {  // a second click confirms
      remove.classList.add("armed");
      remove.textContent = "Delete?";
      return;
    }
    await api(`/chats/${saved.id}`, { method: "DELETE" });
    opened.delete(saved.id);
    if (chat.id === saved.id) newChat();
    loadHistory();
  });
  const row = element("li", {}, open, remove);
  row.dataset.chat = saved.id;
  return row;
}

async function loadHistory() {
  try {
    const saved = await (await api("/chats")).json();
    byId("history").replaceChildren(...saved.map(chatRow));
    byId("history-empty").hidden = saved.length > 0;
    for (const each of saved) {
      if (opened.has(each.id)) opened.get(each.id).documents = each.documents;
    }
    markOpenChat();
    showContext();
  } catch {
    // The health line already says the server cannot be reached.
  }
}

byId("new-chat").addEventListener("click", newChat);

// Installing as an app. The button appears only when the browser offers it.
let installOffer = null;

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  if (localStorage.getItem("install-hidden")) return;
  installOffer = event;
  byId("install").hidden = false;
});
window.addEventListener("appinstalled", () => { byId("install").hidden = true; });
byId("install-app").addEventListener("click", () => {
  byId("install").hidden = true;
  installOffer.prompt();
});
byId("install-hide").addEventListener("click", () => {
  byId("install").hidden = true;
  localStorage.setItem("install-hidden", "yes");
});
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});  // the page works without it
}

// ---- the menu on phones ----

function openMenu(open) {
  document.querySelector(".app").classList.toggle("menu-open", open);
}
byId("menu").addEventListener("click", (event) => {
  event.stopPropagation();
  openMenu(true);
});
document.querySelector(".workspace").addEventListener("click", () => openMenu(false));

// ---- account ----

const form = byId("account-form");
const field = (name) => form.elements[name];
const SCREENS = {
  login: { title: "Welcome back", intro: "Log in to see your PDFs and chats.", button: "Log in",
    links: ["signup", "recover"] },
  signup: { title: "Create your account", intro: "It's free, and your chats will be here when you come back.",
    button: "Create account", links: ["login"] },
  recover: { title: "Forgot your password?", button: "Set new password", links: ["login"],
    intro: "Use the recovery code you were given when you signed up." },
  change: { title: "Change your password", intro: "This logs you out on other browsers.",
    button: "Change password", links: ["cancel"] },
  delete: { title: "Delete your account?", button: "Delete my account", links: ["cancel"],
    intro: "This deletes your account, your chats and any PDFs you added. It can't be undone." },
};
let mode = "login";

function showAccount(next, first = false) {
  mode = next;
  const screen = SCREENS[mode];
  document.querySelector(".app").hidden = true;
  byId("account-screen").hidden = false;
  byId("code-panel").hidden = true;
  form.hidden = false;
  byId("account-title").textContent = first ? "Welcome to Verity" : screen.title;
  byId("account-intro").textContent = first
    ? "Create the first account. It receives the chats already here and looks after the shared PDFs."
    : screen.intro;
  byId("account-submit").textContent = screen.button;
  byId("username-note").textContent = mode === "signup"
    ? "Choose any name you like, but not your email."
    : "This is your Verity username, not your email.";
  byId("account-error").textContent = "";
  for (const label of form.querySelectorAll("[data-for]")) {
    label.hidden = !label.dataset.for.split(" ").includes(mode);
    const input = label.querySelector("input");
    input.disabled = label.hidden;  // so password managers fill only what is asked for
    input.required = !label.hidden;
    if (input.name !== "username") input.value = "";
  }
  for (const link of byId("account-links").children) {
    link.hidden = first || !screen.links.includes(link.dataset.mode);
  }
  form.querySelector("[data-for]:not([hidden]) input").focus();
}

function showCode(code) {
  form.hidden = true;
  for (const link of byId("account-links").children) link.hidden = true;
  byId("account-title").textContent = "Save your recovery code";
  byId("account-intro").textContent = "It's the only way to set a new password if you forget yours. "
    + "It won't be shown again, so please write it down or keep it somewhere safe.";
  byId("recovery-code").textContent = code;
  byId("code-panel").hidden = false;
}

// An invite link ends in #invite=CODE. That part is never sent to the server by itself.
const invited = () => new URLSearchParams(location.hash.slice(1)).get("invite") || "";

// Only the owner is given a link. While anyone can sign up, invites are not needed.
function showInvite(link, open) {
  byId("sign-ups").hidden = !link;
  byId("sign-ups").textContent = open ? "Close sign-ups" : "Open sign-ups";
  byId("sign-ups").dataset.open = open ? "yes" : "";
  byId("copy-invite").hidden = byId("new-invite").hidden = !link || open;
  byId("copy-invite").dataset.link = link || "";
}
byId("sign-ups").addEventListener("click", async () => {
  const response = await post("/account/sign-ups", { open: !byId("sign-ups").dataset.open });
  if (!response.ok) return say(await detail(response), true);
  const { open } = await response.json();
  showInvite(byId("copy-invite").dataset.link, open);
  say(open ? "Anyone with the link to Verity can now create an account."
    : "Sign-ups are closed. New people now need your invite link.");
});
byId("copy-invite").addEventListener("click", async () => {
  const link = byId("copy-invite").dataset.link;
  try {
    await navigator.clipboard.writeText(link);
    say("Invite link copied. Anyone who has it can create an account.");
  } catch {
    say(link);
  }
});
byId("new-invite").addEventListener("click", async () => {
  const response = await api("/account/invite", { method: "POST" });
  if (!response.ok) return say(await detail(response), true);
  showInvite((await response.json()).invite, false);
  say("New invite link made. The old one no longer works.");
});

const post = (url, body) => fetch(url, { method: "POST",
  headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = byId("account-error");
  error.textContent = "";
  if (mode !== "login" && mode !== "delete" && field("fresh").value !== field("again").value) {
    error.textContent = "The two new passwords are different. Please type them again.";
    return;
  }
  const username = field("username").value;
  if (!["change", "delete"].includes(mode) && username.includes("@")) {  // usernames never contain one
    error.textContent = mode === "signup"
      ? "Your username can't be an email. Please choose a name without the @ sign."
      : "That looks like an email. Please use your Verity username, not your email.";
    field("username").focus();
    return;
  }
  const requests = {
    login: () => post("/account/login", { username, password: field("password").value }),
    signup: () => post("/account", { username, password: field("fresh").value, invite: invited() }),
    recover: () => post("/account/recover",
      { username, code: field("code").value, password: field("fresh").value }),
    change: () => post("/account/password",
      { current: field("current").value, new: field("fresh").value }),
    delete: () => post("/account/delete", { password: field("current").value }),
  };
  byId("account-submit").disabled = true;
  try {
    const response = await requests[mode]();
    if (!response.ok) {
      error.textContent = await detail(response);
      return;
    }
    if (mode === "delete") return location.reload();  // nothing of this account stays here
    const account = await response.json();
    if (mode === "change") {
      showApp();
      say("Your password has been changed.");
      return;
    }
    history.replaceState(null, "", "/");  // the invite is not left in the address
    byId("who").textContent = account.username;
    if (account.recovery_code) showCode(account.recovery_code);
    else start();
  } catch {
    error.textContent = "Verity cannot be reached. Please check that it is running.";
  } finally {
    byId("account-submit").disabled = false;
  }
});

for (const link of byId("account-links").children) {
  link.addEventListener("click", () =>
    link.dataset.mode === "cancel" ? showApp() : showAccount(link.dataset.mode));
}
byId("show-passwords").addEventListener("change", (event) => {
  for (const name of ["current", "password", "fresh", "again"]) {
    field(name).type = event.target.checked ? "text" : "password";
  }
});
byId("copy-code").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(byId("recovery-code").textContent);
    byId("copy-code").textContent = "Copied";
  } catch {
    byId("copy-code").textContent = "Please select and copy it";
  }
});
byId("code-saved").addEventListener("click", () => {
  byId("recovery-code").textContent = "";
  start();
});
byId("change-password").addEventListener("click", () => showAccount("change"));
byId("delete-account").addEventListener("click", () => showAccount("delete"));
byId("log-out").addEventListener("click", async () => {
  try {
    await fetch("/account/logout", { method: "POST" });
  } finally {
    showLogin();  // nothing of this account stays on the page
  }
});

function showApp() {
  byId("account-screen").hidden = true;
  document.querySelector(".app").hidden = false;
}

function openApp() {
  showApp();
  newChat();
  refresh().then(loadHistory);
}

async function start() {
  try {
    const account = await (await fetch("/account")).json();
    if (!account.username) {
      return showAccount(account.first || invited() || (account.open && location.hash !== "#log-in") ? "signup" : "login", account.first);
    }
    showInvite(account.invite, account.open);
    byId("delete-account").hidden = account.owner;
    byId("drop").hidden = byId("attach").hidden = !account.can_add;
    byId("file").disabled = !account.can_add;
    byId("own-copy").hidden = account.can_add;
    byId("who").textContent = account.username;
    openApp();
  } catch {
    byId("account-screen").hidden = false;
    byId("account-title").textContent = "Verity isn't ready yet";
    byId("account-intro").textContent = "It may still be starting, which can take a few minutes after the laptop is turned on. This page will open by itself.";
    for (const link of byId("account-links").children) link.hidden = true;
    setTimeout(start, 4000);
  }
}

start();
