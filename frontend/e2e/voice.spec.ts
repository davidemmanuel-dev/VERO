import { expect, test, type Page } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

// The API runs with the fake speech providers: every recording is "heard" as this sentence,
// and replies are spoken as a quiet tone (a quarter second per word).
const HEARD = "Hello Vero, this is the test microphone.";

async function newChat(page: Page) {
  await openSidebarIfMobile(page);
  await page.locator('button[title^="New chat"]').click();
  await page.getByLabel("Model", { exact: true }).selectOption("fake:echo");
}

test("voice: push to talk shows the transcript, sends it, speaks the reply; a tap interrupts", async ({ page }) => {
  await signIn(page, "owner");
  await newChat(page);
  const mic = page.getByRole("button", { name: "Talk to Vero" });
  await expect(mic).toBeVisible();
  await mic.click(); // tap: recording starts (the microphone opens only now)
  const live = page.getByTestId("voice-live");
  await expect(live).toBeVisible();
  // The live transcript appears while still recording (never kept on the server).
  await expect(page.getByTestId("voice-transcript")).toHaveText(HEARD, { timeout: 15_000 });
  await page.getByRole("button", { name: "Stop recording and send" }).click();

  const userMsg = page.locator('article[data-role="user"]').last();
  await expect(userMsg).toContainText(HEARD);
  const reply = page.locator('article[data-role="assistant"]').last();
  await expect(reply).toHaveAttribute("data-status", "complete");
  await expect(reply).toContainText(`Echo: ${HEARD}`);

  // The reply is read aloud; tapping Stop interrupts it at once.
  const speakingBar = page.getByTestId("speaking");
  await expect(speakingBar).toBeVisible();
  await speakingBar.getByRole("button", { name: "Stop speaking" }).click();
  await expect(speakingBar).toHaveCount(0);
  await expect(live).toHaveCount(0); // push to talk: the microphone is closed again
});

test("voice: hands-free hears speech by itself and talking over Vero interrupts it", async ({ page }) => {
  await signIn(page, "owner");
  await newChat(page);
  await page.getByRole("button", { name: "Hands-free" }).click();
  await expect(page.getByRole("button", { name: "Hands-free" })).toHaveAttribute("aria-pressed", "true");

  // The fake microphone "speaks" for 1.6 s every 4 s: that utterance is sent by itself.
  const reply = page.locator('article[data-role="assistant"]').first();
  await expect(reply).toContainText(`Echo: ${HEARD}`, { timeout: 30_000 });
  // The next utterance arrives while the reply is still being spoken: it stops the speech and
  // becomes the next message.
  await expect(page.getByTestId("voice-transcript")).toHaveText(/You interrupted Vero/, { timeout: 30_000 });
  await expect(page.locator('article[data-role="user"]')).toHaveCount(2, { timeout: 30_000 });
  await page.getByTestId("voice-live").getByRole("button", { name: "Turn off" }).click();
  await expect(page.getByRole("button", { name: "Hands-free" })).toHaveAttribute("aria-pressed", "false");
});

test("voice: Call Vero opens a hands-free call screen, hears you, replies, and hangs up", async ({ page }) => {
  await signIn(page, "owner");
  await newChat(page);
  await page.getByRole("button", { name: "Call Vero" }).click();
  const call = page.getByRole("dialog", { name: "Call with Vero" });
  await expect(call).toBeVisible();
  await expect(call.getByTestId("call-clock")).toBeVisible();

  // The fake microphone speaks by itself: no button to hold, the call hears it and answers.
  await expect(call.getByTestId("call-heard")).toContainText(HEARD, { timeout: 30_000 });
  await expect(call.getByTestId("call-reply")).toContainText(`Echo: ${HEARD}`, { timeout: 30_000 });

  // Mute stops listening without ending the call.
  const mute = call.getByRole("button", { name: "Mute" });
  await mute.click();
  await expect(call.getByRole("button", { name: "Unmute" })).toHaveAttribute("aria-pressed", "true");
  await expect(call.getByTestId("call-state")).toHaveText("Muted");

  await call.getByRole("button", { name: "End call" }).click();
  await expect(call).toHaveCount(0);
  // The conversation keeps what was said during the call.
  await expect(page.locator('article[data-role="assistant"]').first()).toContainText(`Echo: ${HEARD}`);
});

test("voice: the app shortcut opens the call screen and waits for a tap to start", async ({ page }) => {
  await signIn(page, "owner");
  await page.goto("/?call=1");
  const call = page.getByRole("dialog", { name: "Call with Vero" });
  await expect(call).toBeVisible();
  await expect(call.getByRole("button", { name: "Start call" })).toBeVisible();
  await expect(page).not.toHaveURL(/call=1/);
  await call.getByRole("button", { name: "Cancel" }).click();
  await expect(call).toHaveCount(0);
});

test("voice: Hey Vero listens on the device, wakes into a call, and goes back to listening", async ({ page }) => {
  // The e2e server has a test-only wake model that always scores high, so the fake
  // microphone "says" the wake word; the fake speech service then confirms "Vero" was heard.
  await signIn(page, "owner");
  await newChat(page);
  const wake = page.getByRole("button", { name: "Hey Vero" });
  await expect(wake).toHaveAttribute("aria-pressed", "false");
  // Until the wake word is heard, no audio leaves the device: the only upload before the
  // call is the short confirmation clip, sent as "partial" (never kept).
  const uploads: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/voice/transcribe")) uploads.push(r.url());
  });
  await wake.click();
  await expect(wake).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("wake-pill")).toContainText("Listening for “Hey Vero”", { timeout: 15_000 });

  // No tap: the call opens by itself and goes straight to listening.
  const call = page.getByRole("dialog", { name: "Call with Vero" });
  await expect(call).toBeVisible({ timeout: 30_000 });
  expect(uploads).toHaveLength(1); // the confirmation clip, nothing before it
  await expect(call.getByRole("button", { name: "Start call" })).toHaveCount(0);
  expect(uploads[0]).toContain("partial=true");
  expect(uploads[0]).not.toContain("conversation_id");
  await expect(call.getByTestId("call-reply")).toContainText(`Echo: ${HEARD}`, { timeout: 30_000 });

  await call.getByRole("button", { name: "End call" }).click();
  await expect(call).toHaveCount(0);
  await expect(page.getByTestId("wake-pill")).toBeVisible({ timeout: 15_000 }); // waiting again
  await page.getByTestId("wake-pill").getByRole("button", { name: "Stop" }).click();
  await expect(page.getByTestId("wake-pill")).toHaveCount(0);
  await expect(wake).toHaveAttribute("aria-pressed", "false");
});
