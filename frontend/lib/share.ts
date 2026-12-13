// What another app shared to Vero (see the manifest's share_target and public/sw.js).
// The service worker keeps one share in this origin's Cache Storage; the page takes it
// once, deletes it, and puts it in a new message. Nothing is sent without you.

const SHARE_CACHE = "vero-share-v1";
const MAX_AGE_MS = 60 * 60 * 1000; // an older share (e.g. never picked up) is dropped

export type Shared = { text: string; files: File[] };

/** Keep the service worker registered on every visit, so sharing works once installed. */
export async function registerServiceWorker(): Promise<void> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
  try {
    await navigator.serviceWorker.register("/sw.js", { scope: "/" });
  } catch {
    // Not available (e.g. a private window): notifications and sharing just aren't offered.
  }
}

/** The waiting share, if any. It is deleted whether or not it can be used. */
export async function takeShare(): Promise<Shared | null> {
  if (typeof caches === "undefined") return null;
  try {
    const cache = await caches.open(SHARE_CACHE);
    const metaRes = await cache.match("/__vero_share/meta");
    if (!metaRes) return null;
    const meta = (await metaRes.json()) as {
      at?: number;
      title?: string;
      text?: string;
      url?: string;
      files?: { key: string; name: string; type: string }[];
    };
    if (typeof meta.at !== "number" || Date.now() - meta.at > MAX_AGE_MS) return null;
    const files: File[] = [];
    for (const f of (meta.files ?? []).slice(0, 10)) {
      const res = await cache.match(f.key);
      if (res) files.push(new File([await res.blob()], f.name, { type: f.type }));
    }
    return { text: composeShared(meta.title ?? "", meta.text ?? "", meta.url ?? ""), files };
  } catch {
    return null;
  } finally {
    await clearShare();
  }
}

/** Remove a waiting share (also on sign-out, so the next person can't pick it up). */
export async function clearShare(): Promise<void> {
  if (typeof caches === "undefined") return;
  await caches.delete(SHARE_CACHE).catch(() => false);
}

/** Apps fill title, text and url differently (Android often puts the link in text). */
export function composeShared(title: string, text: string, url: string): string {
  const parts: string[] = [];
  const t = text.trim();
  const ti = title.trim();
  if (t) parts.push(t);
  else if (ti) parts.push(ti);
  if (url && !t.includes(url)) parts.push(url);
  return parts.join("\n\n");
}
