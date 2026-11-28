"""Deletes the parts of the installed packages this app never uses (about 150 MB): Qt's QML/Quick
engine, Qt Designer and other tools, translations, the software OpenGL renderer, and OpenCV's video
codec. The app only needs Qt Core/Gui/Widgets and OpenCV's image functions.

setup.bat runs this after installing. Safe to run again; reinstalling the packages undoes it.
Run with --dry-run to only list what would go.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

SITE = Path(sys.prefix) / "Lib" / "site-packages"

# relative to site-packages; globs allowed
REMOVE = [
    # Qt: everything QML / Qt Quick
    "PySide6/qml", "PySide6/Qt6Quick*.dll", "PySide6/Qt6Qml*.dll", "PySide6/Qt6LabsStyleKit.dll",
    "PySide6/QtQuick*.pyd", "PySide6/QtQml*.pyd", "PySide6/Qt6QuickControls2*.dll",
    # Qt tools and their libraries
    "PySide6/*.exe", "PySide6/Qt6Designer*.dll", "PySide6/QtDesigner.pyd", "PySide6/Qt6Help.dll",
    "PySide6/QtHelp.pyd", "PySide6/Qt6UiTools.dll", "PySide6/QtUiTools.pyd",
    "PySide6/Qt6ShaderTools.dll", "PySide6/Qt6Pdf*.dll", "PySide6/QtPdf*.pyd",
    "PySide6/Qt6Concurrent.dll", "PySide6/QtConcurrent.pyd",
    "PySide6/QtOpenGL*.pyd", "PySide6/Qt6OpenGLWidgets.dll",
    "PySide6/QtSql.pyd", "PySide6/Qt6Sql.dll", "PySide6/QtTest.pyd", "PySide6/Qt6Test.dll",
    "PySide6/QtXml.pyd", "PySide6/Qt6Xml.dll", "PySide6/QtDBus.pyd", "PySide6/Qt6DBus.dll",
    "PySide6/QtSvgWidgets.pyd", "PySide6/Qt6SvgWidgets.dll",
    "PySide6/QtStateMachine.pyd", "PySide6/Qt6StateMachine.dll",
    "PySide6/QtPrintSupport.pyd", "PySide6/Qt6PrintSupport.dll",
    # software OpenGL fallback (the app draws plain widgets)
    "PySide6/opengl32sw.dll", "PySide6/d3dcompiler_47.dll",
    # developer files
    "PySide6/translations", "PySide6/metatypes", "PySide6/typesystems", "PySide6/include",
    "PySide6/glue", "PySide6/scripts", "PySide6/resources", "PySide6/doc", "PySide6/examples",
    "PySide6/*.pyi", "shiboken6/*.pyi",
    "PySide6/plugins/qmltooling", "PySide6/plugins/designer", "PySide6/plugins/qmllint",
    "PySide6/plugins/scenegraph", "PySide6/plugins/sqldrivers", "PySide6/plugins/generic",
    "PySide6/plugins/networkinformation", "PySide6/plugins/tls", "PySide6/plugins/assetimporters",
    # OpenCV: video reading/writing
    "cv2/opencv_videoio_ffmpeg*.dll", "cv2/*.pyi", "cv2/**/*.pyi",
]


def size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main() -> int:
    dry = "--dry-run" in sys.argv
    total = 0
    for pattern in REMOVE:
        for p in sorted(SITE.glob(pattern)):
            n = size(p)
            total += n
            if dry:
                print(f"{n / 1e6:7.1f} MB  {p.relative_to(SITE)}")
                continue
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    p.unlink()
                except OSError:
                    pass
    print(f"{'Would free' if dry else 'Freed'} {total / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
