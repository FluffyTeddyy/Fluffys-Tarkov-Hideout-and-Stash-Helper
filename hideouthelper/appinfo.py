"""What the shared update code (appkit/, see appkit/SOURCE.txt) needs to know about the helper.
Light on purpose: tools.self_update imports this before the app (no Qt, no OpenCV)."""
from __future__ import annotations

import sys
from pathlib import Path

from appkit import AppInfo

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent  # = data.ROOT

APP = AppInfo(
    name="Hideout Helper",
    package="hideouthelper",
    repo="FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper",  # was Teddys-Tarkov-Hideout-Helper (GitHub redirects)
    root=ROOT,
    exe_name="HideoutHelper.exe",
    zip_top="Tarkov-Hideout-Helper",
    zip_stem="Tarkov-Hideout-Helper",
    # Never overwritten or removed by an update: settings, progress (state.json and its backups),
    # the .venv, downloaded data, the log.
    keep=("config.json", "state.json", "state.", ".venv/", "data/", "hideouthelper.log", ".git/", "dist/"),
    log_file="hideouthelper.log",
    still_running="Is the Hideout Helper still open in another window? Close it there",
    files_stay="your progress in state.json stays",
    first_zip_before="1.3.0",
    skip_flag_after="1.2.0",  # 1.3.0, the first exe edition, knows --skip-update
    after_pip=("-I", "tools/slim.py"),  # drop the unused Qt/OpenCV parts again
)
