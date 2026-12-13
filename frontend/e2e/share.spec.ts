import { expect, test, type Page } from "@playwright/test";
import { signIn } from "./helpers";

// What a phone's share sheet does: a multipart POST to the manifest's share_target.
async function shareToVero(page: Page, fields: Record<string, string>, file?: { name: string; type: string; body: string }) {
  await page.evaluate(
    ({ fields, file }) => {
      const form = document.createElement("form");
      form.method = "POST";
      form.action = "/share-target";
      form.enctype = "multipart/form-data";
      for (const [k, v] of Object.entries(fields)) {
        const input = document.createElement("input");
        input.name = k;
        input.value = v;
        form.append(input);
      }
      if (file) {
        const input = document.createElement("input");
        input.type = "file";
        input.name = "files";
        const dt = new DataTransfer();
        dt.items.add(new File([file.body], file.name, { type: file.type }));
        input.files = dt.files;
        form.append(input);
      }
      document.body.append(form);
      form.submit();
    },
    { fields, file },
  );
}

test("installable: the manifest, its icons and the share target", async ({ request }) => {
  const res = await request.get("/manifest.webmanifest");
  expect(res.ok()).toBe(true);
  const m = await res.json();
  expect(m).toMatchObject({ name: "Vero", start_url: "/", display: "standalone" });
  expect(m.share_target).toMatchObject({ action: "/share-target", method: "POST", enctype: "multipart/form-data" });
  for (const icon of m.icons as { src: string }[]) expect((await request.get(icon.src)).ok()).toBe(true);
  expect((m.icons as { purpose?: string }[]).some((i) => i.purpose === "maskable")).toBe(true);
});

test("sharing to Vero fills in a new message and sends nothing", async ({ page }) => {
  await signIn(page, "owner");
  // The service worker is registered on every visit. A share is a navigation to
  // /share-target, which the active worker for "/" receives.
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });
  // The chat the share makes is deleted at the end: it stays untitled, as nothing is sent.
  const made: string[] = [];
  page.on("response", async (r) => {
    if (r.request().method() === "POST" && new URL(r.url()).pathname === "/api/chats" && r.ok())
      made.push(((await r.json()) as { id: string }).id);
  });

  const stamp = `s${Date.now()}`;
  await shareToVero(
    page,
    { title: "A page", text: `Read this ${stamp}`, url: "https://example.com/article" },
    { name: `notes-${stamp}.txt`, type: "text/plain", body: "Shared notes: water the garden." },
  );
  await expect(page).toHaveURL(/\/$/); // ?share=1 is removed once picked up
  const box = page.getByLabel("Message", { exact: true });
  await expect(box).toHaveValue(`Read this ${stamp}\n\nhttps://example.com/article`);
  await expect(page.getByTestId("pending-file")).toContainText(`notes-${stamp}.txt`, { timeout: 20_000 });
  await expect(page.getByTestId("notice")).toContainText("press Send");
  await expect(page.locator('article[data-role="user"]')).toHaveCount(0); // nothing sent

  // Taken once: loading the same address again brings nothing back.
  await page.goto("/?share=1");
  await expect(page.getByRole("alert").filter({ hasText: "expired or was empty" })).toBeVisible();

  expect(made).toHaveLength(1);
  await page.evaluate(async (ids) => {
    const token = decodeURIComponent(document.cookie.match(/(?:^|;\s*)vero_csrf=([^;]+)/)?.[1] ?? "");
    for (const id of ids)
      await fetch(`/api/chats/${id}`, { method: "DELETE", credentials: "same-origin", headers: { "x-csrf-token": token } });
  }, made);
});

test("without the service worker, a share explains what to do", async ({ browser }) => {
  const ctx = await browser.newContext({ baseURL: "http://localhost:3000", serviceWorkers: "block" });
  const page = await ctx.newPage();
  await signIn(page, "owner");
  await shareToVero(page, { text: "never stored" });
  await expect(page.getByRole("alert").filter({ hasText: "Open Vero once, then share again" })).toBeVisible();
  await expect(page.getByLabel("Message", { exact: true })).toHaveValue("");
  await ctx.close();
});
