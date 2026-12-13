import fs from "node:fs";
import path from "node:path";
import { chromium, expect, test, type Browser } from "@playwright/test";
import { signIn } from "./helpers";

// The "Hey Vero" model that ships with Vero, in a real browser: the fake microphone plays a
// voice the model never trained on (backend/src/vero/assets/NOTICE.txt). The e2e server
// is set up with a test model that always wakes, so this test serves the shipped one.
const SHIPPED = path.join(__dirname, "..", "..", "backend", "src", "vero", "assets", "hey_vero.onnx");
const FIXTURES = path.join(__dirname, "fixtures");

async function browserHearing(file: string): Promise<Browser> {
  // The project's own launch options (a local config may set the browser binary), with
  // this test's microphone recording instead of the shared one.
  return chromium.launch({
    ...test.info().project.use.launchOptions,
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${path.join(FIXTURES, file)}`,
      "--autoplay-policy=no-user-gesture-required",
    ],
  });
}

async function listen(browser: Browser, baseURL: string) {
  const context = await browser.newContext({ baseURL });
  const page = await context.newPage();
  await page.route("**/api/voice/wake-model", (route) =>
    route.fulfill({ body: fs.readFileSync(SHIPPED), contentType: "application/octet-stream" }),
  );
  const uploads: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/voice/transcribe")) uploads.push(r.url());
  });
  await signIn(page, "owner");
  await page.getByRole("button", { name: "Hey Vero" }).click();
  await expect(page.getByTestId("wake-pill")).toContainText("Listening for “Hey Vero”", { timeout: 15_000 });
  return { page, uploads };
}

test.describe("the shipped Hey Vero model", () => {
  test.skip(({ isMobile }) => isMobile, "one browser is enough: the model runs the same");

  test("wakes for an unseen voice saying “hey vero”", async ({ baseURL }) => {
    const browser = await browserHearing("hey-vero.wav");
    try {
      const { page, uploads } = await listen(browser, baseURL!);
      const call = page.getByRole("dialog", { name: "Call with Vero" });
      await expect(call).toBeVisible({ timeout: 30_000 });
      expect(uploads).toHaveLength(1); // only the two-second confirmation clip
      expect(uploads[0]).toContain("partial=true");
    } finally {
      await browser.close();
    }
  });

  test("stays asleep through ordinary speech", async ({ baseURL }) => {
    test.setTimeout(60_000); // it listens for 28 s
    const browser = await browserHearing("ordinary.wav");
    try {
      const { page, uploads } = await listen(browser, baseURL!);
      // The recording (about 13 s of unseen voices) plays twice: nothing leaves the device.
      await page.waitForTimeout(28_000);
      expect(uploads).toHaveLength(0);
      await expect(page.getByRole("dialog", { name: "Call with Vero" })).toHaveCount(0);
      await expect(page.getByTestId("wake-pill")).toContainText("Listening");
    } finally {
      await browser.close();
    }
  });
});
