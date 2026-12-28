"""Builds the exe edition: <App>.exe, no Python needed (maintainer only; publish_release runs it).

    python -m tools.build_exe      # -> dist/<zip_stem>-<version>-Windows.zip (+ the update files)

Uses PyInstaller (one folder, no console) from the app's .venv, installing it there first if
needed, with the app's packaging/exe_entry.py as the entry script. Unused Qt and OpenCV parts
(DEFAULT_TRIM + ReleaseInfo.trim) are deleted from the build. ReleaseInfo.shipped (data, docs) is
copied next to the exe; the player's own files are made there on the first start.

Besides the full zip, two smaller files for updates (appkit.exe_update):
  ...-Windows-files.json   every file of the build with its size and SHA-256, and which are in:
  ...-Windows-update.zip   everything outside _internal (the exe, which holds the app's code, and
                           the data) plus the _internal files that differ from the latest release.
An installed exe downloads the update zip when every file it lacks is in there, the full zip otherwise.

Every build runs `<App>.exe --selftest` and stops if it fails, and stops if a local-only module
(ReleaseInfo.local_only) got into the exe.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from . import exe_update, fetch
from .info import MANIFEST, AppInfo, ReleaseInfo, local_version, manifest_text, parse_version
from .make_release import git_ignored

PYINSTALLER = "pyinstaller==6.22.3"
# Never imported by the apps, but PyInstaller would pull them in through other packages.
DEFAULT_EXCLUDE = (
    "tkinter", "unittest", "pydoc", "pytest", "_pytest", "setuptools", "pip", "PyInstaller",
    "PySide6.QtNetwork", "PySide6.QtSvg", "PySide6.QtOpenGL", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.QtLabsStyleKit")
# Imported inside functions: listed so they're surely in.
DEFAULT_HIDDEN = ("appkit.exe_update", "appkit.self_update", "appkit.fetch")
# Windows OCR (winrt): imported inside functions by both apps.
WINRT_OCR = ("winrt.windows.media.ocr", "winrt.windows.globalization", "winrt.windows.graphics.imaging",
             "winrt.windows.storage.streams", "winrt.windows.foundation", "winrt.windows.foundation.collections")
# Left in _internal after PyInstaller and unused (globs relative to _internal).
DEFAULT_TRIM = (
    "PySide6/Qt6Network.dll", "PySide6/Qt6Svg.dll", "PySide6/Qt6OpenGL.dll", "PySide6/Qt6Labs*.dll",
    "PySide6/Qt6Lottie*.dll", "PySide6/pyside6qml*", "PySide6/plugins/iconengines",
    "PySide6/plugins/imageformats/qsvg.dll", "PySide6/plugins/imageformats/qpdf.dll",
    "PySide6/plugins/imageformats/qicns.dll", "PySide6/plugins/imageformats/qtga.dll",
    "PySide6/plugins/imageformats/qtiff.dll", "PySide6/plugins/imageformats/qwbmp.dll",
    "PySide6/plugins/imageformats/qgif.dll",
    "PySide6/plugins/platforms/qminimal.dll", "PySide6/plugins/platforms/qoffscreen.dll",
    "PySide6/plugins/platforms/qdirect2d.dll")
# Must be in every build, or the exe can't start.
DEFAULT_REQUIRED = ("_internal/PySide6/plugins/platforms/qwindows.dll", "VERSION")


def work_dir(app: AppInfo) -> Path:
    return app.root / "build" / "exe"


def exe_stem(app: AppInfo) -> str:
    return Path(app.exe_name).stem


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print(f"Installing {PYINSTALLER} into this environment...", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", PYINSTALLER],
                       check=True)


def version_file(app: AppInfo, rel: ReleaseInfo, ver: str) -> Path:
    """Name, version and icon in the exe's Properties > Details (and for antivirus heuristics)."""
    nums = (list(parse_version(ver)) + [0])[:4]
    tup = ", ".join(map(str, nums))
    product = rel.product_name.replace('"', "'")
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({tup}), prodvers=({tup}), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{rel.company}'),
      StringStruct('FileDescription', "{product}"),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{exe_stem(app)}'),
      StringStruct('OriginalFilename', '{app.exe_name}'),
      StringStruct('ProductName', "{product}"),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    p = work_dir(app) / "version_info.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def run_pyinstaller(app: AppInfo, rel: ReleaseInfo, ver: str) -> Path:
    work = work_dir(app)
    dist = work / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
           "--onedir", "--windowed", "--name", exe_stem(app),
           "--icon", str(app.root / rel.icon),
           "--version-file", str(version_file(app, rel, ver)),
           "--distpath", str(dist), "--workpath", str(work / "work"), "--specpath", str(work),
           "--paths", str(app.root),
           "--noupx"]
    for src, dest in rel.add_data:
        cmd += ["--add-data", f"{app.root / src};{dest}"]
    for m in (*rel.local_only, *DEFAULT_EXCLUDE, *rel.exclude_modules):
        cmd += ["--exclude-module", m]
    for m in (*DEFAULT_HIDDEN, *rel.hidden):
        cmd += ["--hidden-import", m]
    cmd.append(str(app.root / "packaging" / "exe_entry.py"))
    print("Running PyInstaller (a minute or two)...", flush=True)
    subprocess.run(cmd, cwd=app.root, check=True)
    return dist / exe_stem(app)


def bundled_modules(app: AppInfo) -> str:
    """The table of Python modules PyInstaller put into the exe (its PYZ archive)."""
    tocs = list((work_dir(app) / "work" / exe_stem(app)).glob("PYZ-*.toc"))
    return "\n".join(t.read_text(encoding="utf-8", errors="replace") for t in tocs)


def check_local_only(app: AppInfo, rel: ReleaseInfo) -> None:
    toc = bundled_modules(app)
    if not toc:
        raise SystemExit("can't find PyInstaller's module list to check for local-only files")
    leaked = [m for m in rel.local_only if f"'{m}'" in toc]
    if leaked:
        raise SystemExit(f"local-only modules got into the exe: {', '.join(leaked)}")


def size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def trim(rel: ReleaseInfo, built: Path) -> int:
    internal = built / "_internal"
    freed = 0
    for pattern in (*DEFAULT_TRIM, *rel.trim):
        for p in sorted(internal.glob(pattern)):
            if p.exists():
                freed += size(p)
                shutil.rmtree(p) if p.is_dir() else p.unlink()
    return freed


def add_shipped(app: AppInfo, rel: ReleaseInfo, built: Path) -> list[str]:
    """Copies the data and docs next to the exe; returns their paths (for MANIFEST.txt)."""
    picked = sorted({p for pat in rel.shipped for p in app.root.glob(pat) if p.is_file()})
    ignored = git_ignored(app.root, picked) if picked else set()
    rels = []
    for p in picked:
        if p in ignored:
            continue
        name = p.relative_to(app.root).as_posix()
        (built / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, built / name)
        rels.append(name)
    shutil.copy2(app.root / "VERSION", built / "VERSION")
    # What this version ships besides the program, so an update can remove files a later one drops.
    (built / MANIFEST).write_text(manifest_text(rels), encoding="utf-8")
    return rels


def selftest(app: AppInfo, built: Path) -> None:
    """Runs the built exe's --selftest: the parts that only fail inside an exe (a DLL or module
    left out) are checked."""
    r = subprocess.run([str(built / app.exe_name), "--selftest"], capture_output=True, text=True, timeout=120)
    out = (r.stdout + r.stderr).strip()
    print(out or f"selftest: no output (exit code {r.returncode})", flush=True)
    if r.returncode != 0 or "selftest: ok" not in out:
        raise SystemExit("the built exe failed its self-test")


def fingerprints(built: Path) -> dict[str, list]:
    """{"_internal/cv2/...": [size, sha256], ...} for every file of the build (the same hash the
    installed exe checks its files with)."""
    return {p.relative_to(built).as_posix(): [p.stat().st_size, exe_update.sha256(p)]
            for p in sorted(built.rglob("*")) if p.is_file()}


def previous_files(app: AppInfo) -> dict | None:
    """The file list of the latest published release, to leave unchanged libraries out of the update."""
    try:
        latest = fetch.latest(app)
        if not latest or not latest.get("files_url"):
            return None
        return exe_update.fetch_file_list(app, latest["files_url"],
                                          expected_size=latest.get("files_size") or 0,
                                          expected_digest=latest.get("files_digest") or "")["files"]
    except Exception as e:
        print(f"(No file list from the last release: {e}. The update zip holds the exe and data only.)", flush=True)
        return None


def patch_names(files: dict[str, list], prev: dict | None) -> list[str]:
    """What goes in the update zip: everything outside _internal, plus what changed inside it."""
    # Without the last release's list nothing in _internal is known to have changed: the update zip
    # is then the exe and data, and installs that lack anything else get the full zip.
    return sorted(n for n, fp in files.items()
                  if not n.startswith("_internal/") or (prev is not None and prev.get(n) != fp))


def write_zip(app: AppInfo, out: Path, built: Path, names) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n in names:
            z.write(built / n, f"{app.zip_top}/{n}")


def build(app: AppInfo, rel: ReleaseInfo, out_dir: Path | None = None) -> list[Path]:
    """Builds the exe edition; returns [full zip, update zip, file list] for the release."""
    if sys.platform != "win32":
        raise SystemExit("the exe can only be built on Windows")
    ver = local_version(app.root)
    ensure_pyinstaller()
    built = run_pyinstaller(app, rel, ver)
    check_local_only(app, rel)
    freed = trim(rel, built)
    add_shipped(app, rel, built)
    missing = [r for r in (app.exe_name, *DEFAULT_REQUIRED, *rel.exe_required) if not (built / r).exists()]
    if missing:
        raise SystemExit(f"the build is missing: {', '.join(missing)}")
    print(f"Trimmed {freed / 1e6:.0f} MB; the {built.name} folder is {size(built) / 1e6:.0f} MB", flush=True)
    selftest(app, built)

    dist = out_dir or app.root / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    stem = f"{app.zip_stem}-{ver}"
    files = fingerprints(built)
    out = dist / f"{stem}{fetch.EXE_ZIP_SUFFIX}"
    write_zip(app, out, built, files)
    print(f"-> {out.name}: {out.stat().st_size / 1e6:.0f} MB", flush=True)
    names = patch_names(files, previous_files(app))
    patch = dist / f"{stem}{fetch.PATCH_ZIP_SUFFIX}"
    write_zip(app, patch, built, names)
    lst = dist / f"{stem}{fetch.FILES_SUFFIX}"
    lst.write_text(json.dumps({"version": ver, "files": files, "update_zip": names}), encoding="utf-8")
    print(f"-> {patch.name}: {patch.stat().st_size / 1e6:.1f} MB ({len(names)} of {len(files)} files), "
          f"{lst.name}", flush=True)
    return [out, patch, lst]


def main(app: AppInfo, rel: ReleaseInfo) -> int:
    build(app, rel)
    return 0
