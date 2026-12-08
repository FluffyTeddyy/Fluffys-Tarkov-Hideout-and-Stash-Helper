"""Publish a new version: everyone's helper installs it the next time they start it
(run.bat for the Python edition, HideoutHelper.exe for the exe edition).

    .venv\\Scripts\\python -m tools.publish_release "What changed"            # 1.2.3 -> 1.2.4
    .venv\\Scripts\\python -m tools.publish_release "What changed" --minor    # 1.2.3 -> 1.3.0
    .venv\\Scripts\\python -m tools.publish_release "What changed" --version 2.0.0

Bumps VERSION and the README's "Latest version" line, builds both editions (make_release,
build_exe), commits and pushes everything (`git add -A`: check `git status` first), and creates
the GitHub release, Python zip first. Needs Git and the GitHub CLI, signed in. --no-exe leaves the
exe edition out. The code is shared with other apps: appkit/publish_release.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from appkit import publish_release  # noqa: E402
from tools.release_config import APP, RELEASE  # noqa: E402

if __name__ == "__main__":
    sys.exit(publish_release.main(APP, RELEASE))
