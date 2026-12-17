[Русская версия](README.ru.md)

# Sale Watcher

Sale Watcher checks prices for games on your watch list every few hours and tells you in Telegram and in the window when a game reaches your price or discount. It works for any Steam country and currency, not just one.

![Sale Watcher main window](docs/screenshot.png)

## Run

Download the archive from the releases page, unpack it and run `SaleWatcher.exe`. The window opens in English, the `EN / RU` switcher in the sidebar switches immediately. Connect your wishlist or add games by appid or store link, set targets, and press "Check now".

From source, with Python 3.11 or newer, no dependencies to install:

```powershell
$env:PYTHONPATH = "src"
python -m salewatcher
```

Useful flags: `--demo` opens the window with invented games, prices and history and no network, `--serve-only` prints the local address and serves without a window, `--check` runs one pass without a window, prints a one line summary and exits (this is the mode for the Task Scheduler below).

## Connect the wishlist

The wishlist follows your profile privacy. If Steam returns nothing, the program shows these steps on screen:

1. Open steamcommunity.com and go to your profile.
2. Choose "Edit profile", then "Privacy settings".
3. Set "Profile" to Public.

Then try again. Alternatively, add your own Steam Web API key in the settings: the wishlist is then requested with the key and also works with a partly private profile. Names and covers come from the store `basic` info and are cached locally.

## Rules

Every game can have "price not above X" or "discount at least N%", or both (either condition alerts). Wishlist games without their own discount use the global rule from the settings, "any discount from N%" by default 50%. Manual games need their own rule.

Targets are stored together with the currency they were entered in. After a country change, targets from another currency are marked "other currency", stay inactive and never alert, until you recalculate them.

Prices are requested in batches of 40 with the `price_overview` filter, at most one Steam request per 1.5 seconds, with pauses and retries on 429. Free, unreleased and region blocked games simply have no price entry, which is a normal case. The "Deals now" tab lists every game that currently matches its rules, best discount first.

## Price history

Every check appends the current price to a local history file. The game card shows the lowest price ever recorded (per currency) and a line chart of exactly those recorded points. The program does not invent history it never saw: before the first checks there is nothing to draw, and prices from before you installed it are not reconstructed.

## Telegram alerts

Create a bot with BotFather (`/newbot`), then paste the bot token and your chat id into the settings and use "Send test message" to verify. The message contains the game name, the price now and before the discount, the percent and the store link, as plain text.

The same price level is never sent twice. If the price later drops lower, a new message goes out. If Telegram is unavailable, the check does not crash: the failure is shown in the window and the price level stays unnotified, so the next check retries.

## Check without the window (Task Scheduler)

While the window is open the program checks on its own every N hours (1 to 24, default 6). For checks without the window use the `--check` mode. The program never creates a scheduled task itself. To create one by hand, adapt the path to your unpacked folder:

```powershell
schtasks /create /tn "Sale Watcher check" /tr "\"C:\Games\SaleWatcher\SaleWatcher.exe\" --check" /sc hourly /mo 6
```

Run it once from a terminal first and confirm it prints a summary line without errors.

## Privacy

The bot token, chat id, Steam API key and SteamID are stored only in `%LOCALAPPDATA%\sale-watcher\config.json`. They never appear in logs, error texts, page responses or screenshots; the window shows only "Telegram on/off" style badges. Config and history are written atomically (temporary file plus replace). The Python side talks only to steamcommunity.com, api.steampowered.com, store.steampowered.com, the two steamstatic cover hosts and api.telegram.org with your own token. The page itself never goes to the internet.

Steam can change its response formats at any time. If a field disappears, that game simply gets no price for this pass and the next check tries again.

## What it cannot do

- No price history before you installed the program, and no prices from other shops or trackers.
- No alerts outside Telegram and this window (no email, no phone push beyond your Telegram bot).
- No automatic Task Scheduler setup: the `--check` mode is provided, creating the task is your manual step shown above.
- Countries outside the built-in list cannot be selected, and targets from another currency never alert until recalculated by hand.
- A game with no price in your region (free, unreleased or blocked) can be watched but never matches a price rule.

## Build

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

The script creates a virtual environment, builds `dist\SaleWatcher\SaleWatcher.exe` with PyInstaller and packs `dist\SaleWatcher-v1.0-win64.zip` with `LICENSE`, `THIRD_PARTY.md` and the license texts inside.

## Tests

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

Tests use hand written fixtures and a fake fetcher with a fake clock, so they never touch Steam or Telegram.
