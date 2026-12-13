import { expect, test } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

// A reply keeps being written on the server when the page leaves the chat; coming back
// picks it up where it is, and Stop ends it and keeps what was written.
test("a reply survives leaving the chat, and Stop keeps what was written", async ({ page }) => {
  await signIn(page, "owner");
  // Chats this test makes are deleted at the end: a stopped first reply leaves an untitled one.
  const made: string[] = [];
  page.on("response", async (r) => {
    if (r.request().method() === "POST" && new URL(r.url()).pathname === "/api/chats" && r.ok())
      made.push(((await r.json()) as { id: string }).id);
  });
  const stamp = `r${Date.now()}`;
  const words = "one two three four five six seven eight nine ten eleven twelve";
  const box = page.getByLabel("Message", { exact: true });
  const reply = page.locator('article[data-role="assistant"]').last();

  // 1) Leave mid-reply for a new chat, come back: the whole reply, nothing lost or doubled.
  await openSidebarIfMobile(page);
  await page.getByTitle("New chat (Ctrl+Shift+O)").click();
  await page.getByLabel("Model", { exact: true }).selectOption("fake:slow");
  await box.fill(`Survive ${stamp} ${words}`);
  await box.press("Enter");
  await expect(reply).toContainText("Echo:");
  await openSidebarIfMobile(page);
  await page.getByTitle("New chat (Ctrl+Shift+O)").click();
  await expect(page.getByTestId("chat-title")).toHaveText("New chat");
  await openSidebarIfMobile(page);
  await page.getByLabel("Search chats").fill(stamp);
  await page.getByRole("list", { name: "Search results" }).getByRole("button").first().click();
  await expect(reply).toHaveText(new RegExp(`Echo: Survive ${stamp} ${words} \\(history=0\\)`), {
    timeout: 20_000,
  });
  await expect(page.locator('article[data-role="assistant"]')).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Stop" })).toBeHidden();
  await openSidebarIfMobile(page);
  await page.getByLabel("Search chats").fill("");

  // 2) Stop: the reply ends early, and what was written stays after a reload.
  await openSidebarIfMobile(page);
  await page.getByTitle("New chat (Ctrl+Shift+O)").click();
  await page.getByLabel("Model", { exact: true }).selectOption("fake:slow");
  await box.fill(`Halt ${stamp} ${words} ${words}`);
  await box.press("Enter");
  await expect(reply).toContainText("Echo:");
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeHidden();
  await expect(reply).toHaveAttribute("data-status", "stopped");
  await expect(reply).not.toContainText("(history=");
  expect(made).toHaveLength(2);
  await page.goto(`/?chat=${made[1]}`); // a fresh page load, straight to that chat
  await expect(reply).toHaveAttribute("data-status", "stopped");
  await expect(reply).toContainText("Echo:");
  await expect(reply).not.toContainText("(history=");

  await page.evaluate(async (ids) => {
    const token = decodeURIComponent(document.cookie.match(/(?:^|;\s*)vero_csrf=([^;]+)/)?.[1] ?? "");
    for (const id of ids)
      await fetch(`/api/chats/${id}`, { method: "DELETE", credentials: "same-origin", headers: { "x-csrf-token": token } });
  }, made);
});
