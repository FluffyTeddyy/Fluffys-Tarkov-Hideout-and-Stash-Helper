"""Build the Python edition's release zip (maintainer tool; tools.publish_release runs it).

    python -m tools.make_release        # -> dist/Tarkov-Hideout-Helper-<version>-Python.zip

What goes in: the include list in tools/release_config.py, minus every file git ignores and the
maintainer tools. Left out: .venv and the downloaded data (setup.bat and the app fetch those), the
tests and their screenshots, your config.json / state.json. The code is shared with other apps:
appkit/make_release.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from appkit import make_release  # noqa: E402
from tools.release_config import APP, RELEASE  # noqa: E402

TOP = APP.zip_top  # folder name inside the zip


def files() -> list[Path]:
    return make_release.files(APP, RELEASE)


def build(out_dir: Path | None = None) -> Path:
    return make_release.build(APP, RELEASE, out_dir)


if __name__ == "__main__":
    sys.exit(make_release.main(APP, RELEASE))
