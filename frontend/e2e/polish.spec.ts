import { expect, test } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

test("panels: Escape closes them and focus moves in, then back", async ({ page }) => {
  await signIn(page, "owner");

  // Settings: focus lands inside, Escape closes it, focus returns to the Settings button.
  await openSidebarIfMobile(page);
  const settingsButton = page.getByRole("button", { name: "Settings" });
  await settingsButton.click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  await expect(settings).toBeVisible();
  await expect(settings).toHaveAttribute("aria-modal", "true");
  await expect(settings.locator(":focus")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(settings).toBeHidden();
  await expect(settingsButton).toBeFocused();

  // Memory, opened from the chat list.
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: /^Memory/ }).click();
  const memory = page.getByRole("dialog", { name: "Memory" });
  await expect(memory).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(memory).toBeHidden();
});

test("panels: a failed load says so instead of looking empty", async ({ page }) => {
  await signIn(page, "owner");
  await page.route("**/api/knowledge", (route) =>
    route.request().method() === "GET"
      ? route.fulfill({ status: 503, contentType: "text/plain", body: "Service Unavailable" })
      : route.continue(),
  );
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Knowledge", exact: true }).click();
  const panel = page.getByRole("dialog", { name: "Knowledge" });
  await expect(panel.getByRole("alert")).toHaveText(/Vero isn't answering right now/);
  await expect(panel.getByText("No knowledge bases yet.")).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
});

test("start: a stopped server gets a plain-words message and a way to retry", async ({ page }) => {
  await page.route("**/api/auth/status", (route) => route.abort("connectionrefused"));
  await page.goto("/");
  await expect(page.getByText(/^Vero isn't answering/)).toBeVisible();
  await page.unroute("**/api/auth/status");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("form", { name: /setup|login/ })).toBeVisible();
});
