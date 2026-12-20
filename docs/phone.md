# Use Vero on your phone (free)

Vero runs on your PC. Your phone can open it from anywhere (home Wi-Fi or mobile data)
through **Tailscale**, a free app that links your own devices privately. No server, no
domain, and nothing is opened to the internet.

## Set it up (about 10 minutes, once)

**On the PC**

1. Install Tailscale from <https://tailscale.com/download/windows> and sign in (a Google
   account is fine). The free Personal plan is enough.
2. Make sure Vero is running (double-click `Start Vero`).
3. Double-click **`Phone Access`** in the Vero folder. If it shows a link, open it and click
   **Enable** (this turns on free https certificates for your devices), then go back to the
   window; it carries on by itself.
4. When it says **Done**, it shows Vero's phone address, like
   `https://my-pc.tail1234.ts.net`. It's also copied, so you can paste it to yourself.

**On the Android phone**

5. Install **Tailscale** from the Play Store and sign in with the **same account** as on the
   PC. Leave it connected (the key icon in the status bar).
6. Open **Chrome** and go to the address from step 4. Sign in to Vero as usual.
7. Tap Chrome's menu (three dots) → **Add to Home screen** → **Install**. Vero now opens like
   an app, and can receive shares and notifications.

The PC must be on, with Docker Desktop and Tailscale running, for the phone to reach Vero.
On the PC you can keep using `http://localhost:3000` or the new address.

## What works

Everything you use on the PC: sign-in with two-factor, chats, voice and **Call Vero** (the
microphone needs https, which this gives), install to home screen, share to Vero, and push
notifications (their links open the new address).

## What doesn't

- **Phone approval calls** (`VERO_REMOTE_APPROVAL_PUBLIC_URL`) and Telegram's **webhook**
  mode need Twilio or Telegram to reach Vero from the internet. A Tailscale address is
  private, so they can't. Telegram's default mode (polling) works fine.
- **Gmail and Calendar** (if you set them up): Google sends you back to Vero's address after
  you sign in. Add `https://<your address>/api/integrations/google/callback` to your OAuth
  client's redirect URIs in Google Cloud, then connect Google again in Vero.
- Opening Vero by the PC's Wi-Fi address (like `http://192.168.1.20:3000`) is not supported.
  It's plain http: sign-in cookies, the microphone, installing the app and notifications all
  need https, and anyone on the same Wi-Fi could read your traffic.

## Is it safe?

- Only devices signed in to **your** Tailscale account can open the address. Vero still
  asks for your password (and two-factor code, if on).
- Vero's port stays on `127.0.0.1`; Tailscale passes the traffic to it, encrypted end to end.
- Don't share your Tailscale account, and don't use `tailscale funnel` (that would put Vero
  on the public internet).
- Certificate names are public: the name `my-pc.tail1234.ts.net` appears in public
  certificate logs, but nobody outside your account can connect to it.

## Undo

On the PC, open PowerShell and run `tailscale serve reset`. Then remove the
`VERO_PUBLIC_ORIGIN` and `VERO_EXTRA_ORIGINS` lines from `.env` (a backup was saved next to
it) and double-click `Start Vero`.

## By hand

`Phone Access` does this:

```powershell
tailscale serve --bg http://127.0.0.1:3000
```

then sets in `.env` (your own name from `tailscale status`):

```
VERO_PUBLIC_ORIGIN=https://my-pc.tail1234.ts.net
VERO_EXTRA_ORIGINS=http://localhost:3000
```

and runs `docker compose up -d`.
