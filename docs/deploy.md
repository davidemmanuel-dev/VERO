# Run Vero on a server

This guide puts Vero on a small Linux server (a VPS) with its own domain and HTTPS, so
you can use it from your phone and any computer. It takes about 30 minutes.

What you end up with: three containers (Caddy, the web app and the API). Only Caddy is
reachable from the internet, on ports 80 and 443. It gets a free Let's Encrypt
certificate for your domain and renews it by itself.

## 1. What you need

- **A server** running Ubuntu 24.04 (or any Linux with Docker). 2 vCPUs, 4 GB RAM and
  40 GB of disk are enough. With local AI (Ollama, the `local-ai` profile) take 8 GB of
  RAM or more. Any provider works (Hetzner, DigitalOcean, Vultr, Linode...).
- **A domain or subdomain** you control, e.g. `vero.example.com`.
- **Your Claude API key** from <https://console.anthropic.com/>.

Vero needs a long-running server with a disk (its database is SQLite in a Docker
volume), so serverless hosts such as Vercel or Netlify can't run it.

## 2. Point the domain at the server

At your DNS provider, add an `A` record for `vero.example.com` with the server's IPv4
address (and an `AAAA` record with its IPv6 address, if it has one). Check it before
going on, from your own computer:

```bash
nslookup vero.example.com
```

Caddy can only get a certificate once this name leads to your server.

## 3. Prepare the server

Sign in with SSH, then install Docker and open only SSH, HTTP and HTTPS:

```bash
curl -fsSL https://get.docker.com | sh
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
```

If your provider has its own firewall, open the same ports there.

## 4. Get Vero and configure it

```bash
git clone https://github.com/<you>/vero.git
cd vero
cp .env.example .env
nano .env
```

Set at least these lines in `.env`:

```bash
ANTHROPIC_API_KEY=sk-ant-...

# The exact URL you will open. Caddy gets its certificate for this name, and every
# request from another origin is refused.
VERO_PUBLIC_ORIGIN=https://vero.example.com

# Use the production setup (adds Caddy) with plain `docker compose` commands.
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
```

Strongly recommended:

```bash
# Encrypts secrets in the database (2FA seeds). Keep a copy somewhere safe.
# Make one with: openssl rand -base64 32 | tr '+/' '-_'
VERO_SECRET_KEY=

# Turns on daily encrypted backups. 16+ characters. Keep a copy outside the server:
# without it a backup can't be restored.
VERO_BACKUP_KEY=

# Your own first-run setup code, so you don't have to read it from the log.
VERO_SETUP_TOKEN=
```

Everything else (web search, Gmail and Calendar, Telegram, voice, local AI) is optional
and can be added later: see [extras.md](extras.md) and the table in the README.

## 5. Start it

```bash
docker compose up -d --build
docker compose ps
```

The first build takes a few minutes. When `api` and `web` show `healthy`, open
`https://vero.example.com`. If you didn't set `VERO_SETUP_TOKEN`, get the setup code:

```bash
docker compose logs api | grep "SETUP CODE"
```

Create the owner account, then in **Settings** turn on two-factor sign-in. On your
phone, open the same URL and use **Add to Home Screen** to install Vero as an app.

## 6. Backups

With `VERO_BACKUP_KEY` set, the server writes an encrypted backup every 24 hours into
the data volume and keeps the newest 7. A backup on the same disk doesn't survive the
disk, so copy them off the server regularly. On the server:

```bash
docker compose cp api:/data/backups ./vero-backups
```

then from your own computer:

```bash
scp -r you@server:vero/vero-backups ./
```

Make one by hand, or check one, at any time:

```bash
docker compose exec api vero backup
docker compose exec api vero verify /data/backups/<file>
```

To restore, see `vero restore --help` and the backup section of
[SECURITY.md](../SECURITY.md). If you didn't set `VERO_SECRET_KEY`, the key lives in
the data volume (`/data/secret.key`) and is part of every backup.

## 7. Updates

```bash
cd vero
git pull
docker compose up -d --build
```

Database changes are applied automatically when the API starts. Make a backup first if
the update is a big one.

## Troubleshooting

| What you see | What to check |
|---|---|
| The browser can't connect, or the certificate is invalid | The domain's DNS points at this server, and ports 80 and 443 are open in every firewall. `docker compose logs caddy` says why Let's Encrypt refused. |
| Signing in or sending a message fails with "Cross-origin request rejected" | `VERO_PUBLIC_ORIGIN` must be exactly the URL in the address bar: `https`, no trailing slash, no port. Run `docker compose up -d` after changing it. |
| `docker compose up` stops with "Set VERO_PUBLIC_ORIGIN" | Add `VERO_PUBLIC_ORIGIN=https://...` to `.env`. |
| A container keeps restarting | `docker compose logs api` (or `web`). A wrong value in `.env` is named in the log. |
| Too many certificate requests | Keep the `caddy-data` volume: it holds the certificate. Removing it with `docker compose down -v` also deletes your Vero data. |

## Security notes

- Only Caddy is published. The web and API containers sit on Docker's private network,
  so nobody can skip Caddy, and the client address the API uses for its sign-in limits
  is the one Caddy saw.
- Don't publish the web container's port 3000 to the internet yourself: a client
  talking to it directly could send its own `X-Forwarded-For` and spread its sign-in
  attempts over made-up addresses.
- The code runner and shell tool need Docker on the host and are not available inside
  docker compose, by design (see SECURITY.md).
