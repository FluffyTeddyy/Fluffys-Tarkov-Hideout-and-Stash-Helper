"""Build the exe edition: HideoutHelper.exe, no Python needed (maintainer tool; publish_release runs it).

    .venv\\Scripts\\python -m tools.build_exe      # -> dist/Tarkov-Hideout-Helper-<version>-Windows.zip

Uses PyInstaller (one folder, no console) from the project's .venv, installing it there first if
needed. Build from a .venv that setup.bat made: tools/slim.py has already removed the Qt and
OpenCV parts the app doesn't use, and the same list is applied to the build once more.
The zip holds Tarkov-Hideout-Helper/HideoutHelper.exe, its _internal folder and VERSION.
The player's config.json, state.json and data/ are created next to the exe on the first start.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import make_release, self_update, slim  # noqa: E402

PYINSTALLER = "pyinstaller==6.22.3"
NAME = "HideoutHelper"           # hideouthelper/exe_update.py expects HideoutHelper.exe
ZIP_SUFFIX = "-Windows.zip"      # tools/self_update.py tells the two release zips apart by this
WORK = ROOT / "build" / "exe"

# Never imported by the app, but PyInstaller would pull them in through other packages.
EXCLUDE = ["tkinter", "unittest", "pydoc", "pytest", "_pytest", "setuptools", "pip",
           "PySide6.QtNetwork", "PySide6.QtSvg", "PySide6.QtOpenGL", "PySide6.QtQml", "PySide6.QtQuick",
           "PySide6.QtLabsStyleKit"]
# Windows OCR: imported inside functions, listed so they're surely bundled.
HIDDEN = ["winrt.windows.media.ocr", "winrt.windows.globalization", "winrt.windows.graphics.imaging",
          "winrt.windows.storage.streams", "winrt.windows.foundation", "winrt.windows.foundation.collections"]
# Left in _internal after PyInstaller, unused by the app (on top of tools/slim.py's list).
EXTRA_REMOVE = [
    "PySide6/Qt6Network.dll", "PySide6/Qt6Svg.dll", "PySide6/Qt6OpenGL.dll", "PySide6/Qt6Labs*.dll",
    "PySide6/Qt6Lottie*.dll", "PySide6/Qt6Qml*.dll", "PySide6/Qt6Quick*.dll", "PySide6/pyside6qml*",
    "PySide6/plugins/tls", "PySide6/plugins/networkinformation", "PySide6/plugins/iconengines",
    "PySide6/plugins/imageformats/qsvg.dll", "PySide6/plugins/imageformats/qpdf.dll",
    "PySide6/plugins/imageformats/qicns.dll", "PySide6/plugins/imageformats/qtga.dll",
    "PySide6/plugins/imageformats/qtiff.dll", "PySide6/plugins/imageformats/qwbmp.dll",
    "PySide6/plugins/imageformats/qgif.dll",
    "PySide6/plugins/platforms/qminimal.dll", "PySide6/plugins/platforms/qoffscreen.dll",
    "PySide6/plugins/platforms/qdirect2d.dll", "PySide6/translations",
]
# Must still be there, or the exe can't start / show icons / read text.
REQUIRED = [f"{NAME}.exe", "_internal/PySide6/plugins/platforms/qwindows.dll",
            "_internal/PySide6/plugins/imageformats/qico.dll", "_internal/hideouthelper/assets/icon.ico",
            "_internal/cv2"]


def version() -> str:
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print(f"Installing {PYINSTALLER} into this environment...", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", PYINSTALLER],
                       check=True)


def version_file(ver: str) -> Path:
    """Name, version and icon in the exe's Properties > Details (and for antivirus heuristics)."""
    nums = (list(self_update.parse(ver)) + [0])[:4]
    tup = ", ".join(map(str, nums))
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({tup}), prodvers=({tup}), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'FluffyTeddyy'),
      StringStruct('FileDescription', "Fluffy's Tarkov Hideout & Stash Helper"),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{NAME}'),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('ProductName', "Fluffy's Tarkov Hideout & Stash Helper"),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    p = WORK / "version_info.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def run_pyinstaller(ver: str) -> Path:
    dist = WORK / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
           "--onedir", "--windowed", "--name", NAME,
           "--icon", str(ROOT / "hideouthelper" / "assets" / "icon.ico"),
           "--version-file", str(version_file(ver)),
           "--distpath", str(dist), "--workpath", str(WORK / "work"), "--specpath", str(WORK),
           "--paths", str(ROOT),
           "--add-data", f"{ROOT / 'hideouthelper' / 'assets'};hideouthelper/assets",
           "--noupx"]
    for m in EXCLUDE:
        cmd += ["--exclude-module", m]
    for m in HIDDEN:
        cmd += ["--hidden-import", m]
    cmd.append(str(ROOT / "packaging" / "exe_entry.py"))
    print("Running PyInstaller (a minute or two)...", flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)
    return dist / NAME


def trim(app: Path) -> int:
    internal = app / "_internal"
    freed = 0
    for pattern in slim.REMOVE + EXTRA_REMOVE:
        for p in sorted(internal.glob(pattern)):
            freed += slim.size(p)
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    return freed


def folder_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def build(out_dir: Path | None = None) -> Path:
    if sys.platform != "win32":
        raise SystemExit("the exe can only be built on Windows")
    ver = version()
    ensure_pyinstaller()
    app = run_pyinstaller(ver)
    freed = trim(app)
    shutil.copy2(ROOT / "VERSION", app / "VERSION")
    missing = [r for r in REQUIRED if not (app / r).exists()]
    if missing:
        raise SystemExit(f"the build is missing: {', '.join(missing)}")
    print(f"Trimmed {freed / 1e6:.0f} MB; {app.name} folder is {folder_size(app) / 1e6:.0f} MB", flush=True)

    dist = out_dir or ROOT / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    out = dist / f"{make_release.TOP}-{ver}{ZIP_SUFFIX}"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(app.rglob("*")):
            if p.is_file():
                z.write(p, f"{make_release.TOP}/{p.relative_to(app).as_posix()}")
    print(f"-> {out.name}: {out.stat().st_size / 1e6:.0f} MB", flush=True)
    return out


def main() -> int:
    build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
