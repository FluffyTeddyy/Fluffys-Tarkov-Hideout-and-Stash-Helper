"""Update the helper itself from GitHub releases. run.bat runs this before every start.

    python -m tools.self_update            # check, and update if a newer release is out
    python -m tools.self_update --check    # only say whether one is out

One small request to GitHub (about a second; skipped quietly when offline). If the latest release
is newer than the VERSION file here, its Python zip is downloaded and copied over this folder.
Your own files are never touched: config.json, state.json (your progress) and its backups, the
.venv and the downloaded data. If requirements.txt changed, the packages are updated too. Anything
going wrong leaves the current version in place. A git checkout isn't updated (git does that).

The updater itself is shared with other apps: appkit/self_update.py (see appkit/SOURCE.txt).
Turn it off with "check_for_app_updates": false in config.json.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from appkit import self_update
    from hideouthelper.appinfo import APP
    return self_update.main(APP)


if __name__ == "__main__":
    sys.exit(main())
