"""PyInstaller's entry script for HideoutHelper.exe (tools/build_exe.py).

    HideoutHelper.exe                    the helper, like `python -m hideouthelper`
    HideoutHelper.exe --finish-update ... a new version installing itself (appkit.exe_update)
    HideoutHelper.exe --selftest         checks the build (tools/build_exe.py runs it)

The dispatch is shared with other apps (appkit/exe_entry.py); the selftest is the helper's own.
"""
import sys

from appkit import exe_entry
from hideouthelper.appinfo import APP


def selftest() -> int:
    """The parts that only fail inside an exe (a DLL or module left out), checked without the game."""
    import cv2
    import mss  # noqa: F401  (screenshots)
    import numpy as np
    from PySide6.QtWidgets import QApplication

    from hideouthelper.ocr import WindowsOcr
    QApplication([])
    problems = exe_entry.qt_image_problems(("png", "ico", "jpg"))
    img = np.zeros((90, 760, 3), np.uint8)
    cv2.putText(img, "Graphics card", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (235, 235, 235), 3)
    try:
        text = " ".join(line.text for line in WindowsOcr().read(img)).lower()
        if "graphics" not in text:
            problems.append(f"OCR read {text!r}")
    except Exception as e:
        problems.append(f"OCR: {e!r}")
    try:
        import hideouthelper.app  # noqa: F401  (every module of the app is in)
    except Exception as e:
        problems.append(f"app: {e!r}")
    return exe_entry.report(problems)


def main() -> int:
    from hideouthelper.app import main as helper
    return helper()


if __name__ == "__main__":
    sys.exit(exe_entry.run(APP, main, selftest))
