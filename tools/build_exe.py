"""Build the exe edition: HideoutHelper.exe, no Python needed (maintainer tool; publish_release runs it).

    .venv\\Scripts\\python -m tools.build_exe      # -> dist/Tarkov-Hideout-Helper-<version>-Windows.zip (+ update files)

PyInstaller from this .venv (build from a .venv that setup.bat made), the unused Qt/OpenCV parts
removed, the exe's --selftest, then the full zip, the small update zip and the file list.
Settings: tools/release_config.py; the code is shared with other apps: appkit/build_exe.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from appkit import build_exe  # noqa: E402
from tools.release_config import APP, RELEASE  # noqa: E402


def build(out_dir: Path | None = None) -> list[Path]:
    return build_exe.build(APP, RELEASE, out_dir)


if __name__ == "__main__":
    sys.exit(build_exe.main(APP, RELEASE))
