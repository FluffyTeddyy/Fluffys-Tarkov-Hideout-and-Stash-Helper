<p align="center">
  <img src="docs/images/banner.png" alt="Fluffy's Tarkov Hideout & Stash Helper: know what to keep, what to sell, and what you still need for every hideout upgrade and quest" width="100%">
</p>

<p align="center">
  <a href="https://github.com/FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper/releases/latest"><img src="https://img.shields.io/github/v/release/FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper?label=download&color=d9b45a&style=for-the-badge" alt="Download the latest release"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-9fd8e3?style=for-the-badge" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Escape%20from%20Tarkov-PvE%20%26%20PvP-7fc97f?style=for-the-badge" alt="Escape from Tarkov PvE and PvP">
</p>

<p align="center"><sub>Latest version: 1.4.0, released December 2026</sub></p>

# Fluffy's Tarkov Hideout & Stash Helper

A free **Escape from Tarkov hideout tracker and stash helper** for Windows. Open a station's upgrade
window in the hideout, press **F9**, and it reads what you have and what you still need. Then it
answers the questions you ask yourself every time your stash is full:

- **What do I still need** for my hideout upgrades, added up across every station?
- **Can I sell this**, or will a hideout upgrade or a quest want it later? And what does it sell for?
- **Which quest items should I keep** because they have to be *Found in Raid* and can't be bought back?

No typing in your item counts, no spreadsheets, no alt-tabbing to the wiki.

<p align="center">
  <a href="https://github.com/FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper/releases/latest"><b>⬇ Download the latest version</b></a>
  &nbsp;·&nbsp; <a href="#install">How to install</a> &nbsp;·&nbsp; <a href="#faq">FAQ</a>
</p>

Unofficial fan tool, not affiliated with Battlestate Games.

## Features

### Keep it or sell it? Search any item

Type any item in the game. It tells you whether **your hideout still needs it**, which upgrades
want it, or **how many you can spare**. A red line lists **quests that need it Found in Raid**, so you
don't sell the fabric you've been saving for Textile. Click a quest once you've handed it in and it
stops counting.

Click **₽ Flea price** on a result to see what it sells for: the 24-hour flea market average, the
cheapest offer right now, the price per stash slot, and which trader pays the most for it.

![Searching "fabric": Fleece is safe to sell for the hideout but needed Found in Raid for Textile - Part 2](docs/images/search-fabric.png)

### One shopping list for the whole hideout

Every item you still need, added up across all stations, minus what you already have. Switch between
**all items** and **Found in Raid only**, include **later upgrades** too, and use a compact grid or
detailed rows. Money (roubles, dollars, euros) is counted as well.

![Shopping list grid with every item still needed for all hideout upgrades](docs/images/shopping-list.png)

### Focus on the stations you're close to finishing

Click station icons to see only what *those* stations need. Stations at max level are greyed out.

![Shopping list narrowed to Heating and Weapon Rack](docs/images/shopping-list-stations.png)

### Found-in-Raid items for your quests

The **Quests** tab adds up every item your quests still want handed in *Found in Raid*, like the
hideout shopping list. Tick the quests you've done and set your level: it follows the quest chain,
so only the quests you can take now count, not ones at the end of the game. The quests before a
quest you tick count as done too. Enter your trader loyalty levels and Scav karma under **Traders**
to have those checked as well.

### Reads the game for you: press F9

Open a station's upgrade window in the hideout and press **F9**. It reads the station, the level
and every `have/need` count from the screen. The station bar at the bottom is read too, so it learns
the level of stations you didn't even open. Upgrades in progress ("Upgrading") are recognised.

![The in-game Security level 3 upgrade window that F9 reads](docs/images/in-game-upgrade-window.jpg)

### Every station at a glance

Each station's next level like in the game: items, `have/need`, Found in Raid badges, and what else it
needs (other stations, trader loyalty, skills). Fix any count with the mouse wheel.

![Stations view with each hideout station's next upgrade requirements](docs/images/stations.png)

### Knows what it doesn't know

The **To scan** tab lists which upgrade windows to open (as few as possible) to fill in every `?` on
the shopping list.

![To scan tab listing which upgrade windows to open next](docs/images/to-scan.png)

## Install

Needs Windows 10 or 11. Nothing else to install.

1. Download **`Tarkov-Hideout-Helper-<version>-Windows.zip`** from the
   [latest release](https://github.com/FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper/releases/latest)
   (about 70 MB).
2. Unzip it anywhere you like, for example your Documents folder. Don't run it from inside the
   zip.
3. Open the `Tarkov-Hideout-Helper` folder and double-click **`HideoutHelper.exe`**.

The first time, Windows may say *"Windows protected your PC"* because the app isn't signed (signing
costs money every year). Click **More info**, then **Run anyway**. It only asks once.

Keep the `_internal` folder next to the exe; the app needs it. Your progress (`state.json`),
settings (`config.json`) and the downloaded tarkov.dev data (`data/`) are saved in the same folder.

**Updates are automatic**: each start checks GitHub (about a second, skipped when offline). When a
new version is out, a small window shows what changed while it downloads, and the helper restarts
on the new version. Your progress, settings and data are never touched. To turn it off, add
`"check_for_app_updates": false` to `config.json`.

To uninstall, delete the folder.

### Alternative: run it with Python

If you'd rather run the source code, or the exe doesn't work for you: install
[Python 3.12](https://www.python.org/downloads/) (3.13 works too; tick *"Add python.exe to PATH"*
in the installer), then:

1. Download **`Tarkov-Hideout-Helper-<version>-Python.zip`** from the
   [latest release](https://github.com/FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper/releases/latest)
   and unzip it anywhere.
2. Double-click `run.bat`. The first start sets itself up: it downloads about 150 MB of packages
   into a `.venv` folder next to it (about 210 MB on disk once unused parts are trimmed).
   After that it starts right away.

`run.bat` updates itself the same way on every start. (A `git clone` doesn't update itself; use
`git pull`.)

## How to use

1. Start `HideoutHelper.exe` (or `run.bat` in the Python edition).
2. In Tarkov, go to the hideout, click a station and open its upgrade window
   ("LEVEL 03 UPGRADE REQUIREMENTS").
3. Press **F9**. You hear a beep. If the game runs borderless/windowed, a short note also shows
   at the top of the screen.
4. Do that for each station. Each press also reads the station bar at the bottom of the screen
   ("Lavatory 02", "Medstation 02"...), so stations you don't open still get their level.

In the window:

- **Search** (the box at the top): type any item to see whether you can sell it. It says
  *None needed for hideout* when no upgrade you haven't built needs it, how many you can spare if
  you have more than you need, or which stations still want it. A red line lists quests that take it as a
  **Found in Raid** hand-in (items a quest doesn't need FIR you can just buy back later).
  Click a quest once you've finished it so it stops counting; click it again to undo.
  **₽ Flea price** adds the flea market's 24-hour average and cheapest offer, the price per slot
  and the best trader price (from tarkov.dev, checked again at most every 20 minutes).
- **Stations**: the next level's items per station: `have/need`, ✓/✗, FIR badge for
  Found-in-Raid items, and what else it needs (other stations, trader loyalty, skills).
  The level picker lets you fix or set a level by hand.
- **Shopping list**: every item still needed, added up across stations, minus what you have.
  The buttons at the top switch between **All items** and **Found in raid only**.
  Turn on **+ Later upgrades** to count every level you haven't built, not just the next one.
  The station icons next to it narrow the list to the stations you pick (click several to combine
  them; **All** shows every station again). Faded icons are stations at their max level.
  **List / Grid** (on the right) switches between detailed rows and compact tiles; hover a tile to
  see its full name and which stations need it.
- **To scan**: which upgrade windows to open (as few as possible) so every "?" on the shopping list
  gets a count, with the unknown items each one shows. Click a station to jump to it. Items only
  later levels need are listed apart, since the game shows just the next level's window.
- **Quests**: the quests that take Found-in-Raid items. Set **Your level** and your side (USEC or
  BEAR) at the top. **Items to find** adds up what the quests you can take now still need (a gold
  note says when your hideout needs the same item Found in Raid too); quests that take *any one of*
  several items are listed below it. **Quest list** shows each quest with its items: tick the box
  once you've handed it in. Locked quests say what's missing ("finish Textile - Part 1", "reach
  level 42"); click a quest named there to mark it done. **+ Locked quests** counts them too.
  **Traders** opens a row where you enter each trader's loyalty level and your Scav karma (leave
  "?" for ones you don't want checked). Quests that unlock in a story chapter are always shown,
  since the app can't see the story. Click a quest's name to open its wiki page; click a quest
  under *Done* to undo it.
- **Upgrades in progress**: when a scan sees "Upgrading" (on the window or in the station bar), that
  station counts as the level being built, since its items are already handed in. It gets an
  "Upgrading" tag, and To scan lists it under *When done upgrading*. Setting the level by hand
  clears the tag; so does a scan after it's finished.
- Scroll the mouse wheel over any item to correct how many you have (hold Shift for ×10).
- Click an item's picture (here or in the search results) to open its page on the Tarkov wiki in
  your browser, e.g. to see which containers it's found in.
- Right-click a station to hide it (e.g. one you don't care about).
- **Scan a screenshot…** reads a saved screenshot instead of the live screen.

## FAQ

**Can I get banned for this?**
It never touches the game. It takes a screenshot (like a screen recorder or Discord does) and reads
it with the text recognition built into Windows. It doesn't read game memory, inject anything, or
press keys for you. Still, it's an unofficial tool: use it at your own risk.

**My antivirus or Windows warns about `HideoutHelper.exe`. Is it safe?**
The exe is built from the Python code in this repository with PyInstaller, and isn't signed.
Unsigned new apps get the "Windows protected your PC" screen, and PyInstaller apps are sometimes
flagged by mistake. If you'd rather not trust the exe, use the Python edition: it runs the same code
straight from the source files.

**Does it work in PvP?**
Yes. It uses the PvE requirement lists by default; set `"mode": "regular"` in `config.json` for PvP.

**Which resolutions work?**
Tested at 1920×1080, 1920×1200, 2560×1440 and 3840×2160. The game has to be in English.

**Does it track quests?**
Only the quests that need items handed in *Found in Raid*, so you know what to keep. It can't see
which quests you've finished: tick them on the **Quests** tab (or click a quest in the search results).
Which quest unlocks which comes from tarkov.dev and the Tarkov wiki. Trader loyalty levels and Scav
karma are checked once you enter them under **Traders**; quests that unlock in a story chapter are
always shown.

**Where does the data come from?**
Hideout, item and quest data come from [tarkov.dev](https://tarkov.dev), refreshed at most twice a
day and cached in `data/`, so it still works offline. Quest unlock rules missing there are read
from the [Tarkov wiki](https://escapefromtarkov.fandom.com) once a week. Flea prices come from tarkov.dev too, only
when you click **₽ Flea price**. Nothing about you is sent anywhere.

**The game counts look wrong. What now?**
Scroll the mouse wheel over the item to fix the count. The last screen it read is saved as
`data/last_scan.jpg`, which helps if you want to report a misread in the
[issues](https://github.com/FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper/issues).

## Notes

- Change the key in `config.json` (`"hotkey": "F9"`, e.g. `"ctrl+F9"`), then restart.
- Your progress is in `state.json` next to `HideoutHelper.exe` (or `run.bat`).
- Item, station and quest data: [tarkov.dev](https://tarkov.dev). Escape from Tarkov and its
  artwork belong to Battlestate Games.

## Tests

```
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest tests
```

New versions are published with `.venv\Scripts\python -m tools.publish_release "what changed"`
(bumps `VERSION`, builds the Python zip and the exe zip, pushes, and creates the GitHub release that
everyone's `HideoutHelper.exe` and `run.bat` pick up). `.venv\Scripts\python -m tools.build_exe`
builds just the exe edition into `dist/`.
