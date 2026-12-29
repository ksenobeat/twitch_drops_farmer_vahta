# Vahta

[Русская версия](README.md)

Vahta is a free, open-source Twitch drops farmer with a scheduler. You give it
a list of games; it watches streams for you, claims the drops and plans
watch time across all of those games by deadline and by how often each game
is actually live with drops enabled.

It has a campaign catalog, a watchlist, a two-week schedule, your reward
inventory, and Windows and Telegram notifications.

Vahta 0.6.0 offers [17 language options](#language).

Two ways to run it, with the same code and the same web interface:

| | Where it runs | How you open it |
|---|---|---|
| **Windows app** | your PC, in the system tray | its own window; installer and auto-update from GitHub Releases |
| **Self-hosted** | Docker on a home server, NAS or VPS | a browser, behind a password ([setup](#self-hosting-with-docker)) |

No promo codes, paid features, accounts or telemetry. Vahta only talks to
Twitch, to Telegram (if you connect your own bot) and to GitHub (to check for
a new version). License: [MIT](LICENSE).

> **Risk.** Automated viewing is against Twitch's Terms of Service. Use a
> separate Twitch account for farming. Vahta relies on Twitch's private API;
> when Twitch changes it, Vahta breaks until it is updated.

![Now screen](design/now.png)

## What makes it different

Most drop miners pick a campaign and watch until it is done. Vahta plans.

- **It schedules by slack, not by deadline.** A game that is live with drops
  six hours a day cannot be watched faster than that, so it has to start
  earlier even if its deadline is later. Vahta measures how often each game
  is live and orders the queue by
  `deadline − now − remaining minutes / availability`.
- **Watching and waiting are different things.** Watch time uses the calendar
  one-to-one, since only one stream can be watched at a time. Waiting for a
  game to go live uses none of it: while nobody streams game A, Vahta watches
  game B. Campaigns run interleaved, in short slices, so a popular game cannot
  hold the window for hours while another campaign expires.
- **It tells you when the plan doesn't fit.** If two campaigns can't both
  finish, you get a conflict with buttons in the app or in Telegram: finish A
  and give up B, or the other way round. It only offers a choice after
  checking that it actually gets you more drops.
- **Progress comes from Twitch, not from a timer.** Vahta re-checks the stream
  every round and reads the minutes Twitch actually credited. A streamer going
  offline or switching games moves it to another channel within a minute; if
  the stream is live but minutes stop growing for five ticks, it switches
  channel anyway.
- **It doesn't download video.** It fetches the HLS playlist and sends HEAD
  requests for segments about every 20 seconds, so traffic stays tiny.

![Schedule](design/schedule.png)

## Screens

| | |
|---|---|
| Now | what is being farmed, the queue, conflicts with buttons to resolve them |
| Schedule | a two-week Gantt chart; bar thickness is the share of live time, plus a table with the slack per campaign |
| My games | the watchlist; order is priority, drag to reorder |
| Catalog | every active Twitch drop campaign, with links to connect your game account |
| Inventory | all your Twitch rewards, plus hours farmed per game |
| Settings | Twitch login, Telegram bot, language, theme, notifications, updates |

You can add a game to the watchlist before it has any campaign. The scanner
notices when one opens and tells you.

## Windows app

Download `Vahta-Setup-<version>.exe` from
[Releases](https://github.com/ksenobeat/twitch_drops_farmer_vahta/releases).
It installs per user into `%LOCALAPPDATA%\Programs\Vahta`, without admin
rights. SmartScreen will warn you because the exe is not signed. If you'd
rather not trust a prebuilt binary, build it yourself (see below).

On first start, a four-step setup asks you to log into Twitch, pick games,
connect game accounts and choose how the window behaves. Closing the window
does not stop farming: Vahta stays in the tray, and the window's ~460 MB of
WebView2 memory goes back to the system until you open it again.

Updates install themselves between watch slices, never mid-stream, after the
installer's SHA-256 is checked against the one GitHub publishes for the
release.

## Language

Choose a language in the Windows installer, in the first-run wizard or
under **Settings**. The app window, tray menu, Windows notifications, web
panel, sign-in page and Telegram bot share that choice. Bot commands, CLI
output and technical logs are unchanged.

| Language | Code | Language | Code |
|---|---|---|---|
| English | `en` | Czech | `cs` |
| French | `fr` | Slovak | `sk` |
| Russian | `ru` | Hungarian | `hu` |
| German | `de` | Romanian | `ro` |
| Spanish (Spain) | `es` | Turkish | `tr` |
| Spanish (Mexico) | `es-MX` | Japanese | `ja` |
| Italian | `it` | Korean | `ko` |
| Portuguese (Portugal) | `pt` | Chinese (Simplified) | `zh-CN` |
| Polish | `pl` | | |

Updates keep the language saved in `data/settings.json`. If you have an
older settings file without a `lang` entry, Vahta stays in Russian.

On a fresh install, Vahta checks `VAHTA_LANG` first, then the Windows
installer selection (`setup-lang.txt` next to the exe), then your system
language. If none match, it uses English.

## Self-hosting with Docker

Server mode runs the same service and web UI without the window, tray or
installer. You open it in a browser and log in with a password. Your PC can be
off; farming continues. **One container is one Twitch account.** For two
accounts, run two containers with separate data volumes.

There is no prebuilt image yet; build it from the repository root:

```bash
docker build -f deploy/Dockerfile -t vahta .

mkdir -p secrets data
python3 -c "import secrets; print(secrets.token_urlsafe(24))" > secrets/web_password
sudo chown -R 10001:10001 secrets data
chmod 0400 secrets/web_password && chmod 0700 data

cp deploy/docker-compose.example.yml docker-compose.yml   # set your URL, proxy IP and language
docker compose up -d
```

Open your URL, log in with the password from `secrets/web_password`, then log
into Twitch from Settings: Twitch shows a code that you enter at
twitch.tv/activate. Vahta never sees your Twitch password.

| Variable | Required | Meaning |
|---|---|---|
| `VAHTA_PUBLIC_URL` | yes | the URL you open the panel at, e.g. `https://vahta.example.com`; `Origin` and `Host` are checked against it |
| `VAHTA_PASSWORD_FILE` | yes | path to the panel password file inside the container |
| `VAHTA_TRUSTED_PROXY` | yes | IP of the reverse proxy allowed to set `X-Forwarded-*`; one address, not `*` |
| `VAHTA_DATA_DIR` | no | data directory, `/data` in the image; mount it as a persistent volume |
| `TZ` | no | time zone for logs and the schedule |
| `VAHTA_LANG` | no | [Language code](#language) for a fresh install, e.g. `es-MX`. The Compose example sets `ru`. The stock image defaults to English. Change the language later in Settings. |

The panel listens on port 8420 inside the container and is meant to sit behind
a reverse proxy with HTTPS (Caddy, nginx, Traefik) that passes the original
`Host` and `X-Forwarded-Proto`. Don't publish 8420 to the internet directly.

```
vahta.example.com {
    reverse_proxy vahta:8420
}
```

Security details:

- The session cookie is `Secure`, `HttpOnly`, `SameSite=Strict`, valid for
  30 days. Replacing the password file and restarting drops all sessions.
- State-changing requests require an exact `Origin` matching `VAHTA_PUBLIC_URL`.
- `/healthz` answers without login only from the container's own loopback and
  checks that the service loop isn't stuck.
- The app runs as UID/GID 10001; `/data` is 0700, data files 0600, the
  password 0400.
- `auth.json` in `/data` is full access to the Twitch account. Back it up like
  a password.

All state lives in `/data`: `vahta.db` (SQLite), `auth.json`, `settings.json`,
`telegram.json`. Logs go to `/data/logs/vahta.log` and to stdout. To update,
rebuild the image and run `docker compose up -d`; the volume is untouched.

Moving from the Windows app to a server is described (in Russian) in
[deploy/README.md](deploy/README.md#перенос-с-пк-на-сервер). The short
version: stop the PC copy first, copy the database with `sqlite3` backup
rather than copying the file live, and never run both at once.

## Telegram

Create a bot with [@BotFather](https://t.me/BotFather) and paste its token in
Settings. It uses long polling, so no webhook, public IP or open ports are
needed. **The first chat to send `/start` becomes the owner**; every other chat
is ignored.

Commands: `/status`, `/plan`, `/watchlist`, `/add <game>`, `/history [game]`,
`/pause 2h`, `/pause off`. The bot tells you when a watchlist campaign opens,
when a drop is claimed, and when deadlines conflict, with buttons to choose.

## Things to know

- **Campaigns that need a linked game account are skipped until you link it.**
  Twitch counts the minutes without a link, but the item never reaches the
  game. The Catalog has a "link" button for each one. You can override this
  in settings or with `--unlinked` in the CLI.
- **Use a separate Twitch account.** Drops go to the game account linked to
  the Twitch account that watched. Relinking a game to the farm account means
  your main Twitch account stops getting drops for that game.
- **One game can have several campaigns at once**, and which one you progress
  depends on which channel is live. `vahta.cli channels "<game>"` shows who
  is giving out what.
- **Don't watch Twitch with the same account in parallel**, and don't run two
  copies of Vahta on one account: drop progress gets out of sync.

## From source

Python 3.12 on Windows:

```bash
py -3.12 -m venv env
env\Scripts\python.exe -m pip install -r requirements.txt
env\Scripts\python.exe main.py                     # window and tray
env\Scripts\python.exe -m vahta.cli serve --open   # no window: service, server and browser
```

Build your own installer: [installer/README.md](installer/README.md).

### CLI

```bash
env\Scripts\python.exe -m vahta.cli login                 # device-code login, token goes to data/auth.json
env\Scripts\python.exe -m vahta.cli campaigns             # all active campaigns
env\Scripts\python.exe -m vahta.cli channels "Rust"       # who is live and which campaign they run
env\Scripts\python.exe -m vahta.cli watch "Rust"          # farm one game
env\Scripts\python.exe -m vahta.cli inventory --rewards   # progress and claimed rewards
env\Scripts\python.exe -m vahta.cli claim                 # claim what's ready
env\Scripts\python.exe -m vahta.cli history               # what was farmed, per game
env\Scripts\python.exe -m vahta.cli uptime                # how often each game is live with drops
env\Scripts\python.exe -m vahta.cli watchlist-add "Rust"
env\Scripts\python.exe -m vahta.cli watchlist-move "Rust" 1
env\Scripts\python.exe -m vahta.cli scan --loop           # watch the catalog every 30 minutes
```

### Tests

No network needed. Each file is its own script:

```bash
for t in tests/test_*.py; do python "$t" || echo "FAIL $t"; done
```

## When it breaks

Campaigns and progress come from Twitch's undocumented GraphQL API
(`gql.twitch.tv`). Query hashes live in [vahta/constants.py](vahta/constants.py).
If you see `PersistedQueryNotFound`, Twitch changed something and that file is
the first place to look. Issues and pull requests are welcome.
