const worker = self as unknown as ServiceWorkerGlobalScope;
const cacheName = "bicf-offline-v1";
const fallback = "/static/pwa/offline.html";

worker.addEventListener("push", event => {
  const notice = event.data?.json();
  const id = Number(notice?.id) || 0;
  event.waitUntil((async () => {
    await worker.registration.showNotification(notice?.title || "BICF update", {
      body: notice?.body, icon: "/static/pwa/icon-192.png", tag: "bicf-" + id, data: id,
    });
    for (const client of await worker.clients.matchAll({ type: "window" })) {
      client.postMessage({ type: "announcement", id });
    }
  })());
});

worker.addEventListener("notificationclick", event => {
  event.notification.close();
  const path = "/app/updates/#notice-" + Number(event.notification.data);
  event.waitUntil((async () => {
    const windows = await worker.clients.matchAll({ type: "window" });
    // Never navigate away from a form someone might be filling in.
    const app = windows.find(client => /^\/app\/(calendar\/|groups\/|updates\/)?$/.test(new URL(client.url).pathname));
    if (app) {
      const target = await app.navigate(path);
      if (target) { await target.focus(); return; }
    }
    await worker.clients.openWindow(path);
  })());
});

worker.addEventListener("install", event => {
  event.waitUntil((async () => {
    const response = await fetch(fallback, { credentials: "omit", redirect: "error", cache: "reload" });
    if (!response.ok) throw Error("Offline page unavailable");
    await (await caches.open(cacheName)).put(fallback, response);
    await worker.skipWaiting();
  })());
});

worker.addEventListener("activate", event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith("bicf-offline-") && key !== cacheName) await caches.delete(key);
    }
    await worker.clients.claim();
  })());
});

// Never store a navigation, a form submission or an authenticated response.
worker.addEventListener("fetch", event => {
  const request = event.request;
  if (request.mode !== "navigate" || request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== worker.location.origin || /^\/(admin|staff|organizer|organiser|uploads|documents|review)(\/|$)/.test(url.pathname)) return;
  event.respondWith(fetch(request).catch(async () =>
    (await (await caches.open(cacheName)).match(fallback)) ?? Response.error()
  ));
});
