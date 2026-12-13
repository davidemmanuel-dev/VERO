// Vero's service worker. It does two things:
// 1. Shows a push notification and, when it is clicked, opens Vero (only a page on this origin).
// 2. Receives what another app shares to Vero (the manifest's share_target): it keeps it in
//    this origin's storage, then opens Vero, which puts it in a new message for you to read
//    and send. Nothing is sent by itself.
// No page caching: the fetch handler answers POST /share-target only and lets every other
// request go straight to the server.

function sameOriginPath(value) {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return "/";
  try {
    const url = new URL(value, self.location.origin);
    return url.origin === self.location.origin ? url.pathname + url.search : "/";
  } catch {
    return "/";
  }
}

const text = (v, n) => (typeof v === "string" ? v.slice(0, n) : "");

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const title = text(data.title, 200) || "Vero";
  event.waitUntil(
    self.registration.showNotification(title, {
      body: text(data.body, 500),
      tag: text(data.tag, 64) || undefined,
      icon: "/vero-mark.png",
      badge: "/vero-mark.png",
      data: { url: sameOriginPath(data.url) },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const path = sameOriginPath(event.notification.data && event.notification.data.url);
  const target = new URL(path, self.location.origin).href;
  event.waitUntil(
    (async () => {
      const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of open) {
        if (new URL(client.url).origin !== self.location.origin) continue;
        await client.focus();
        return client.navigate(target);
      }
      return self.clients.openWindow(target);
    })(),
  );
});

// Shared items: one share at a time, picked up by the page (lib/share.ts) and then deleted.
const SHARE_CACHE = "vero-share-v1";
const MAX_SHARED_FILES = 10;

function sharedUrl(value) {
  if (typeof value !== "string") return "";
  try {
    const u = new URL(value.trim());
    return u.protocol === "https:" || u.protocol === "http:" ? u.href.slice(0, 2000) : "";
  } catch {
    return "";
  }
}

async function receiveShare(request) {
  try {
    const form = await request.formData();
    await caches.delete(SHARE_CACHE);
    const cache = await caches.open(SHARE_CACHE);
    const files = [];
    for (const f of form.getAll("files")) {
      if (!(f instanceof File) || files.length >= MAX_SHARED_FILES) continue;
      const key = `/__vero_share/file/${files.length}`;
      await cache.put(key, new Response(f, { headers: { "content-type": f.type || "application/octet-stream" } }));
      files.push({ key, name: text(f.name, 200) || "shared file", type: text(f.type, 100) });
    }
    const meta = {
      at: Date.now(),
      title: text(form.get("title"), 300),
      text: text(form.get("text"), 20000),
      url: sharedUrl(form.get("url")),
      files,
    };
    await cache.put("/__vero_share/meta", new Response(JSON.stringify(meta), { headers: { "content-type": "application/json" } }));
    return Response.redirect("/?share=1", 303);
  } catch {
    return Response.redirect("/?share=unavailable", 303);
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "POST") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname !== "/share-target") return;
  event.respondWith(receiveShare(req));
});
