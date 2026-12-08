"""The Python edition's updater: the app's run.bat runs `python -m tools.self_update` before every
start, and that calls main() here.

One small request to GitHub (about a second; skipped quietly when offline). If the latest release
is newer than the VERSION file, its Python zip (make_release) is downloaded, unpacked into a
temporary folder and copied over the install. The player's own files (AppInfo.keep: settings,
progress, downloads, logs) are never touched. Files an older version shipped (its MANIFEST.txt)
that the new one doesn't are removed. If requirements.txt changed, the packages are updated too.
Anything going wrong leaves the current version in place: the app always starts.

A git checkout (the developer's copy) is never updated over the top: git does that.
Turned off with "check_for_app_updates": false in config.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.error
from pathlib import Path

from . import fetch
from .info import AppInfo, local_version, parse_version

MANIFEST = "MANIFEST.txt"  # the files the installed version shipped (written by make_release)


def enabled(app: AppInfo) -> bool:
    try:
        cfg = json.loads((app.root / "config.json").read_text(encoding="utf-8"))
        return cfg.get("check_for_app_updates", True) is not False
    except (OSError, ValueError):
        return True


def write_notes(path: Path, rel: dict) -> None:
    """What the release brought, for the app to show once it runs ("Updated to ...")."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": rel["version"], "notes": rel["notes"] or ""}), encoding="utf-8")


def kept(app: AppInfo, rel: str) -> bool:
    return any(rel == k or rel.startswith(k) for k in app.keep)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def apply_files(app: AppInfo, src: Path, root: Path, skip: tuple[str, ...] = ()) -> None:
    """Copies an unpacked release (src) over the install (root): every file but the player's own
    (app.keep) and `skip`; files the old version shipped (its MANIFEST.txt) that the new one
    dropped are removed."""
    def left_alone(rel: str) -> bool:
        return kept(app, rel) or any(rel == s or rel.startswith(s) for s in skip)

    new_files = [p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()]
    manifest = root / MANIFEST
    old_files = manifest.read_text(encoding="utf-8").split() if manifest.exists() else []
    for rel in new_files:
        if left_alone(rel):
            continue
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if app.copy_file:
            app.copy_file(rel, src / rel, dst)
        else:
            shutil.copy2(src / rel, dst)
    for rel in set(old_files) - set(new_files):  # shipped before, gone now
        if not left_alone(rel) and not fetch.unsafe(rel) and (root / rel).is_file():
            (root / rel).unlink()


def install_zip(app: AppInfo, zpath: Path, version: str, root: Path | None = None) -> None:
    """Copies a release's Python zip over root (see the module notes for what's kept)."""
    root = root or app.root
    work = Path(tempfile.mkdtemp(prefix=f"{app.package}_update_"))
    try:
        unpacked = work / "unpacked"
        fetch.safe_extract(zpath, unpacked)
        tops = [p for p in unpacked.iterdir() if p.is_dir()]
        src = tops[0] if len(tops) == 1 else unpacked
        if not (src / app.package / "__main__.py").exists() or not (src / "VERSION").exists():
            raise ValueError(f"the release zip doesn't look like {app.name}")

        req_before = _sha(root / "requirements.txt")
        apply_files(app, src, root)
        if _sha(root / "requirements.txt") != req_before and (root / ".venv").exists():
            print("Updating Python packages...", flush=True)
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                                "--no-cache-dir", "-r", str(root / "requirements.txt")], check=False,
                               capture_output=True, text=True)  # no console when run windowless
            if (r.stdout or r.stderr).strip():
                print((r.stdout + r.stderr).strip(), flush=True)
            if app.after_pip:
                subprocess.run([sys.executable, *app.after_pip], cwd=str(root), check=False,
                               capture_output=True, text=True)
        print(f"Updated to {version}.", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install(app: AppInfo, zip_url: str, version: str) -> None:
    work = Path(tempfile.mkdtemp(prefix=f"{app.package}_download_"))
    try:
        zpath = work / "release.zip"
        fetch.download(app, zip_url, zpath, timeout=60)
        install_zip(app, zpath, version)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def update(app: AppInfo, check_only: bool = False) -> int:
    """Checks for a newer release and installs it (or only says so). Always returns 0: the app
    starts whatever happens here."""
    if not app.repo or not enabled(app):
        return 0
    if (app.root / ".git").exists() and not check_only:
        return 0  # a git checkout (the developer's copy) is updated with git, not over the top
    mine = local_version(app.root)
    try:
        rel = fetch.latest(app)
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"(Couldn't check for {app.name} updates: {getattr(e, 'reason', e)}. Starting as is.)", flush=True)
        return 0
    if not rel or parse_version(rel["version"]) <= parse_version(mine):
        print(f"{app.name} {mine} is up to date.", flush=True)
        return 0
    if not rel["zip_url"]:
        print(f"{app.name} {rel['version']} is out (you have {mine}), but without the Python edition's zip.",
              flush=True)
        return 0
    print(f"A new version of {app.name} is out: {rel['version']} (you have {mine}).", flush=True)
    if rel["notes"]:
        print("  " + rel["notes"].replace("\n", "\n  ")[:800], flush=True)
    if check_only:
        return 0
    try:
        print("Downloading and installing it...", flush=True)
        install(app, rel["zip_url"], rel["version"])
        if app.notes_file:  # the app shows these once ("Updated to ..."): there may be no console to read them
            try:
                write_notes(app.root / app.notes_file, rel)
            except OSError:
                pass
    except Exception as e:  # never stop the app from starting
        print(f"Update failed ({e}). Starting the current version; it will try again next time.", flush=True)
    return 0


def main(app: AppInfo, argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only report, don't install")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    return update(app, args.check)
