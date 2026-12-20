# Turning on Vero's extras

There are five extras, and each is optional:

| Extra | What it gives you | Needs an account? | Leaves your PC? |
|---|---|---|---|
| **Private web search** (SearXNG) | Vero can search the web | No | Search words go to search engines, without an account or cookies |
| **Local AI** (Ollama) | Private chats and sensitive memories handled on your PC; vector search for notes and files | No | No: the model runs on your PC |
| **Gmail, Calendar, Drive** | Vero reads mail, drafts replies, sees and books events | Your Google account, through your own OAuth client | Only between Vero and Google |
| **Voice** (ElevenLabs) | Vero hears you (mic, Call Vero, "Hey Vero") and answers in a voice you pick | An ElevenLabs account and API key | Your recordings and Vero's spoken replies go to ElevenLabs |
| **Telegram** | Chat with Vero, and get its alerts, on your phone | A Telegram bot (free) | Messages pass through Telegram |

Nothing here opens your PC to the internet:
- SearXNG and Ollama listen only inside Docker's private network.
- Telegram is *polled*: Vero asks Telegram for new messages, and Telegram never connects in.

Vero still only proposes. Anything that sends, books, deletes or pays waits for your OK. In Telegram, only adding or updating a note or to-do can be approved with a button; the rest waits for you in the web app.

## 1. Run the setup script (Windows)

The easy way: double-click **`Set Up Extras`** in the Vero folder. It asks about each extra,
then restarts Vero for you. Or, from the folder with `docker-compose.yml`, run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-extras.ps1
```

The script:
- asks whether to turn on search and local AI (Enter means yes);
- asks whether to set up voice, Telegram and Google now, so you can do sections 3–4 first and run it again later;
- adds only the settings `.env` is missing, and leaves your own values alone;
- keeps a copy of the old `.env` as `.env.backup-<date>`, which git ignores.

Keys are typed into a hidden prompt and written only to `.env`.

To leave out an extra, run the script with `-SkipSearch` or `-SkipLocalAI`. On Linux or macOS, copy the "Extras" block from `.env.example` into `.env` instead.

Then start Vero (`Set Up Extras` does this by itself):

```powershell
docker compose up -d --build
```

## 2. Local AI: what to expect

- **The first start downloads two models,** about 2.3 GB:
  - `llama3.2:3b` for private chats;
  - `nomic-embed-text` for search over your notes and files.

  To follow the download, run `docker compose logs -f ollama-models`. The job stops once both models are in.
- **Memory:** Ollama may use up to 6 GB (`VERO_LOCAL_AI_MEMORY=6g` in `.env`).
  - Lower it on a PC with 8 GB of RAM.
  - Docker Desktop also caps its total memory: Settings → Resources.
- **Use it:**
  - Pick **Private** on a chat to keep it on your PC.
  - Memories you mark sensitive are used only in Private chats: cloud models never see them.
- **Bigger model:** set `VERO_LOCAL_CHAT_MODEL`, and the same name in `VERO_OPENAI_COMPAT` and `VERO_PRIVATE_MODEL`, for example `llama3.1:8b`, which needs about 8 GB.

## 3. Gmail, Calendar and Drive: your own Google OAuth client

Vero never uses a shared Google app. You create one that only your Vero uses. It takes about 10 minutes.

1. **Create a project.** Open https://console.cloud.google.com/, then project menu → **New project** (for example "Vero").
2. **Enable the APIs.** Go to **APIs & Services → Library** and enable:
   - **Gmail API**;
   - **Google Calendar API**;
   - **Google Drive API** (optional).
3. **Set up the consent screen.** Go to **APIs & Services → OAuth consent screen**, which newer consoles call *Google Auth Platform*.
   - App name "Vero", with your email as the support and contact address.
   - Audience: **External**.
   - Leave it in **Testing**, and under **Test users** add your own Google address, plus anyone else who will connect.
4. **Create the client.** Go to **Credentials → Create credentials → OAuth client ID** (or **Clients → Create client**).
   - Type: **Web application**.
   - **Authorised redirect URI**: `http://localhost:3000/api/integrations/google/callback`
   - If you open Vero at another address, use that instead. It must match `VERO_PUBLIC_ORIGIN` exactly.
5. **Copy the Client ID and Client secret.**
   - Run the setup script again and answer **y** to Gmail and Calendar.
   - Or put them in `.env` yourself as `VERO_GOOGLE_CLIENT_ID` / `VERO_GOOGLE_CLIENT_SECRET`.
6. Run `docker compose up -d`.
7. **Connect in Vero:** **Settings → Connected accounts → Google**.
   - Tick what Vero may use, and sign in.
   - Google warns that the app isn't verified. That's expected for your own app: choose **Continue**.

**Why these permissions:**

| Service | Permission | What Vero does with it |
|---|---|---|
| Gmail | `gmail.readonly` + `gmail.compose` | Reads mail and saves drafts. Sending is always your step |
| Calendar | `calendar.events` | Reads events; any booking or change waits for your OK |
| Drive | `drive.readonly` | Read only |

**Testing mode limit:** while the app is in **Testing**, Google ends the sign-in after 7 days. Vero then says the connection expired; click **Reconnect**. To avoid that, choose **Publish app** on the consent screen. It stays unverified, which is fine for your own use: you see the same warning once more and continue.

## 4. Telegram

1. In Telegram, open **@BotFather**, send `/newbot`, and choose a name and a username ending in `bot`.
2. BotFather replies with a token like `123456789:AA...`. Treat it like a password.
3. Run the setup script again and answer **y** to Telegram. Or put `VERO_TELEGRAM_BOT_TOKEN` and `VERO_TELEGRAM_BOT_USERNAME` in `.env` yourself.
4. Run `docker compose up -d`.
5. In Vero, go to **Settings → Connected accounts → Telegram → Pair Telegram**, and send the one-time code to your bot within 10 minutes.

Messages from Telegram accounts that aren't paired are ignored. In Telegram:
- `/new` starts a new chat;
- `/help` explains what Vero can do there.

To get alerts on Telegram, turn it on in **Settings → Notifications**.

Optional, recommended: in BotFather, use `/setjoingroups` → **Disable** so nobody can add your bot to a group. Vero ignores groups anyway.

## Checking it all works

| Extra | How to check |
|---|---|
| Search | Ask Vero "search the web for today's weather in Lagos" |
| Local AI | Start a **Private** chat and say hello. `docker compose logs ollama` shows the model loading |
| Google | Ask "what's on my calendar tomorrow?" |
| Telegram | Send your bot "hi" after pairing |

If something doesn't start, run `docker compose ps` and `docker compose logs <service>`. The services are `api`, `web`, `searxng`, `ollama` and `ollama-models`.

## Turning an extra off

Remove it from `COMPOSE_PROFILES` in `.env` (and its `VERO_*` lines), then run `docker compose up -d --remove-orphans`.

The downloaded models stay in the `ollama-models` Docker volume. Remove them with `docker volume rm nova_ollama-models`; the prefix is your folder's name.
