/* landfall service worker — offline app shell, works at / or under a Pages subpath. */
const VERSION = "0.2.0-3";
const PREFIX = "landfall-";
const CACHE = `${PREFIX}${VERSION}`;
const SCOPE = self.registration.scope;
const url = (path) => new URL(path, SCOPE).href;

const PRECACHE = [
  url("./"),
  url("index.html"),
  url("manifest.webmanifest"),
  url("static/app.css?v=0.2.0"),
  url("static/app.js?v=0.2.0"),
  url("static/icon.svg"),
  url("static/icon-192.png"),
  url("static/icon-512.png"),
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(PRECACHE))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(PREFIX) && key !== CACHE)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response && response.ok) {
    const cache = await caches.open(CACHE);
    cache.put(request, response.clone());
  }
  return response;
}

async function networkFirst(request, fallbackUrl) {
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      const cache = await caches.open(CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch (error) {
    const cached =
      (await caches.match(request)) ||
      (fallbackUrl ? await caches.match(fallbackUrl) : undefined) ||
      (await caches.match(url("index.html")));
    if (cached) return cached;
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const requestUrl = new URL(request.url);
  if (requestUrl.origin !== self.location.origin) return;
  // Live analysis and watchlist mutations stay strictly network-only.
  if (requestUrl.pathname.includes("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request, url("index.html")));
    return;
  }

  if (requestUrl.pathname.includes("/static/") || requestUrl.pathname.endsWith("/manifest.webmanifest")) {
    event.respondWith(
      cacheFirst(request).catch(() => networkFirst(request)),
    );
    return;
  }

  // Snapshot data and everything else: prefer the network so fresh deploys show
  // up immediately, fall back to the last cached copy when offline.
  event.respondWith(networkFirst(request, url("index.html")));
});
