import { expect, test, type Page } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

async function openTasks(page: Page) {
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: /^Scheduled tasks/ }).click();
  return page.getByRole("dialog", { name: "Scheduled tasks" });
}

test("private tasks and reviews: the local model writes them", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await signIn(page, "owner");
  const stamp = Date.now().toString(36);
  const panel = await openTasks(page);

  // A new task, made private: the local model answers, with no tools.
  await panel.getByLabel("New task").fill(`every day at 7am, list my pills ${stamp}`);
  await panel.getByRole("checkbox", { name: /^Private: local model only, no tools/ }).check();
  await panel.getByRole("button", { name: "Add task" }).click();
  const task = panel.getByRole("listitem").filter({ hasText: `list my pills ${stamp}` }).first();
  await expect(task).toContainText("Private");
  await expect(task.getByRole("button", { name: "Private" })).toHaveAttribute("aria-pressed", "true");
  await task.getByRole("button", { name: "Run now" }).click();
  await expect(task).toContainText("Last: done");
  await task.getByRole("button", { name: "Past results" }).click();
  await expect(task.getByRole("list", { name: /^Past results of/ })).toContainText(`Local reply:`);

  // Turned off, the next run goes to the cloud model again.
  await task.getByRole("button", { name: "Private" }).click();
  await expect(task.getByRole("button", { name: "Private" })).toHaveAttribute("aria-pressed", "false");
  await task.getByRole("button", { name: "Delete" }).click();
  await expect(task).toHaveCount(0);

  // Reviews: with a local model set up, a new review is private by default.
  const reviews = panel.getByRole("region", { name: "Reviews" });
  const local = reviews.getByRole("checkbox", { name: /Write reviews with my local model/ });
  await expect(local).toBeChecked();
  await expect(reviews).toContainText("Nothing goes to the cloud");
  const dailyOn = reviews.getByRole("checkbox", { name: "Daily review at" });
  await dailyOn.click(); // saved first, then shown as on
  await expect(dailyOn).toBeChecked();
  const review = panel.getByRole("listitem", { name: "Daily review", exact: true });
  await expect(review).toContainText("Private");
  await review.getByRole("button", { name: "Run now" }).click();
  await expect(review).toContainText("Last: done");
  await review.getByRole("button", { name: "Past results" }).click();
  await expect(review.getByRole("list", { name: /^Past results of/ })).toContainText("Local reply:");

  // Switched off: a cloud model writes it, and private chats are left out.
  await local.click();
  await expect(local).not.toBeChecked();
  await expect(reviews).toContainText("Private chats are left out");
  await expect(review).not.toContainText("Private");
  await review.getByRole("button", { name: "Delete" }).click();
  await expect(review).toHaveCount(0);
});
