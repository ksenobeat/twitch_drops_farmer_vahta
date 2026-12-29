# Run Vahta with Docker

[Back to Vahta](../README.md) · [Русский](README.md)

Vahta can keep watching when your PC is off. The container runs the scheduler and a password-protected web panel. Use **one container and one data directory per Twitch account**. Run a single worker per container.

## First installation

Start in a fresh checkout on a Linux host with Docker Compose, Python 3 and an HTTPS reverse proxy. Run the commands from the repository root. The build uses [the Dockerfile](Dockerfile) in this directory.

```bash
docker build -f deploy/Dockerfile -t vahta .
cp deploy/docker-compose.example.yml docker-compose.yml
umask 077
mkdir -p secrets data
python3 -c "import secrets; print(secrets.token_urlsafe(24))" > secrets/web_password
```

Save the contents of `secrets/web_password` in your password manager before transferring ownership. The password is for the Vahta panel. Keep it out of version control. Only generate it on first installation or when rotating the password.

```bash
chmod 0400 secrets/web_password
chmod 0700 data
sudo chown -R 10001:10001 secrets data
```

Edit `docker-compose.yml` before starting Vahta. Set your panel URL, proxy IP, time zone and preferred interface language. The [Compose example](docker-compose.example.yml) selects Russian. Set `VAHTA_LANG: en` for English.

| Variable | Value |
|---|---|
| `VAHTA_PUBLIC_URL` | Required. The exact public origin, such as `https://vahta.example.com`. Vahta checks the request host and the origin of changes against this value. |
| `VAHTA_PASSWORD_FILE` | Required. Path inside the container. The example mounts the password at `/run/secrets/web_password`. |
| `VAHTA_TRUSTED_PROXY` | Required. The single IP address Vahta sees when your proxy connects. Use a stable IP on a shared Docker network. |
| `VAHTA_DATA_DIR` | Defaults to `/data` in the image. Mount a persistent directory here. |
| `TZ` | Time zone for the schedule and logs, such as `Europe/London`. |
| `VAHTA_LANG` | [Language code](../README.md#languages) for a fresh profile. The image defaults to English. A saved language takes precedence after setup. |

## Connect your proxy

Put the proxy and Vahta on the same Docker network. Preserve the original `Host` and forward `X-Forwarded-Proto`. Keep port 8420 internal. With Caddy, use a site block like this one.

```caddyfile
vahta.example.com {
    reverse_proxy vahta:8420
}
```

Start the service and check its health.

```bash
docker compose up -d
docker compose ps
docker compose logs --tail=50 vahta
```

Open your HTTPS address, enter the panel password and sign in to Twitch from **Settings**. Confirm the device code at [twitch.tv/activate](https://www.twitch.tv/activate). You can change the language of the panel, sign-in page and Telegram bot in **Settings → Language**.

## Data and updates

- The image runs as UID and GID 10001. Back up `/data` privately. It contains your database, settings and tokens.
- The panel uses a 30-day session cookie with `Secure`, `HttpOnly` and `SameSite=Strict`. Replacing the password and restarting the service invalidates existing sessions.
- The container checks `/healthz` over its own loopback interface. The endpoint checks whether the service loop is responding.
- Vahta writes technical logs to standard output and `/data/logs/vahta.log`. Since 0.6.1, Vahta writes its diagnostics in English regardless of the interface language.

To update, check out the desired release and run the following commands from the repository root. Keep the existing data directory and password file.

```bash
docker build -f deploy/Dockerfile -t vahta .
docker compose up -d
```

## Move from Windows

1. Quit Vahta from the system tray, disable Windows autostart and make sure the process has exited. Stop the server if it is already running.
2. In the Windows data folder, make a consistent SQLite backup. Use this script with Python 3.

   ```python
   import sqlite3
   with sqlite3.connect("vahta.db") as source, sqlite3.connect("vahta-copy.db") as target:
       source.backup(target)
       assert target.execute("PRAGMA integrity_check").fetchone() == ("ok",)
   ```

3. Transfer the backup as `/data/vahta.db`, along with `auth.json`, `settings.json`, `telegram.json` and `games.json.gz` if present. Leave the executable, web cache, logs and SQLite sidecar files on Windows. Give the container user access to the copied files.
4. Start Vahta on the server. Check the watchlist, inventory, history and credited minutes. Keep the Windows copy stopped while the server is running.
