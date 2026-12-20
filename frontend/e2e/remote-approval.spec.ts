import { expect, test } from "@playwright/test";
import { openSidebarIfMobile, signIn } from "./helpers";

test("approve by phone: settings say what's missing, and unsigned callbacks are refused", async ({ page }) => {
  await signIn(page, "owner");
  await openSidebarIfMobile(page);
  await page.getByRole("button", { name: "Settings" }).click();
  const section = page.getByRole("dialog", { name: "Settings" }).getByRole("region", { name: "Approve by phone" });
  await section.scrollIntoViewIfNeeded();
  // This E2E server has no Twilio settings: the screen says so and offers no controls.
  await expect(section).toContainText("Remote approval isn't set up on this server");
  await expect(section.getByRole("button", { name: /Phone approval/ })).toHaveCount(0);

  // Twilio's callbacks need no session or CSRF token, but nothing passes without a valid signature.
  for (const path of ["voice", "pin", "decide", "status"]) {
    const forged = await page.request.post(`/api/remote-approval/twilio/${path}?s=${"0".repeat(32)}`, {
      headers: { "X-Twilio-Signature": "guess", "Content-Type": "application/x-www-form-urlencoded" },
      data: "CallSid=CA00000000000000000000000000000000&Digits=1",
    });
    expect(forged.status()).toBe(403);
  }
});
