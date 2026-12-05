# Teddy's Tarkov Hideout Helper

Press a key in the hideout and it reads the upgrade window on screen: which station, which level,
and how many of each required item you have. It keeps a per-station view like the game's and a
combined **shopping list** of everything still missing.

Unofficial fan tool; not affiliated with Battlestate Games.

## Install

Needs Windows 10/11 and [Python 3.12](https://www.python.org/downloads/) (3.13 works too).

1. Download the zip from the latest
   [release](https://github.com/FluffyTeddyy/Teddys-Tarkov-Hideout-Helper/releases/latest)
   and unzip it anywhere.
2. Double-click `run.bat`. The first start sets itself up: it downloads about 150 MB of packages
   into a `.venv` folder next to it (about 210 MB on disk once unused parts are trimmed).
   After that it starts right away.

**Updates are automatic**: each start of `run.bat` checks GitHub (about a second, skipped when
offline) and installs a newer release first. Your progress (`state.json`), settings
(`config.json`) and downloaded data are never touched. To turn it off, add
`"check_for_app_updates": false` to `config.json`. (A `git clone` doesn't update itself; use
`git pull`.)

To uninstall, delete the folder.

## Use

1. Start `run.bat`.
2. In Tarkov, go to the hideout, click a station and open its upgrade window
   ("LEVEL 03 UPGRADE REQUIREMENTS").
3. Press **F9**. You hear a beep. If the game runs borderless/windowed, a short note also shows
   at the top of the screen.
4. Do that for each station. Each press also reads the station bar at the bottom of the screen
   ("Lavatory 02", "Medstation 02"...), so stations you don't open still get their level.

In the window:

- **Stations**: the next level's items per station: `have/need`, ✓/✗, FIR badge for
  Found-in-Raid items, and what else it needs (other stations, trader loyalty, skills).
  The level picker lets you fix or set a level by hand.
- **Shopping list**: every item still needed, added up across stations, minus what you have.
  The buttons at the top switch between **All items** and **Found in raid only**.
  Turn on **+ Later upgrades** to count every level you haven't built, not just the next one.
  **List / Grid** (on the right) switches between detailed rows and compact tiles; hover a tile to
  see its full name and which stations need it.
- **To scan**: which upgrade windows to open (as few as possible) so every "?" on the shopping list
  gets a count, with the unknown items each one shows. Click a station to jump to it. Items only
  later levels need are listed apart, since the game shows just the next level's window.
- **Upgrades in progress**: when a scan sees "Upgrading" (on the window or in the station bar), that
  station counts as the level being built, since its items are already handed in. It gets an
  "Upgrading" tag, and To scan lists it under *When done upgrading*. Setting the level by hand
  clears the tag; so does a scan after it's finished.
- **Search** (the box at the top): type any item to see whether you can sell it. It says
  *Safe to sell* when no upgrade you haven't built needs it, how many you can spare if you have more
  than you need, or which stations still want it. A red line lists quests that take it as a
  **Found in Raid** hand-in (items a quest doesn't need FIR you can just buy back later).
  Click a quest once you've finished it so it stops counting; click it again to undo.
- Scroll the mouse wheel over any item to correct how many you have (hold Shift for ×10).
- Right-click a station to hide it (e.g. one you don't care about).
- **Scan a screenshot…** reads a saved screenshot instead of the live screen.

## Notes

- The requirement lists come from [tarkov.dev](https://tarkov.dev) (PvE data; set `"mode": "regular"`
  in `config.json` for PvP). The data is refreshed at most twice a day and cached in `data/`, so it
  still works offline.
- The screen is only *read* (a screenshot plus Windows' built-in OCR). Nothing touches the game.
- Change the key in `config.json` (`"hotkey": "F9"`, e.g. `"ctrl+F9"`), then restart.
- Your progress is in `state.json`. The last screen it read is saved as `data/last_scan.jpg`,
  which is handy if a count was misread.

## Tests

```
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest tests
```

New versions are published with `python -m tools.publish_release "what changed"` (bumps
`VERSION`, builds the zip, pushes, and creates the GitHub release that everyone's `run.bat` picks up).
