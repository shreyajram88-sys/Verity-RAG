// Keeps a copy of the page's own files so the installed app can open.
// Only the files listed here are touched. Uploads, answers, chats and PDF pages
// go straight to the server and are never stored.
"use strict";

const CACHE = "verity-shell-4";
const SHELL = ["/", "/static/app.js", "/static/style.css", "/static/logo.png",
  "/manifest.json", "/icon-192.png", "/icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((names) => Promise.all(
    names.filter((name) => name.startsWith("verity-shell-") && name !== CACHE)
      .map((name) => caches.delete(name)))));
});

// The server's copy is always used when it answers, so an update shows at once.
async function fresh(request, path) {
  try {
    const response = await fetch(request);
    if (response.ok) {
      const copy = response.clone();
      const cache = await caches.open(CACHE);
      await cache.put(path, copy);
    }
    if (response.status >= 502 && response.status <= 504) {  // the link works, but Verity is not up
      return await caches.match(path) || response;
    }
    return response;
  } catch (error) {
    const saved = await caches.match(path);
    if (saved) return saved;
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin
      || !SHELL.includes(url.pathname)) return;  // the browser handles it as usual
  event.respondWith(fresh(event.request, url.pathname));
});
