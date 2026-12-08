"""GitHub releases: which files the latest release has, downloads, and unpacking zips safely.

A release carries up to four files, told apart by how their names end (ignoring case):
    ...-Python.zip            the Python edition (make_release). Uploaded FIRST: old run.bat
                              updaters install the release's first .zip.
    ...-Windows.zip           the exe edition, complete (build_exe)
    ...-Windows-update.zip    the exe edition's small update: only files that change between versions
    ...-Windows-files.json    every file of the exe edition with its size and SHA-256
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .info import AppInfo

TIMEOUT = 6
PYTHON_ZIP_SUFFIX = "-Python.zip"
EXE_ZIP_SUFFIX = "-Windows.zip"
PATCH_ZIP_SUFFIX = "-Windows-update.zip"
FILES_SUFFIX = "-Windows-files.json"


def headers(app: AppInfo) -> dict:
    return {"User-Agent": app.user_agent, "Accept": "application/vnd.github+json"}


def latest(app: AppInfo) -> dict | None:
    """The newest published release: {"version", "zip_url" (Python edition), "exe_zip_url",
    "exe_zip_size", "patch_zip_url", "patch_zip_size", "files_url", "notes"}, or None (no release
    yet, or one without zips). A url is "" when the release lacks that file."""
    url = f"https://api.github.com/repos/{app.repo}/releases/latest"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers(app)), timeout=TIMEOUT) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no release published yet
            return None
        raise
    assets = rel.get("assets", [])
    zips = [a for a in assets if a.get("name", "").lower().endswith(".zip")]
    if not zips:
        return None

    def ending(suffix: str) -> dict:
        found = [a for a in assets if a.get("name", "").lower().endswith(suffix.lower())]
        return found[0] if found else {}
    exe, patch, files = ending(EXE_ZIP_SUFFIX), ending(PATCH_ZIP_SUFFIX), ending(FILES_SUFFIX)
    src = [a for a in zips if a is not exe and a is not patch]
    return {"version": rel.get("tag_name", ""),
            "zip_url": src[0]["browser_download_url"] if src else "",
            "exe_zip_url": exe.get("browser_download_url", ""),
            "exe_zip_size": int(exe.get("size") or 0),
            "patch_zip_url": patch.get("browser_download_url", ""),
            "patch_zip_size": int(patch.get("size") or 0),
            "files_url": files.get("browser_download_url", ""),
            "notes": (rel.get("body") or "").strip()}


def open_url(app: AppInfo, url: str, timeout: float = 30):
    """A release file (zip, file list)."""
    req = urllib.request.Request(url, headers={**headers(app), "Accept": "application/octet-stream"})
    return urllib.request.urlopen(req, timeout=timeout)


def download(app: AppInfo, url: str, dest: Path, progress=None, timeout: float = 30) -> None:
    """Saves a release file. progress(done_bytes, total_bytes) -> False cancels (raises InterruptedError)."""
    with open_url(app, url, timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0) if getattr(r, "headers", None) else 0
        done = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            done += len(chunk)
            if progress and progress(done, total) is False:
                raise InterruptedError("cancelled")


def unsafe(name: str) -> bool:
    """A path from an update (zip entry or file list) that could point outside its folder."""
    return name.startswith(("/", "\\")) or ".." in Path(name).parts or ".." in name.split("\\") or ":" in name


def safe_extract(zpath: Path, dest: Path) -> None:
    """Unpacks a release zip into dest, refusing anything that would land outside it."""
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            if unsafe(name):
                raise ValueError(f"unsafe path in update: {name}")
        z.extractall(dest)
