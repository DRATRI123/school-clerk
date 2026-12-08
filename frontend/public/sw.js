/* SCHOOL CLERK PRO service worker (hand-written, no build plugin).
 *
 * - Precaches the static export shell (every route's HTML and RSC payload, JS, CSS,
 *   fonts, icons) into a cache named after the build, so the app opens offline.
 *   `npm run build` runs scripts/sw-precache.mjs, which writes the file list and the
 *   build hash into out/sw.js in place of the two placeholders below.
 * - /api requests go to the network first. Signed-in API answers are NEVER cached here
 *   (they may hold personal data; the app keeps its own masked copy in IndexedDB and
 *   wipes it on sign-out). Only anonymous GETs are kept as a fallback. When the network
 *   is down the worker answers 503 {"error":{"code":"offline"}} so the app falls back
 *   to the device copy.
 * - A new version waits until the page asks it to take over ("update available —
 *   reload" prompt, components/offline.tsx), so a page never mixes two builds.
 * Works on any origin layout where /sw.js is served from the site root next to /api
 * (Nginx, e2e/serve.mjs, or the backend serving the static export itself).
 */

const BUILD = "__SCP_BUILD__";
const PRECACHE = "__SCP_PRECACHE__";

const BUILT = BUILD.indexOf("__") !== 0 && Array.isArray(PRECACHE);
const SHELL = `scp-shell-${BUILT ? BUILD : "dev"}`;
const API = "scp-api-public-v1";

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL);
      const urls = BUILT ? PRECACHE : ["/"];
      // in chunks, so one slow file does not stall the rest
      for (let i = 0; i < urls.length; i += 40) {
        await cache.addAll(urls.slice(i, i + 40).map((u) => new Request(u, { cache: "reload" })));
      }
      // the very first install takes control at once; later ones wait for the prompt
      if (!self.registration.active) await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(keys.filter((k) => k.startsWith("scp-shell-") && k !== SHELL).map((k) => caches.delete(k)));
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

function offlineResponse() {
  return new Response(JSON.stringify({ error: { code: "offline", message: "Server unreachable / સર્વર સાથે જોડાણ નથી" } }), {
    status: 503,
    headers: { "Content-Type": "application/json", "X-SCP-Offline": "1" },
  });
}

async function apiFetch(request) {
  const anonymous = request.method === "GET" && !request.headers.has("Authorization");
  try {
    const response = await fetch(request);
    if (anonymous && response.ok) {
      const copy = response.clone();
      caches.open(API).then((c) => c.put(request, copy)).catch(() => {});
    }
    return response;
  } catch {
    if (anonymous) {
      const hit = await caches.match(request, { cacheName: API });
      if (hit) return hit;
    }
    return offlineResponse();
  }
}

/** Cache key for a page: /employees/view/?id=… → /employees/view/ (static export). */
function pageKey(url) {
  let path = url.pathname;
  if (!path.endsWith("/") && !/\.[a-z0-9]+$/i.test(path)) path += "/";
  return path;
}

async function shellFetch(request, url) {
  const cache = await caches.open(SHELL);
  const navigate = request.mode === "navigate";
  if (BUILT) {
    // built shell: the precached copy belongs to this version (query strings such as
    // ?id= and Next's ?_rsc= do not change the static file)
    const hit = navigate ? await cache.match(pageKey(url)) : await cache.match(request, { ignoreSearch: true });
    if (hit) return hit;
  }
  try {
    const response = await fetch(request);
    if (response.ok && !BUILT) cache.put(navigate ? pageKey(url) : request, response.clone()).catch(() => {});
    return response;
  } catch {
    const hit = navigate ? await cache.match(pageKey(url)) : await cache.match(request, { ignoreSearch: true });
    if (hit) return hit;
    if (navigate) return (await cache.match("/dashboard/")) || (await cache.match("/")) || Response.error();
    return Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) {
    if (request.method !== "GET") return; // writes go straight to the network; the app queues them offline
    event.respondWith(apiFetch(request));
    return;
  }
  if (request.method !== "GET" || url.pathname === "/sw.js") return;
  event.respondWith(shellFetch(request, url));
});
