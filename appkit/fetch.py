"""GitHub releases: which files the latest release has, downloads, and unpacking zips safely.

A release carries up to six files, told apart by how their names end (ignoring case):
    ...-Python.zip            the Python edition (make_release). Uploaded FIRST: old run.bat
                              updaters install the release's first .zip.
    ...-Python-update.zip     the Python edition's small update: the files changed since the last release
    ...-Python-files.json     every file of the Python edition with its size and SHA-256
    ...-Windows.zip           the exe edition, complete (build_exe)
    ...-Windows-update.zip    the exe edition's small update: only files that change between versions
    ...-Windows-files.json    every file of the exe edition with its size and SHA-256

A private repo (AppInfo.private) is read signed in: with GH_TOKEN / GITHUB_TOKEN, or else the
GitHub sign-in Git keeps (`git credential fill`, asked without any prompt or window). Its release
files are downloaded through the API, and only releases with a `<zip_stem>-...-Python.zip` count
(the repo may hold other releases, such as a tool's download).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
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
PY_PATCH_ZIP_SUFFIX = "-Python-update.zip"
PY_FILES_SUFFIX = "-Python-files.json"
CREDENTIAL_TIMEOUT = 20  # Git Credential Manager can take a few seconds to start

_tokens: dict[str, str] = {}  # repo -> token, asked once per run


def headers(app: AppInfo) -> dict:
    return {"User-Agent": app.user_agent, "Accept": "application/vnd.github+json"}


def git_token(repo: str) -> str:
    """The GitHub sign-in Git has stored for github.com ("" if none, or no Git). Never prompts:
    a prompt from a windowless updater would hang it."""
    git = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        r = subprocess.run([git, "credential", "fill"], input=f"protocol=https\nhost=github.com\npath={repo}.git\n\n",
                           capture_output=True, text=True, timeout=CREDENTIAL_TIMEOUT, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    if r.returncode != 0:
        return ""
    for line in r.stdout.splitlines():
        if line.startswith("password="):
            return line[len("password="):].strip()
    return ""


def token(app: AppInfo) -> str:
    """The token a private app's requests carry ("" for a public app, or when there's none)."""
    if not app.private:
        return ""
    if app.repo not in _tokens:
        _tokens[app.repo] = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip() \
            or git_token(app.repo)
    return _tokens[app.repo]


def request(app: AppInfo, url: str, accept: str = "application/vnd.github+json") -> urllib.request.Request:
    req = urllib.request.Request(url, headers={**headers(app), "Accept": accept})
    tok = token(app) if url.startswith("https://api.github.com/") else ""
    if tok:
        # Unredirected: a release file's download is redirected to a storage host, which must not get it.
        req.add_unredirected_header("Authorization", f"Bearer {tok}")
    return req


def _get_json(app: AppInfo, url: str):
    with urllib.request.urlopen(request(app, url), timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def _private_release(app: AppInfo) -> dict | None:
    """The newest published release of a private app that has its Python zip, or None."""
    try:
        rels = _get_json(app, f"https://api.github.com/repos/{app.repo}/releases?per_page=30")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):  # GitHub answers 404 to a private repo it doesn't know you for
            how = "the sign-in Git has for GitHub doesn't have access" if token(app) else "not signed in to GitHub"
            raise PermissionError(f"{how}; run install.cmd again to sign in") from e
        raise
    stem = app.zip_stem.lower() + "-"
    for rel in rels:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        if any(a.get("name", "").lower().startswith(stem) and a.get("name", "").lower().endswith(
                PYTHON_ZIP_SUFFIX.lower()) for a in rel.get("assets", [])):
            return rel
    return None


def latest(app: AppInfo) -> dict | None:
    """The newest published release: {"version", "zip_url" (Python edition), "py_patch_zip_url",
    "py_patch_zip_size", "py_files_url", "exe_zip_url", "exe_zip_size", "patch_zip_url",
    "patch_zip_size", "files_url", "notes"}, or None (no release yet, or one without zips).
    A url is "" when the release lacks that file."""
    if app.private:
        rel = _private_release(app)
        if rel is None:
            return None
    else:
        try:
            rel = _get_json(app, f"https://api.github.com/repos/{app.repo}/releases/latest")
        except urllib.error.HTTPError as e:
            if e.code == 404:  # no release published yet
                return None
            raise
    assets = rel.get("assets", [])
    zips = [a for a in assets if a.get("name", "").lower().endswith(".zip")]
    if not zips:
        return None
    url_key = "url" if app.private else "browser_download_url"  # private: only the API url works signed in

    def ending(suffix: str) -> dict:
        found = [a for a in assets if a.get("name", "").lower().endswith(suffix.lower())]
        return found[0] if found else {}
    exe, patch, files = ending(EXE_ZIP_SUFFIX), ending(PATCH_ZIP_SUFFIX), ending(FILES_SUFFIX)
    py_patch, py_files = ending(PY_PATCH_ZIP_SUFFIX), ending(PY_FILES_SUFFIX)
    src = [a for a in zips if a is not exe and a is not patch and a is not py_patch]
    if app.private:
        src = [a for a in src if a.get("name", "").lower().endswith(PYTHON_ZIP_SUFFIX.lower())]
    return {"version": rel.get("tag_name", ""),
            "zip_url": src[0][url_key] if src else "",
            "py_patch_zip_url": py_patch.get(url_key, ""),
            "py_patch_zip_size": int(py_patch.get("size") or 0),
            "py_files_url": py_files.get(url_key, ""),
            "exe_zip_url": exe.get(url_key, ""),
            "exe_zip_size": int(exe.get("size") or 0),
            "patch_zip_url": patch.get(url_key, ""),
            "patch_zip_size": int(patch.get("size") or 0),
            "files_url": files.get(url_key, ""),
            "notes": (rel.get("body") or "").strip()}


def open_url(app: AppInfo, url: str, timeout: float = 30):
    """A release file (zip, file list)."""
    return urllib.request.urlopen(request(app, url, "application/octet-stream"), timeout=timeout)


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
