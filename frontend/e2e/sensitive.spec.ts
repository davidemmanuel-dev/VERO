import { expect, test } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

// Sensitive memories and knowledge bases: marked in their panels; a cloud model never gets them.
test("sensitive: a memory and a knowledge base marked local-only", async ({ page }) => {
  await signIn(page, "owner");
  const stamp = Date.now().toString(36);

  // 1) Add a memory and mark it sensitive.
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: /^Memory/ }).click();
  let panel = page.getByRole("dialog", { name: "Memory" });
  await panel.getByLabel("New memory").fill(`Blood type O negative ${stamp}`);
  await panel.getByRole("button", { name: "Add" }).click();
  const toggle = panel.getByRole("button", { name: `Sensitive: Blood type O negative ${stamp}` });
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  const row = panel.getByTestId("memory").filter({ hasText: stamp });
  await expect(row).toContainText("Local only");
  await panel.getByRole("button", { name: "Close memory" }).click();

  // 2) It is kept after a reload.
  await page.reload();
  // Wait for the app, or the mobile sidebar toggle isn't there yet to open.
  await expect(page.getByLabel("Message", { exact: true })).toBeVisible();
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: /^Memory/ }).click();
  panel = page.getByRole("dialog", { name: "Memory" });
  await expect(panel.getByTestId("memory").filter({ hasText: stamp })).toContainText("Local only");
  await panel.getByRole("button", { name: "Close memory" }).click();

  // 3) Vero (a cloud model here) can't find it.
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "New chat", exact: true }).first().click();
  await page.getByLabel("Model", { exact: true }).selectOption("fake:tools");
  await page.getByLabel("Message", { exact: true }).fill(`tool: memory_search {"query": "blood ${stamp}"}`);
  await page.getByRole("button", { name: "Send" }).click();
  const reply = page.locator('article[data-role="assistant"]').last();
  await expect(reply).toHaveAttribute("data-status", "complete");
  await expect(reply).toContainText("No saved memories match");
  await expect(reply).not.toContainText("O negative");

  // 4) A knowledge base marked sensitive (after a confirmation).
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Knowledge", exact: true }).click();
  const kp = page.getByRole("dialog", { name: "Knowledge" });
  await kp.getByLabel("Knowledge base name").fill(`Medical ${stamp}`);
  await kp.getByRole("button", { name: "Create" }).click();
  await kp.getByRole("button", { name: "Back to knowledge bases" }).click(); // creating opens it
  const kbToggle = kp.getByRole("button", { name: `Sensitive: Medical ${stamp}` });
  page.once("dialog", (d) => void d.accept());
  await kbToggle.click();
  await expect(kbToggle).toHaveAttribute("aria-pressed", "true");
  await expect(kp.getByRole("list", { name: "Knowledge bases" })).toContainText("Vero won’t search it");

  // Clean up for the next project/run.
  page.once("dialog", (d) => void d.accept());
  await kp.getByRole("button", { name: `Delete Medical ${stamp}` }).click();
  await expect(kbToggle).toHaveCount(0);
  await kp.getByRole("button", { name: "Close knowledge" }).click();
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: /^Memory/ }).click();
  panel = page.getByRole("dialog", { name: "Memory" });
  await panel.getByRole("button", { name: `Delete memory: Blood type O negative ${stamp}` }).click();
  await expect(panel.getByTestId("memory").filter({ hasText: stamp })).toHaveCount(0);
});
