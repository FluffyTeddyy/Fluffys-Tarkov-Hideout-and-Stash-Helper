"""Update the helper itself from GitHub releases. run.bat runs this before every start.

    python -m tools.self_update            # check, and update if a newer release is out
    python -m tools.self_update --check    # only say whether one is out

One small request to GitHub (about a second; skipped quietly when offline). If the latest release
is newer than the VERSION file here, its zip (built by tools/make_release.py) is downloaded,
unpacked into a temporary folder and copied over this folder. Your own files are never touched:
config.json, state.json (your progress) and its backups, the .venv and the downloaded data.
Files that an older version shipped and the new one doesn't are removed. If requirements.txt
changed, the packages are updated too. Anything going wrong leaves the current version in place.

Turn it off with "check_for_app_updates": false in config.json.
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
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "FluffyTeddyy/Fluffys-Tarkov-Hideout-and-Stash-Helper"  # was Teddys-Tarkov-Hideout-Helper (GitHub redirects)
VERSION_FILE = ROOT / "VERSION"
MANIFEST = ROOT / "MANIFEST.txt"   # the files the installed version shipped (written by make_release)
HEADERS = {"User-Agent": "tarkov-hideout-helper-updater", "Accept": "application/vnd.github+json"}
TIMEOUT = 6
# Never overwritten or removed by an update, even if a release happened to contain them.
KEEP = ("config.json", "state.json", "state.", ".venv/", "data/", ".git/", "dist/")


def local_version(root: Path = ROOT) -> str:
    """The VERSION in root ("0" if there's none)."""
    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def parse(v: str) -> tuple:
    parts = []
    for p in v.strip().lstrip("vV").split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts + [0] * (3 - len(parts)))


def enabled() -> bool:
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        return cfg.get("check_for_app_updates", True) is not False
    except (OSError, ValueError):
        return True


# A release carries two zips (tools/make_release.py): this Python edition, and the exe edition
# (HideoutHelper.exe, updated by hideouthelper/exe_update.py). Before 1.3.0 there was only one zip,
# and those older updaters take the first .zip of the release, so the Python zip is uploaded first.
EXE_ZIP_SUFFIX = "-Windows.zip"  # tools/build_exe.py names the exe zip with it; matched ignoring case


def latest(repo_name: str = REPO) -> dict | None:
    """The newest published release: {"version", "zip_url" (Python edition), "exe_zip_url",
    "exe_zip_size", "notes"}, or None. A url is "" when the release lacks that zip."""
    url = f"https://api.github.com/repos/{repo_name}/releases/latest"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=TIMEOUT) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no release published yet
            return None
        raise
    zips = [a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".zip")]
    if not zips:
        return None
    is_exe = lambda a: a["name"].lower().endswith(EXE_ZIP_SUFFIX.lower())  # noqa: E731
    exe = next((a for a in zips if is_exe(a)), {})
    src = next((a for a in zips if not is_exe(a)), {})
    return {"version": rel.get("tag_name", ""),
            "zip_url": src.get("browser_download_url", ""),
            "exe_zip_url": exe.get("browser_download_url", ""),
            "exe_zip_size": int(exe.get("size") or 0),
            "notes": (rel.get("body") or "").strip()}


def _kept(rel: str) -> bool:
    return any(rel == k or rel.startswith(k) for k in KEEP)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def safe_extract(zpath: Path, dest: Path) -> None:
    """Unpacks a release zip into dest, refusing anything that would land outside it."""
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
                raise ValueError(f"unsafe path in update: {name}")
        z.extractall(dest)


def download(url: str, dest: Path, progress=None, timeout: float = 30) -> None:
    """Saves a release file. progress(done_bytes, total_bytes) -> False cancels (raises InterruptedError)."""
    req = urllib.request.Request(url, headers={**HEADERS, "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            done += len(chunk)
            if progress and progress(done, total) is False:
                raise InterruptedError("cancelled")


def install_zip(zpath: Path, version: str, root: Path = ROOT) -> None:
    """Copy a release zip over root (see the module notes for what's kept)."""
    work = Path(tempfile.mkdtemp(prefix="hideouthelper_update_"))
    try:
        unpacked = work / "unpacked"
        safe_extract(zpath, unpacked)
        tops = [p for p in unpacked.iterdir() if p.is_dir()]
        src = tops[0] if len(tops) == 1 else unpacked
        if not (src / "hideouthelper" / "app.py").exists() or not (src / "VERSION").exists():
            raise ValueError("the release zip doesn't look like this app")

        new_files = [p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()]
        manifest = root / "MANIFEST.txt"
        old_files = manifest.read_text(encoding="utf-8").split() if manifest.exists() else []
        req_before = _sha(root / "requirements.txt")
        for rel in new_files:
            if _kept(rel):
                continue
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, dst)
        for rel in set(old_files) - set(new_files):  # shipped before, gone now
            if not _kept(rel) and (root / rel).is_file():
                (root / rel).unlink()
        if _sha(root / "requirements.txt") != req_before and (root / ".venv").exists():
            print("Updating Python packages...", flush=True)
            subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                            "--no-cache-dir", "-q", "-r", str(root / "requirements.txt")], check=False)
            subprocess.run([sys.executable, "-I", str(root / "tools" / "slim.py")], check=False)
        print(f"Updated to {version}.", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install(zip_url: str, version: str) -> None:
    work = Path(tempfile.mkdtemp(prefix="hideouthelper_dl_"))
    try:
        zpath = work / "release.zip"
        download(zip_url, zpath, timeout=60)
        install_zip(zpath, version)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only report, don't install")
    args = ap.parse_args()
    if not enabled():
        return 0
    if (ROOT / ".git").exists() and not args.check:
        return 0  # a git checkout (the developer's copy) is updated with git, not over the top
    mine = local_version()
    try:
        rel = latest()
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"(Couldn't check for updates: {getattr(e, 'reason', e)}. Starting as is.)", flush=True)
        return 0
    if not rel or not rel["zip_url"] or parse(rel["version"]) <= parse(mine):
        print(f"Hideout Helper {mine} is up to date.", flush=True)
        return 0
    print(f"A new version of the Hideout Helper is out: {rel['version']} (you have {mine}).", flush=True)
    if rel["notes"]:
        print("  " + rel["notes"].replace("\n", "\n  ")[:800], flush=True)
    if args.check:
        return 0
    try:
        print("Downloading and installing it...", flush=True)
        install(rel["zip_url"], rel["version"])
    except Exception as e:  # never stop the app from starting
        print(f"Update failed ({e}). Starting the current version; it will try again next time.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
