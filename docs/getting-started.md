# Getting started with Vero

From nothing to talking with Vero in about 15 minutes. You need Docker (with Compose) and an
Anthropic API key. Everything else is optional, and `vero doctor` tells you what is missing.

## On Windows: the easy way

No typing commands. Everything runs on your own PC, free (you pay only for what Claude uses).

1. **Install Docker Desktop** from <https://www.docker.com/products/docker-desktop/>. Keep the
   default options and restart your PC if it asks. Open Docker Desktop once, accept its terms,
   and wait until it says *Engine running*.
2. **Download Vero**: on <https://github.com/davidemmanuel-dev/VERO>, click the green **Code**
   button, then **Download ZIP**. Right-click the ZIP, choose **Extract All**, and put the
   folder somewhere easy, like Documents.
3. **Get a Claude API key** at <https://console.anthropic.com/settings/keys> (add a little
   credit under Billing first). It starts with `sk-ant-`.
4. **Double-click `Start Vero`** in the Vero folder. If Windows says it protected your PC,
   click **More info**, then **Run anyway**. Paste your key when it asks (right-click pastes;
   it stays hidden). The first start takes 5 to 15 minutes.
5. Your browser opens <http://localhost:3000>. The window shows a **setup code** and copies
   it for you: paste it (Ctrl+V) to make your account. Then turn on two-factor sign-in in
   **Settings**.

After that, Vero keeps running whenever Docker Desktop is open. Bookmark
<http://localhost:3000>. To turn it off, double-click `Stop Vero`. To start it again, or to
check that everything is fine, double-click `Start Vero`: it only does what is missing and
runs `vero doctor` for you.

Vero only listens on your own PC. To open it on your phone too, for free, double-click
`Phone Access` ([phone.md](phone.md)). Phone approval calls still need a public address
(a server). Everything else works locally.

The rest of this page is the same setup typed by hand (Windows PowerShell, macOS or Linux).

## 1. Start Vero

```bash
git clone https://github.com/davidemmanuel-dev/VERO.git vero && cd vero
cp .env.example .env
```

(In Windows Command Prompt, use `copy` instead of `cp`.) Open `.env` (on Windows:
`notepad .env`, so Notepad doesn't save it as `.env.txt`) and set your key, with nothing around it (no spaces, no quotes):

```bash
ANTHROPIC_API_KEY=sk-ant-...
```

Get one at <https://console.anthropic.com/settings/keys>. Then check the setup and start:

```bash
docker compose run --rm api vero doctor   # checks .env before the first start
docker compose up -d --build
```

## 2. Make your account

1. Open <http://localhost:3000>.
2. Get the one-time setup code: `docker compose logs api | grep "SETUP CODE"`
   (in Windows PowerShell: `docker compose logs api | Select-String "SETUP CODE"`)
3. Create the owner account. In **Settings**, turn on two-factor sign-in.

You can chat now. The steps below add voice, web search and backups.

## 3. Check everything with `vero doctor`

```bash
docker compose exec api vero doctor          # settings and files: free, offline
docker compose exec api vero doctor --live   # also tries Anthropic, search and the latest backup
```

It checks four areas and prints a fix under every problem:

```
Keys
  [OK  ] Claude API key: set (108 characters)
Voice
  [WARN] Hearing you: speech to text is off: the mic, Call Vero and Hey Vero won't work
         Fix: Set VERO_VOICE_STT=elevenlabs (with VERO_ELEVENLABS_API_KEY) or ...
```

**FAIL** means something is broken: fix it, run `docker compose up -d`, and run the doctor
again. **WARN** means something optional is off. Keys are never printed, only their length and
what looks wrong (spaces, quotes, the wrong prefix). `--live` makes one free call to Anthropic
and one web search, and decrypts your newest backup.

## 4. Voice (optional)

On Windows, double-click **`Set Up Extras`**, answer **y** to voice, and paste your
ElevenLabs key (and, if you like, a voice ID). It saves them and restarts Vero.

By hand, add to `.env` (ElevenLabs hears you and speaks; one key does both):

```bash
VERO_VOICE_STT=elevenlabs
VERO_VOICE_TTS=elevenlabs
VERO_ELEVENLABS_API_KEY=sk_...
VERO_ELEVENLABS_VOICE_ID=...   # ElevenLabs → Voices → Copy voice ID
```

The key needs Speech to Text and Text to Speech access. Without a voice ID, replies use
your device's own voices. To use OpenAI, Groq or a local Whisper server instead, see
`VERO_VOICE_STT=openai` in the [README](../README.md#configuration).

Restart with `docker compose up -d`. Then `docker compose exec api vero voicecheck` speaks,
listens and asks Claude for real, with timings (costs a few cents).

## 5. Web search (optional)

The private option runs your own SearXNG next to Vero, with no account:

```bash
COMPOSE_PROFILES=search
VERO_SEARCH_PROVIDER=searxng
VERO_SEARXNG_URL=http://searxng:8080
```

Or use a hosted API: `VERO_SEARCH_PROVIDER=brave` with `BRAVE_API_KEY=...`, or `tavily` with
`TAVILY_API_KEY=tvly-...`. Restart, then run `vero doctor --live` to try one search.

## 6. Backups (recommended)

Backups are off until you set a passphrase. Use 16 or more characters, and keep a copy
somewhere other than this server: without it, no backup can be restored.

```bash
VERO_BACKUP_KEY=a long passphrase only you know
VERO_BACKUP_DIR=/backups
```

The api container is read-only, so give `/backups` a folder on another disk. Create
`docker-compose.override.yml` next to `docker-compose.yml`:

```yaml
services:
  api:
    volumes:
      - /mnt/other-disk/vero-backups:/backups
```

The folder must be writable by the container's user (`sudo chown 10001 /mnt/other-disk/vero-backups`
on Linux). Restart, make the first backup, and check it:

```bash
docker compose up -d
docker compose exec api vero backup
docker compose exec api vero doctor --live
```

After that, Vero backs up every 24 hours and keeps the newest 7. Restoring is covered in
the [README](../README.md#backups).

## Next steps

- Use Vero from your phone: double-click `Phone Access` ([phone.md](phone.md)), or run it on
  a server ([deploy.md](deploy.md)).
- Local AI for Private chats, Gmail and Calendar, and Telegram: [docs/extras.md](extras.md).
- Every setting: [README → Configuration](../README.md#configuration). Security model:
  [SECURITY.md](../SECURITY.md).
