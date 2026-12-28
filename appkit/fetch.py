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

import hashlib
import json
import os
import shutil
import stat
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


_HEX = frozenset("0123456789abcdefABCDEF")


def _asset_digest(asset: dict):
    val = asset.get("digest")
    return "" if val is None else val


def _parse_digest(digest: str | None) -> str:
    """Lowercase 64-hex sha256 from GitHub's 'sha256:<hex>' digest, or '' when omitted."""
    if digest is None or digest == "":
        return ""
    if not isinstance(digest, str):
        raise ValueError(f"malformed digest: {digest!r}")
    algo, sep, hex_part = digest.partition(":")
    if sep != ":" or algo != "sha256" or len(hex_part) != 64 or not all(c in _HEX for c in hex_part):
        raise ValueError(f"malformed digest: {digest!r}")
    return hex_part.lower()


def _validate_size(expected_size: int | None) -> int:
    if expected_size is None:
        return 0
    if isinstance(expected_size, bool) or not isinstance(expected_size, int) or expected_size < 0:
        raise ValueError(f"invalid expected size: {expected_size!r}")
    return expected_size


def _content_length(r) -> int | None:
    hdrs = getattr(r, "headers", None)
    raw = hdrs.get("Content-Length") if hdrs else None
    if raw is None or raw == "":
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if val >= 0 else None


def latest(app: AppInfo) -> dict | None:
    """The newest published release: {"version", "zip_url" (Python edition), "zip_size",
    "zip_digest", "py_patch_zip_url", "py_patch_zip_size", "py_patch_zip_digest", "py_files_url",
    "py_files_size", "py_files_digest", "exe_zip_url", "exe_zip_size", "exe_zip_digest",
    "patch_zip_url", "patch_zip_size", "patch_zip_digest", "files_url", "files_size",
    "files_digest", "notes"}, or None (no release yet, or one without zips).
    A url or digest is "" when the release lacks it."""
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
    py_zip = src[0] if src else {}
    return {"version": rel.get("tag_name", ""),
            "zip_url": py_zip.get(url_key, ""),
            "zip_size": int(py_zip.get("size") or 0),
            "zip_digest": _asset_digest(py_zip),
            "py_patch_zip_url": py_patch.get(url_key, ""),
            "py_patch_zip_size": int(py_patch.get("size") or 0),
            "py_patch_zip_digest": _asset_digest(py_patch),
            "py_files_url": py_files.get(url_key, ""),
            "py_files_size": int(py_files.get("size") or 0),
            "py_files_digest": _asset_digest(py_files),
            "exe_zip_url": exe.get(url_key, ""),
            "exe_zip_size": int(exe.get("size") or 0),
            "exe_zip_digest": _asset_digest(exe),
            "patch_zip_url": patch.get(url_key, ""),
            "patch_zip_size": int(patch.get("size") or 0),
            "patch_zip_digest": _asset_digest(patch),
            "files_url": files.get(url_key, ""),
            "files_size": int(files.get("size") or 0),
            "files_digest": _asset_digest(files),
            "notes": (rel.get("body") or "").strip()}


def open_url(app: AppInfo, url: str, timeout: float = 30):
    """A release file (zip, file list)."""
    return urllib.request.urlopen(request(app, url, "application/octet-stream"), timeout=timeout)


def _stream_response(r, write, progress=None, expected_size: int = 0, want_sha: str = "") -> None:
    content_len = _content_length(r)
    if expected_size and content_len is not None and content_len != expected_size:
        raise ValueError(f"download size mismatch: Content-Length {content_len}, expected {expected_size}")
    total = content_len or expected_size
    hasher = hashlib.sha256() if want_sha else None
    done = 0
    while chunk := r.read(256 * 1024):
        write(chunk)
        done += len(chunk)
        if hasher is not None:
            hasher.update(chunk)
        if expected_size and done > expected_size:
            raise ValueError(f"download larger than expected ({expected_size} bytes)")
        if progress and progress(done, total) is False:
            raise InterruptedError("cancelled")
    if expected_size and done != expected_size:
        raise ValueError(f"download size mismatch: got {done} bytes, expected {expected_size}")
    if content_len is not None and done != content_len:
        raise ValueError(f"truncated download: got {done} bytes, expected {content_len}")
    if hasher is not None:
        got_sha = hasher.hexdigest()
        if got_sha != want_sha:
            raise ValueError(f"download sha256 mismatch: got {got_sha}, expected {want_sha}")


def read_bytes(app: AppInfo, url: str, timeout: float = 30,
               expected_size: int = 0, expected_digest: str = "") -> bytes:
    """Reads a release file into memory, verifying size (> 0) and sha256 digest when given."""
    expected_size = _validate_size(expected_size)
    want_sha = _parse_digest(expected_digest)
    chunks: list[bytes] = []
    with open_url(app, url, timeout) as r:
        _stream_response(r, chunks.append, expected_size=expected_size, want_sha=want_sha)
    return b"".join(chunks)


def download(app: AppInfo, url: str, dest: Path, progress=None, timeout: float = 30,
             expected_size: int = 0, expected_digest: str = "") -> None:
    """Saves a release file, verifying size (> 0) and sha256 digest when given.
    progress(done_bytes, total_bytes) -> False cancels (raises InterruptedError).
    Deletes dest on any failure, mismatch, or cancellation."""
    dest = Path(dest)
    try:
        expected_size = _validate_size(expected_size)
        want_sha = _parse_digest(expected_digest)
        with open_url(app, url, timeout) as r, open(dest, "wb") as f:
            _stream_response(r, f.write, progress=progress, expected_size=expected_size, want_sha=want_sha)
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise


def unsafe(name: str) -> bool:
    """A path from an update (zip entry or file list) that could point outside its folder."""
    return (not name or "\x00" in name or name.startswith(("/", "\\"))
            or ".." in Path(name).parts or ".." in name.split("\\") or ".." in name.split("/")
            or ":" in name)


def safe_extract(zpath: Path, dest: Path) -> None:
    """Unpacks a release zip into dest, refusing anything that would land outside it."""
    dest_root = Path(dest).resolve()
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            name = info.filename
            if unsafe(name) or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"unsafe path in update: {name}")
            for candidate in (name, name.replace("\\", "/")):
                target = (dest_root / candidate).resolve()
                if not target.is_relative_to(dest_root) or (not info.is_dir() and target == dest_root):
                    raise ValueError(f"unsafe path in update: {name}")
        z.extractall(dest_root)
