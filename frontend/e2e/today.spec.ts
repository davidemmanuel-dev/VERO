import { expect, test, type Page } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

async function openToday(page: Page) {
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: /^Today/ }).click();
  return page.getByRole("dialog", { name: "Today" });
}

function inDays(n: number): string {
  const d = new Date(Date.now() + n * 86_400_000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

test("today: goals, suggestions you decide on, and the morning check-in", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await signIn(page, "owner");
  const stamp = Date.now().toString(36);
  const panel = await openToday(page);
  const suggestions = panel.getByRole("region", { name: "Suggestions" });

  // A goal with a date close by: Vero suggests checking in on it.
  const goals = panel.getByRole("region", { name: "Goals" });
  await goals.getByLabel("New goal").fill(`Ship Vero ${stamp}`);
  await goals.getByLabel("Why it matters (optional)").fill("So it helps every day");
  await goals.getByLabel("Target date (optional)").fill(inDays(3));
  await goals.getByRole("button", { name: "Add goal" }).click();
  const goal = goals.getByRole("listitem", { name: `Ship Vero ${stamp}` });
  await expect(goal).toContainText("no progress yet");
  await expect(goal).toContainText(`target ${inDays(3)}`);

  // Reopen the panel: the suggestion is waiting, and nothing happened on its own.
  await page.getByRole("button", { name: "Close Today" }).click();
  await openToday(page);
  const due = suggestions.getByRole("listitem").filter({ hasText: `Ship Vero ${stamp}` });
  await expect(due).toContainText("is due in 3 days");
  await expect(due).toContainText("Check in on it");

  // Log progress, mark it sensitive.
  await goal.getByLabel(`Progress on Ship Vero ${stamp}`).fill("wrote the tests");
  await goal.getByRole("button", { name: "Log progress" }).click();
  await expect(goal).toContainText("progress today");
  await goal.getByRole("button", { name: "Progress (1)" }).click();
  await expect(goal.getByRole("list", { name: /^Progress on/ })).toContainText("wrote the tests");
  await goal.getByRole("button", { name: "Sensitive" }).click();
  await expect(goal.getByRole("button", { name: "Sensitive" })).toHaveAttribute("aria-pressed", "true");
  await expect(goal).toContainText("Local only");

  // Stop suggesting this kind, then turn it back on.
  await due.getByRole("button", { name: "Stop suggesting these" }).click();
  await expect(due).toHaveCount(0);
  const turnOn = suggestions.getByRole("button", { name: "Turn back on: Goals whose date is close" });
  await expect(turnOn).toBeVisible();
  await turnOn.click();
  await expect(turnOn).toHaveCount(0);

  // The morning check-in: on, then off again.
  const morning = panel.getByRole("region", { name: "Morning check-in" });
  await morning.getByLabel("Morning check-in time").fill("07:15");
  const on = morning.getByRole("checkbox", { name: "Every day at" });
  await on.click(); // saved first, then shown as on
  await expect(on).toBeChecked();
  await on.click();
  await expect(on).not.toBeChecked();

  // Done, then deleted.
  await goal.getByRole("button", { name: "Mark done" }).click();
  await expect(goal).toContainText("Done");
  await goal.getByRole("button", { name: "Delete" }).click();
  await expect(goal).toHaveCount(0);
});

test("today: waiting on someone, and the news briefing needs web search", async ({ page }) => {
  await signIn(page, "owner");
  const stamp = Date.now().toString(36);
  const panel = await openToday(page);

  // Without Google Calendar, the agenda says how to get one.
  await expect(panel.getByRole("region", { name: "Agenda" })).toContainText("Connect Google Calendar in Settings");

  // Unread email in the check-in is a choice, off unless turned on.
  const morning = panel.getByRole("region", { name: "Morning check-in" });
  await expect(morning.getByRole("checkbox", { name: /Include unread email/ })).toBeVisible();

  const waiting = panel.getByRole("region", { name: "Waiting on" });
  await waiting.getByLabel("Who").fill(`Ada ${stamp}`);
  await waiting.getByLabel("For what").fill("the signed contract");
  await waiting.getByLabel("Nudge after").selectOption("5");
  await waiting.getByLabel("Their email (optional)").fill("ada@example.com");
  await waiting.getByRole("button", { name: "Add" }).click();
  const item = waiting.getByRole("listitem", { name: `Ada ${stamp}: the signed contract` });
  await expect(item).toContainText("0 days");
  // With an address, replies can be checked; without Gmail connected, it says so.
  await waiting.getByRole("button", { name: "Check for replies" }).click();
  await expect(waiting.getByRole("status")).toHaveText("Connect Gmail in Settings to notice replies.");

  // Urgent: a reply would be told at once (and a call, if calls are set up).
  await item.getByRole("checkbox", { name: "Urgent: call me" }).click();
  await expect(item.getByRole("checkbox", { name: "Urgent: call me" })).toBeChecked();
  await expect(item).toContainText("Urgent");

  // "When they reply…": a task that waits for her reply instead of a time.
  await item.getByRole("button", { name: "When they reply…" }).click();
  const arm = item.getByRole("form", { name: `When Ada ${stamp} replies, then` });
  await arm.getByLabel(`When Ada ${stamp} replies, Vero should…`).fill("draft a thank-you note");
  await arm.getByRole("button", { name: "Save task" }).click();
  await expect(arm).toHaveCount(0);
  type T = { id: string; schedule_label: string; kind: string; enabled: boolean; next_run_at: string | null };
  const tasks = () =>
    page.evaluate(async () => (await (await fetch("/api/tasks", { credentials: "same-origin" })).json()) as T[]);
  const mine = (await tasks()).find((t) => t.schedule_label === `When Ada ${stamp} replies`);
  expect(mine?.kind).toBe("event");
  expect(mine?.enabled).toBe(true);
  expect(mine?.next_run_at).toBeNull(); // waits: no time to run at

  // Closing the follow-up stops the wait.
  await item.getByRole("button", { name: "Got it" }).click();
  await expect(item).toHaveCount(0);
  expect((await tasks()).find((t) => t.id === mine?.id)?.enabled).toBe(false);
  await page.evaluate(async (id) => {
    const token = decodeURIComponent(document.cookie.match(/(?:^|;\s*)vero_csrf=([^;]+)/)?.[1] ?? "");
    await fetch(`/api/tasks/${id}`, { method: "DELETE", credentials: "same-origin", headers: { "x-csrf-token": token } });
  }, mine?.id);

  // The test server has no search provider: the briefing says so and can't be started.
  const briefing = panel.getByRole("region", { name: "News briefing" });
  await expect(briefing).toContainText("Web search isn't set up on this server yet");
  await briefing.getByLabel("Topics, separated by commas").fill("AI tools, Nigerian economy");
  await expect(briefing.getByRole("button", { name: "Start briefing" })).toBeDisabled();
});
