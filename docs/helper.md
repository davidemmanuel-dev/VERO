# Vero Helper: let Vero do a few jobs on your PCs

The Vero Helper is a small program for your Windows PCs (the desktop that runs Vero, and
your laptop). With it, Vero can do **only the jobs you switch on**, and it **asks you every
time** in the chat first. Nothing works until you pair a PC with a one-time code.

| Job | What it does | Starts as |
|---|---|---|
| Show a message | A pop-up by the clock | On |
| Open an app or website | Only apps and https websites on a list you make in Vero | Off |
| Files in the Vero folder | Reads, lists and saves text files in `Documents\Vero`, nowhere else | Off |
| Screenshot | Saves one picture of the screen in `Documents\Vero\Screenshots`. It is never sent to Vero | Off |
| Lock the PC | Locks the screen | Off |
| Music and volume | Play/pause, next, previous, volume up/down, mute | Off |

## Set it up (5 minutes per PC)

1. In Vero, open **Settings → Devices** and click **Pair a PC**. A code appears; it works
   once, for 10 minutes.
2. On the PC, double-click **`Vero Helper`** in the Vero folder.
   - On the PC that runs Vero, press Enter for the address (`http://localhost:3000`).
   - On your laptop, use Vero's `https://…ts.net` address (Phone Access shows it). The
     laptop needs Tailscale, signed in to the same account.
3. Type the code and a name for the PC. The helper's icon (a shield) appears by the clock.
   It starts by itself when you sign in to Windows.
4. Back in **Settings → Devices**, tick the jobs you want for that PC. For **Open an app or
   website**, add each app (like `notepad` or `spotify`) or `https://` address to its list.

Then ask in a chat, for example "lock my laptop" or "put a reminder on my desktop screen".
Vero shows an **Approve / Deny** card. If you don't answer within 15 seconds, you also get
a notification (on your phone too, if you turned notifications on there) that opens the chat.

## How it is kept safe

- **You approve each request.** Showing a message and music/volume can be set to
  "Always allow" from the approval card; opening apps, files, screenshots and locking ask
  every time and can never be always allowed. Scheduled tasks never run these jobs by
  themselves: they wait for your approval.
- **Least power.** The helper runs as your normal Windows user and refuses to run as
  administrator. It cannot run commands, type, click, install or delete anything.
- **Its own key per PC.** Pairing gives the PC a random key, stored with Windows' DPAPI
  so only your Windows user can read it. Vero keeps only a hash of it.
- **Nothing opened to the internet.** The helper asks Vero for work every few seconds,
  over `localhost` or your private Tailscale link. It opens no ports. Plain `http://` is
  refused except on the PC that runs Vero.
- **No secrets.** File jobs stay inside `Documents\Vero`, never follow links out of it,
  and refuse names like `.env`, `*.key`, `*.pem`, `id_rsa`, `*.kdbx` or anything with
  "password", "secret" or "credential" in it. Your API keys never go to the helper.
- **No old requests.** A job the PC doesn't pick up within a minute expires, so a PC that
  wakes up later never does something you asked for earlier.
- **Written down.** Pairing, every change, every job and its result go in the audit log
  (Settings → Audit log). The helper keeps its own short log in
  `%LOCALAPPDATA%\VeroHelper\helper.log` (job names only, never file contents).

## Pause or remove it

- **Pause one PC:** right-click the shield by the clock → **Pause**, or **Pause** next to
  the PC in Settings → Devices.
- **Every PC at once:** Settings → Devices → **Disconnect all**. Each key stops working at once.
- **Remove it from a PC:** in PowerShell, from the Vero folder:
  `powershell -ExecutionPolicy Bypass -File scripts\vero-helper.ps1 -Uninstall`
  (it keeps your `Documents\Vero` folder), then remove the PC in Settings → Devices.

## Your phone

Your phone is where you talk to Vero and approve these jobs: open Vero (installed from
Chrome, see [phone.md](phone.md)), and tap **Approve** or **Deny**. Vero does not control
the phone itself: on Android that needs accessibility access, which could read and tap
everything on the phone, including banking apps. The separate
[Vero Phone](phone-alerts.md) app only passes on who messaged you, from the apps you tick.
