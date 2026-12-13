import { expect, test, type Page } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

async function openSettings(page: Page) {
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Settings" }).click();
  return page.getByRole("dialog", { name: "Settings" });
}

const NOTES = ["notes_create", "notes_delete", "notes_list", "notes_read", "notes_update"];

// Put the shared server's tool policy back, even when a step fails.
test.afterEach(async ({ page }) => {
  await page
    .evaluate(async (tools) => {
      const token = decodeURIComponent(document.cookie.match(/(?:^|;\s*)vero_csrf=([^;]+)/)?.[1] ?? "");
      for (const tool of tools)
        await fetch(`/api/security/tool-policy/${tool}`, {
          method: "PUT",
          credentials: "same-origin",
          headers: { "content-type": "application/json", "x-csrf-token": token },
          body: JSON.stringify({ effect: "default" }),
        });
    }, NOTES)
    .catch(() => undefined);
});

test("trust levels: one setting per area; deleting still always asks", async ({ page }) => {
  await signIn(page, "owner");
  const settings = await openSettings(page);
  const policy = settings.getByTestId("tool-policy");
  const trust = policy.getByTestId("trust-levels");
  const notes = trust.getByLabel("Trust level for Notes");
  await expect(notes).toHaveValue("default");
  await expect(trust).toContainText("sending and deleting always ask");

  // Go ahead: everyday note tools are allowed, but deleting a note still asks.
  await notes.selectOption("allow");
  await expect(notes).toHaveValue("allow");
  await policy.getByText(/Other tools/).click();
  await expect(policy.getByLabel("Policy for Created a note")).toHaveValue("allow");
  await expect(policy.getByLabel("Policy for Deleted a note")).toHaveValue("default");

  // Never: the whole area is blocked, deleting included.
  await notes.selectOption("deny");
  await expect(notes).toHaveValue("deny");
  await expect(policy.getByLabel("Policy for Created a note")).toHaveValue("deny");
  await expect(policy.getByLabel("Policy for Deleted a note")).toHaveValue("deny");

  // One tool changed on its own: the area shows Mixed.
  await policy.getByLabel("Policy for Created a note").selectOption("ask");
  await expect(notes).toHaveValue("mixed");

  await notes.selectOption("default");
  await expect(notes).toHaveValue("default");
  await expect(policy.getByLabel("Policy for Deleted a note")).toHaveValue("default");
});
