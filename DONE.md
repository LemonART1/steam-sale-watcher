# Sale Watcher DONE

## What was built

A Windows desktop app (Python standard library only, local web UI in Edge via the ui-kit shell) that watches Steam prices for a wishlist or for manually added games and alerts in Telegram and in the window when a target is reached. The interface is English by default with an `EN / RU` switcher above the promo plate, all strings in `web/strings.js`.

Screens: watch list in the sidebar with thumbnails, current price and a "below target" badge, connect wishlist and add game forms, stats on top (games, below target now, last check), a Watchlist and a Deals now tab, the selected game card with cover, current and was price, discount badge, target summary, wrong currency warning, lowest recorded price and an SVG line chart of the recorded history, a target editor (price, discount %), and a settings section (store country from the built-in list, check interval 1 to 24 hours, global discount rule, optional Steam API key, Telegram token and chat id with a test message button). The first run shows an `.empty` state with "Connect wishlist" and "Add a game" buttons. A private wishlist shows a steps card (open profile privacy, set profile public, or add an API key).

## Commands run and their output

Tests (fixtures and a fake fetcher with a fake clock, no Steam and no Telegram traffic):

```
$env:PYTHONPATH="src"
python -m unittest discover -s tests -v
...
Ran 21 tests in 0.607s
OK
```

The 21 tests cover: profile and store link parsing, wishlist fixture parsing and the private wishlist code, price overview and basic info parsing including empty data for free games, price batching in chunks of 40 (85 games make 3 requests), the 1.5 second rate limit and 429 retries with substituted clocks, price rule, discount rule, both rules, the global rule applying to wishlist games only, a target in another currency never matching after a country change, currency aware lowest seen merging, notification suppression at the same price level and re-alerting at a lower price, one full fixture check sending exactly one Telegram message and a second pass sending none, a Telegram failure not crashing the check, `--check` on demo data printing a summary without opening a window, atomic config writes leaving no temporary files, history surviving a reload, the bot token, chat id, API key and SteamID never appearing in the view payload, `en` and `ru` string parity, and the server answering 403 without a token.

Build and exe verification:

```
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
...
Built G:\Projects\GitHub\steam-sale-watcher\dist\SaleWatcher and G:\Projects\GitHub\steam-sale-watcher\dist\SaleWatcher-v1.0-win64.zip
BUILD_EXIT=0

.\dist\SaleWatcher\SaleWatcher.exe --serve-only --demo
page_status=200

.\dist\SaleWatcher\SaleWatcher.exe --check --demo
checked=8 deals=5 notified=0 telegram_error=False
check_exit=0
```

The archive is 12575087 bytes. The demo `deals=5` matches the five "below target" badges on the screenshot.

Screenshots were taken with the hidden headless Edge (`--serve-only --demo`) at 1200x780 in English and Russian. What I saw and fixed:

- Sidebar game names were ellipsized to three letters because the price and the badge shared the item row. The badge moved under the price inside the item meta, after which full names fit.
- The connect and add buttons in the sidebar were stacked and unstyled because their CSS class was missing in this app stylesheet. They are now a two button row again, with smaller font so the Russian labels fit; the Russian wishlist button label was shortened to "Wishlist" because the long form was clipped.
- The last check date used the store country locale, so the English window showed a Ukrainian month abbreviation. Dates now follow the interface language, prices keep the country currency formatting.
- The chart min and max labels overlapped the first point. The plot area now starts right of a wider label gutter.
- The promo plate at the bottom of the sidebar is visible again after compacting the watch items.

## Decisions made along the way

- Targets store the entered amount as minor units together with their currency code. After a country change a mismatched target is flagged "other currency", stays inactive and is shown with a warning in the card until the user recalculates it. The price rule also checks that the current price currency equals the country currency, so a stale price from the old country cannot match.
- The global discount rule applies to wishlist sourced games without their own discount target. Manual games need their own rule, stated in the README and in the card hint.
- Telegram messages are plain text (no parse mode), built from the game name, both prices and the percent, plus the store link. A failed send leaves the notified level unchanged, so the next check retries the same alert; a successful send records the notified price per currency.
- History keeps at most the newest 400 points per game. "Lowest I have seen" only compares points in the current currency.
- While the window is open a scheduler thread runs a check when the interval elapses. The `--check` mode runs one pass with no window for the Task Scheduler; the program never creates the scheduled task itself, and both READMEs contain the `schtasks` example.
- Countries are one constant list (`COUNTRIES` in `core.py`) with currency, minor exponent (JPY, KRW and HUF have 0) and locale per country, used for formatting in the page via `Intl.NumberFormat` instead of a Python formatter.
- Secrets (Telegram token and chat id, Steam API key, SteamID) live only in `%LOCALAPPDATA%\sale-watcher\config.json`. Page payloads expose booleans such as Telegram on/off, never the values, and error codes never embed request URLs, which a test verifies explicitly for a token looking string.
- `TASK.md` is gitignored: it is the work order for this build, not part of the product.

## What was NOT verified on live Steam and live Telegram

Everything below needs real accounts, a real bot and real network, which were intentionally not used in this pass. The live check is left for the reviewer:

- Resolving a real vanity name and reading a real wishlist, including what Steam really returns for a private profile with and without an API key.
- Real `price_overview` batches at 40 ids per request, real empty data cases in a chosen region, and real 429 behaviour under the 1.5 second throttle.
- Real `basic` info and cover downloads for a long wishlist, and how long a full first check takes at that throttle.
- Creating a bot with BotFather and really delivering messages to a real chat id, including BotFather token formats and Telegram error answers (blocked bot, wrong chat id).
- The `--check` mode against the scheduler on a real machine (logon type, working directory, permissions on the config folder).
- Opening the store page from the card in a real browser.

## Known limitations

- History starts when the program first checks. Prices from before installation are not reconstructed, and the card says so.
- No alerts outside Telegram and this window, no Task Scheduler auto setup, no countries outside the built-in list, and targets in another currency stay inactive until edited by hand. Both READMEs state this.
- The window mode itself was not opened on screen, per the no-window rule; the same page was verified through `--serve-only` in headless Edge, from source and from the built exe.
- Multi page or large wishlists were not timed on a live account; batching and the throttle are covered by tests, wall clock behaviour at hundreds of games is not.
