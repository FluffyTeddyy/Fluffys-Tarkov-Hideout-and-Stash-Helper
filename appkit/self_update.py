"""The Python edition's updater: the app's run.bat runs `python -m tools.self_update` before every
start, and that calls main() here.

One small request to GitHub (about a second; skipped quietly when offline). If the latest release
is newer than the VERSION file, its Python zip (make_release) is downloaded, unpacked into a
temporary folder and copied over the install. The player's own files (AppInfo.keep: settings,
progress, downloads, logs) are never touched. Files an older version shipped (its MANIFEST.txt)
that the new one doesn't are removed. If requirements.txt changed, the packages are updated too.
Anything going wrong leaves the current version in place: the app always starts.

When the release has a small update (ReleaseInfo.python_update: ...-Python-files.json with every
file's size and SHA-256, and ...-Python-update.zip with the files changed since the release before)
and this install lacks nothing that isn't in it, only that zip is downloaded: the unchanged files
come from the install, each checked against the list. Otherwise, or if anything about the small
one doesn't add up, the full zip.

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

from . import exe_update, fetch
from .info import MANIFEST, AppInfo, local_version, parse_version  # MANIFEST: what the installed version shipped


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


def _copy_in(app: AppInfo, src: Path, root: Path, rel: str) -> None:
    dst = root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if app.copy_file:
        app.copy_file(rel, src / rel, dst)
    else:
        shutil.copy2(src / rel, dst)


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
        if not left_alone(rel):
            _copy_in(app, src, root, rel)
    for rel in set(old_files) - set(new_files):  # shipped before, gone now
        if not left_alone(rel) and not fetch.unsafe(rel) and (root / rel).is_file():
            (root / rel).unlink()


def _unpacked_top(zpath: Path, work: Path) -> Path:
    unpacked = work / "unpacked"
    fetch.safe_extract(zpath, unpacked)
    tops = [p for p in unpacked.iterdir() if p.is_dir()]
    return tops[0] if len(tops) == 1 else unpacked


def install_zip(app: AppInfo, zpath: Path, version: str, root: Path | None = None) -> None:
    """Copies a release's Python zip over root (see the module notes for what's kept)."""
    root = root or app.root
    work = Path(tempfile.mkdtemp(prefix=f"{app.package}_update_"))
    try:
        install_tree(app, _unpacked_top(zpath, work), version, root)
    finally:
        shutil.rmtree(work, ignore_errors=True)


LAST = ("requirements.txt", "VERSION")  # copied once the packages are in: a failed update is tried again


class PackagesFailed(RuntimeError):
    """pip couldn't install the new release's packages; the full zip wouldn't help."""


def install_tree(app: AppInfo, src: Path, version: str, root: Path) -> None:
    """Copies an unpacked release (src) over root, and updates the packages if requirements.txt
    changed. requirements.txt and VERSION go in last, so when the copy or pip fails the install
    still has its old VERSION and the next start installs the release again."""
    if not (src / app.package / "__main__.py").exists() or not (src / "VERSION").exists():
        raise ValueError(f"the release zip doesn't look like {app.name}")
    new_req = src / "requirements.txt"
    req_changed = new_req.exists() and _sha(new_req) != _sha(root / "requirements.txt")
    apply_files(app, src, root, skip=LAST)
    if req_changed and (root / ".venv").exists():
        print("Updating Python packages...", flush=True)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                            "--no-cache-dir", "-r", str(new_req)], check=False,
                           capture_output=True, text=True)  # no console when run windowless
        if (r.stdout or r.stderr).strip():
            print((r.stdout + r.stderr).strip(), flush=True)
        if r.returncode != 0:
            raise PackagesFailed("pip couldn't install the new Python packages")
        if app.after_pip:
            subprocess.run([sys.executable, *app.after_pip], cwd=str(root), check=False,
                           capture_output=True, text=True)
    for rel in LAST:
        if (src / rel).is_file():
            _copy_in(app, src, root, rel)
    print(f"Updated to {version}.", flush=True)


def install(app: AppInfo, zip_url: str, version: str,
            expected_size: int = 0, expected_digest: str = "") -> None:
    work = Path(tempfile.mkdtemp(prefix=f"{app.package}_download_"))
    try:
        zpath = work / "release.zip"
        fetch.download(app, zip_url, zpath, timeout=60,
                       expected_size=expected_size, expected_digest=expected_digest)
        install_zip(app, zpath, version)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------- the small update (ReleaseInfo.python_update) ----------
def small_update_list(app: AppInfo, rel: dict, root: Path) -> dict | None:
    """The release's file list if its small update zip has every file this install lacks, else None.
    The player's own files (keep) don't count: an update never touches them."""
    if not rel.get("py_patch_zip_url") or not rel.get("py_files_url"):
        return None
    lst = exe_update.fetch_file_list(app, rel["py_files_url"],
                                     expected_size=rel.get("py_files_size") or 0,
                                     expected_digest=rel.get("py_files_digest") or "")
    if parse_version(str(lst.get("version", ""))) != parse_version(rel["version"]):
        return None
    shipped = {n: fp for n, fp in lst["files"].items() if not kept(app, n)}
    missing = set(exe_update.files_needed(shipped, root)) - set(lst["update_zip"])
    if missing:
        print(f"(The small update lacks {len(missing)} file(s) this install needs: downloading everything.)",
              flush=True)
        return None
    return lst


def assemble_small(app: AppInfo, zpath: Path, lst: dict, root: Path, work: Path) -> Path:
    """The new version, put together in work: the small update zip plus the unchanged files from
    the install. Every file is checked against the release's list; returns the folder."""
    src = _unpacked_top(zpath, work)
    files = lst["files"]
    for n, (size, digest) in files.items():
        p = src / n
        if p.is_file():  # from the zip: must be exactly the listed file
            if not exe_update._same(p, size, digest):
                raise ValueError(f"{n} in the update zip isn't the listed file")
        elif not kept(app, n):  # unchanged: the install's copy, if it still is the listed file
            if not exe_update._same(root / n, size, digest):
                raise ValueError(f"{n} isn't the same here any more")
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / n, p)
    extra = [p for p in src.rglob("*") if p.is_file() and p.relative_to(src).as_posix() not in files]
    if extra:
        raise ValueError("the update doesn't match its file list")
    return src


def install_small(app: AppInfo, rel: dict, root: Path | None = None) -> bool:
    """Installs the release from its small update zip; False (nothing changed) when that can't be
    done, so the full zip is used. A problem after the download raises: the full zip then too."""
    root = root or app.root
    lst = small_update_list(app, rel, root)
    if lst is None:
        return False
    work = Path(tempfile.mkdtemp(prefix=f"{app.package}_update_"))
    try:
        zpath = work / "update.zip"
        size = rel.get("py_patch_zip_size") or 0
        print(f"Downloading the changed files ({size / 1e6:.1f} MB, "
              f"{len(lst['update_zip'])} of {len(lst['files'])})...", flush=True)
        fetch.download(app, rel["py_patch_zip_url"], zpath, timeout=60,
                       expected_size=size, expected_digest=rel.get("py_patch_zip_digest") or "")
        install_tree(app, assemble_small(app, zpath, lst, root, work), rel["version"], root)
        return True
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install_release(app: AppInfo, rel: dict) -> None:
    """The small update when it has everything this install lacks, the full Python zip otherwise."""
    try:
        if install_small(app, rel):
            return
    except PackagesFailed:
        raise  # the full zip has the same packages
    except Exception as e:  # whatever got copied, the full zip puts every file right
        print(f"(The small update didn't work: {e}. Downloading everything.)", flush=True)
    install(app, rel["zip_url"], rel["version"],
            expected_size=rel.get("zip_size") or 0, expected_digest=rel.get("zip_digest") or "")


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
        install_release(app, rel)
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
