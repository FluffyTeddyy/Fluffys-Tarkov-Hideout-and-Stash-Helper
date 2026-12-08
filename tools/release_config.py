"""What goes into a release (maintainer only): the Python zip's files (make_release) and the exe
build's settings (build_exe). The shared code that uses it is in appkit/ (see appkit/SOURCE.txt)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from appkit import ReleaseInfo  # noqa: E402
from appkit.build_exe import WINRT_OCR  # noqa: E402
from hideouthelper.appinfo import APP  # noqa: E402
from tools import slim  # noqa: E402

__all__ = ["APP", "RELEASE"]  # the tools import APP from here too

RELEASE = ReleaseInfo(
    include=("hideouthelper/*.py", "hideouthelper/assets/*", "tools/*.py", "setup.bat", "run.bat",
             "requirements.txt", "README.md", "VERSION"),
    required=("hideouthelper/app.py", "setup.bat", "run.bat"),
    exclude_names=("make_icon.py",),  # on top of appkit's maintainer tools
    product_name="Fluffy's Tarkov Hideout & Stash Helper",
    icon="hideouthelper/assets/icon.ico",
    add_data=(("hideouthelper/assets", "hideouthelper/assets"),),
    shipped=("README.md",),  # next to the exe; config.json, state.json and data/ are made on the first start
    exe_required=("_internal/PySide6/plugins/imageformats/qico.dll", "_internal/hideouthelper/assets/icon.ico",
                  "_internal/cv2", "_internal/winrt"),
    hidden=WINRT_OCR,
    # The same unused Qt and OpenCV parts tools/slim.py deletes from the .venv.
    trim=tuple(slim.REMOVE),
)
