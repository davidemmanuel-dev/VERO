import { expect, test } from "@playwright/test";
import { openSidebarIfMobile, resetOwnerState, signIn } from "./helpers";

test.afterEach(async ({ page }) => {
  await page.evaluate(async () => {
    const { devices } = await (await fetch("/api/devices")).json();
    const csrf = document.cookie.match(/(?:^|;\s*)vero_csrf=([^;]+)/)?.[1] ?? "";
    for (const d of devices.filter((x: { kind: string }) => x.kind === "phone"))
      await fetch(`/api/devices/${d.id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } });
  }).catch(() => undefined);
  await resetOwnerState(page).catch(() => undefined);
});

test("phone alerts: pair a phone, a message rings the bell, previews are off until asked", async ({
  page,
  playwright,
  baseURL,
}) => {
  await signIn(page, "owner");
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Settings" }).click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  const panel = settings.getByLabel("Devices settings");
  await panel.getByRole("button", { name: "Pair a phone" }).click();
  await expect(panel.getByText("Type this code in the Vero Phone app:")).toBeVisible();
  const code = (await panel.getByText(/^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$/).textContent())!;

  // What the app does: trade the code for a key, then pass on a notification.
  const phone = await playwright.request.newContext({ baseURL });
  const paired = await phone.post("/api/phone/pair", { data: { code, name: "Test phone" } });
  expect(paired.ok()).toBeTruthy();
  const headers = { Authorization: `Bearer ${(await paired.json()).token}` };
  const sent = await phone.post("/api/phone/messages", {
    headers,
    data: {
      messages: [{ key: `${Date.now()}`, app: "com.whatsapp", sender: "Ada", text: "hi", at: new Date().toISOString() }],
    },
  });
  expect((await sent.json()).kept).toBe(1);
  await phone.dispose();

  await panel.getByRole("button", { name: "Pair a phone" }).click(); // reloads the list
  const row = panel.getByRole("listitem", { name: "Test phone" });
  await expect(row.getByLabel("Tell me about new messages")).toBeChecked();
  const previews = row.getByLabel("Keep the first words of each message");
  await expect(previews).not.toBeChecked();
  await previews.click();
  await expect(previews).toBeChecked();
  await settings.getByRole("button", { name: "Close settings" }).click();

  await page.reload();
  await page.getByRole("button", { name: /Notifications/ }).first().click();
  await expect(page.getByText("New WhatsApp message").first()).toBeVisible();
  await expect(page.getByText("From Ada.").first()).toBeVisible();
});
