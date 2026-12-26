import { expect, test, type Page } from "@playwright/test";
import { openSidebarIfMobile, resetOwnerState, signIn } from "./helpers";

test.afterEach(async ({ page }) => {
  await resetOwnerState(page).catch(() => undefined);
});

async function ask(page: Page, text: string) {
  await page.getByLabel("Message", { exact: true }).fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator('article[data-role="assistant"]').last()).toHaveAttribute("data-status", "complete");
}

test("learning: a suggested skill waits for Save, and an about-you note is kept", async ({ page }) => {
  await signIn(page, "owner");
  const name = `weekly-${Date.now().toString(36)}`;
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  await page.getByLabel("Model", { exact: true }).selectOption("fake:tools");
  const skill = { name, description: "Turn notes into my weekly report", instructions: "1. Headings: Done, Next, Blocked." };
  await ask(page, `tool: skill_propose ${JSON.stringify(skill)}`);

  // Shown in full, and only in your list after Save.
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Skills", exact: true }).click();
  const panel = page.getByRole("dialog", { name: "Skills" });
  const card = panel.locator(`[data-testid="skill-suggestion"][data-name="${name}"]`);
  await expect(card).toContainText("Headings: Done, Next, Blocked.");
  const mine = panel.locator(`[data-testid="skill"][data-name="${name}"]`);
  await expect(mine).toHaveCount(0);
  await card.getByRole("button", { name: "Save", exact: true }).click();
  await expect(card).toHaveCount(0);
  await expect(mine).toBeVisible();
  await panel.getByRole("button", { name: "Close skills" }).click();

  // Settings: the note is saved when you leave the box.
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Settings" }).click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  // Different each run: desktop and mobile share the account, and an unchanged note isn't sent.
  const about = `I study nursing. (${name})`;
  const note = settings.getByRole("textbox", { name: "About you, and how to answer" });
  await note.fill(about);
  const saved = page.waitForResponse((r) => r.url().endsWith("/api/settings/chat.about_me") && r.request().method() === "PUT");
  await note.blur();
  expect((await saved).ok()).toBeTruthy();
  await page.reload();
  await expect(page.getByLabel("Message", { exact: true })).toBeVisible();
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Settings" }).click();
  await expect(note).toHaveValue(about);
});
