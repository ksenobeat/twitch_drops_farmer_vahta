<p align="center">
  <img src="design/en/vahta.svg" width="100%" alt="Vahta — Twitch Drops scheduler">
</p>

<p align="center">
  <strong><a href="https://github.com/ksenobeat/twitch_drops_farmer_vahta/releases/latest">Download for Windows</a></strong>
  &nbsp; · &nbsp; <a href="deploy/README.en.md">Deploy with Docker</a>
  &nbsp; · &nbsp; <a href="#command-line">CLI</a>
  &nbsp; · &nbsp; <a href="#languages">17 languages</a>
  &nbsp; · &nbsp; <a href="README.ru.md">Русский</a>
</p>

**Vahta** tracks Twitch Drops across your favorite games, plans when to watch and claims rewards as they become available. Add a game once, even between campaigns. Vahta will pick it up when a new campaign opens.

![Vahta's Now screen showing a live campaign, watch progress and a choice between competing rewards](design/en/now.png)

> [!WARNING]
> Automated viewing can put your Twitch account at risk. Vahta uses unofficial Twitch APIs, which can change without notice. Avoid running two copies or watching another stream on the same account while Vahta is active.

## Get started

| | Windows desktop | Self-hosted server |
|---|---|---|
| **Best for** | A PC you leave running | A home server, NAS or VPS |
| **Controls** | Desktop window and system tray | Password-protected web panel |
| **Updates** | Automatic between viewing sessions, or manual | Rebuild and restart the container |
| **Install** | [Windows installer](https://github.com/ksenobeat/twitch_drops_farmer_vahta/releases/latest) | [Docker Compose guide](deploy/README.en.md) |

1. **Sign in to Twitch.** Get a device code from Vahta and confirm it at [twitch.tv/activate](https://www.twitch.tv/activate). Your Twitch password stays on Twitch.
2. **Choose your games.** Add titles under **My games** or browse active campaigns in **Catalog**. Drag games into priority order.
3. **Link your game accounts.** Follow the publisher links in **Catalog**. Vahta skips unlinked campaigns by default.
4. **Check the plan.** Open **Now** to see the current channel and progress. **Schedule** shows the next 14 days and flags rewards you might miss.

On Windows, download the `Vahta-Setup-*.exe` asset from the latest release. The installer runs without administrator rights. The executable is unsigned, so Windows may show a SmartScreen warning. By default, closing the window keeps Vahta running in the tray. Choose **Quit** in the tray menu to stop it.

## How Vahta picks the next stream

Suppose one game needs two hours of watch time, but eligible streams are live for only a quarter of the day. Vahta budgets roughly eight hours of calendar time for that campaign. It can work on other games while it waits.

![Schedule view with viewing windows, deadlines and time remaining for each campaign](design/en/schedule.png)

- **Stream availability.** Vahta combines past availability, remaining watch time and deadlines to decide which campaign needs attention first.
- **Progress checks.** Vahta reads the minutes Twitch credits. If a stream goes offline, changes games or stops earning progress, Vahta looks for another channel.
- **Conflicting campaigns.** When time runs short, Vahta shows which drops each choice would cost. You can decide in the app or through Telegram.

<details>
<summary><strong>Explore the other four screens</strong></summary>

| My games · Set priorities | Catalog · Find campaigns |
|:---:|:---:|
| [![Games ordered by priority](design/en/games.png)](design/en/games.png) | [![Campaign filters and account links](design/en/catalog.png)](design/en/catalog.png) |
| **Inventory · Review rewards** | **Settings · Configure Vahta** |
| [![Twitch rewards and time watched](design/en/inventory.png)](design/en/inventory.png) | [![Account, Telegram, language and appearance settings](design/en/settings.png)](design/en/settings.png) |

Screenshots use sample data. Open an image to view it at full size.

</details>

## Telegram

Create a bot with [@BotFather](https://t.me/BotFather), paste the token into **Settings** and send the bot `/start` from your own chat. **The first chat to send this command becomes the owner.** The bot uses long polling and requires no incoming port.

| Command | Action |
|---|---|
| `/status` · `/plan` | Check progress or see what comes next |
| `/watchlist` · `/add Rust` | List tracked games or add a title |
| `/history` · `/history Rust` | See all claims or filter by game |
| `/pause 2h` · `/pause off` | Pause or resume farming |

## Languages

Choose a language in the Windows installer, the first-run wizard or **Settings → Language**. The window, tray menu, notifications, web panel, sign-in page and Telegram bot share that choice. You can switch while farming.

**The CLI and technical logs are always in English** as of 0.6.1. Game names, channel names and other data from Twitch retain their original spelling.

<details>
<summary><strong>All 17 language options and Docker codes</strong></summary>

| Language | Code | Language | Code |
|---|---|---|---|
| English | `en` | Čeština | `cs` |
| Français | `fr` | Slovenčina | `sk` |
| Русский | `ru` | Magyar | `hu` |
| Deutsch | `de` | Română | `ro` |
| Español (España) | `es` | Türkçe | `tr` |
| Español (México) | `es-MX` | 日本語 | `ja` |
| Italiano | `it` | 한국어 | `ko` |
| Português (Portugal) | `pt` | 简体中文 | `zh-CN` |
| Polski | `pl` | | |

On first launch, Vahta checks `VAHTA_LANG`, the installer selection and then the system language. The fallback is English. Updates keep the saved choice. Older settings without a language entry keep the original Russian interface.

</details>

## Run from source

Use Python 3.12 on Windows. From the repository root, run these commands in PowerShell.

```powershell
py -3.12 -m venv env
.\env\Scripts\python.exe -m pip install -r requirements.txt
.\env\Scripts\python.exe main.py
```

### Command line

The CLI runs from the source checkout. Close the desktop app before starting another farming session on the same account.

```powershell
.\env\Scripts\python.exe -m vahta.cli --help
.\env\Scripts\python.exe -m vahta.cli login
.\env\Scripts\python.exe -m vahta.cli watchlist-add "Rust"
.\env\Scripts\python.exe -m vahta.cli plan --days 14
.\env\Scripts\python.exe -m vahta.cli serve --open
```

<details>
<summary><strong>More commands and developer checks</strong></summary>

Append any command below to `python -m vahta.cli` in an activated virtual environment.

| Task | Commands |
|---|---|
| Check Twitch | `campaigns`, `channels "Rust"`, `inventory --rewards` |
| Manage the watchlist | `watchlist`, `watchlist-move "Rust" 1`, `watchlist-rm "Rust"` |
| Inspect availability | `scan`, `scan --loop`, `uptime --days 14` |
| Farm a single game | `watch "Rust"` |
| Manage rewards | `claim`, `history`, `history "Rust"` |
| Check bot configuration | `telegram` |
| Remove the saved Twitch token | `login --forget` |

Run each test file in its own process. Tests use fixtures and local services.

```powershell
Get-ChildItem tests/test_*.py | ForEach-Object {
    .\env\Scripts\python.exe $_.FullName
    if ($LASTEXITCODE -ne 0) { throw "Failed $($_.Name)" }
}
```

To check the interface across all 17 languages, install Chrome and Node.js, then run the [browser checks](tools/check_ui.cjs).

```powershell
npm install --prefix build/l10n playwright
node tools/check_ui.cjs
```

To build the Windows installer, install Inno Setup 6.5 or later with its language files.

```powershell
.\env\Scripts\python.exe -m pip install pyinstaller
.\env\Scripts\python.exe build.py
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer\vahta.iss
```

</details>

## Data and troubleshooting

Vahta stores history in SQLite. The default Windows data folder is `%LOCALAPPDATA%\Programs\Vahta\data`. For Docker, mount a persistent volume at `/data`. Keep `auth.json`, `telegram.json` and your panel password private.

| Symptom | First check |
|---|---|
| A game has no progress | Check account links in **Catalog** and whether an eligible channel is live. |
| Two campaigns overlap | Review **Schedule**. Bars can overlap because Vahta switches games when one has no eligible streams. |
| Twitch returns `PersistedQueryNotFound` | Check for a newer [release](https://github.com/ksenobeat/twitch_drops_farmer_vahta/releases/latest). Twitch may have changed a [query](vahta/constants.py). |

When [reporting an issue](https://github.com/ksenobeat/twitch_drops_farmer_vahta/issues), include your version, Windows or Docker setup and a short, redacted log excerpt. Look in `data/vahta.log` on Windows or `/data/logs/vahta.log` in Docker.

---

[MIT license](LICENSE) · [Releases](https://github.com/ksenobeat/twitch_drops_farmer_vahta/releases) · [Docker guide](deploy/README.en.md) · [Документация на русском](README.ru.md)
