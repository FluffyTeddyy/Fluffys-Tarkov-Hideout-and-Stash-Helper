"""Builds the Python edition's release zip (maintainer only; publish_release runs it).

    python -m tools.make_release        # -> dist/<zip_stem>-<version>-Python.zip

The zip holds ReleaseInfo.include (plus appkit's own files) under one top folder, minus every file
git ignores (so local-only extras in .git/info/exclude never ship) and the maintainer tools, plus
MANIFEST.txt: what this version ships, so the updater can remove files a later version drops.

With ReleaseInfo.python_update, publish_release also makes (small_update_files):
    <zip_stem>-<version>-Python-files.json    every file of the zip: {"files": {name: [size, sha256]},
                                              "update_zip": [names], "version"}
    <zip_stem>-<version>-Python-update.zip    the files that differ from the last release's list
An install that lacks only files in the update zip downloads that instead of the full zip
(self_update). The first release with a list has nothing to compare with: it gets the list only.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

from .fetch import PY_FILES_SUFFIX, PY_PATCH_ZIP_SUFFIX, PYTHON_ZIP_SUFFIX
from .info import MAINTAINER_TOOLS, MANIFEST, AppInfo, ReleaseInfo, local_version, manifest_text

APPKIT_FILES = ("appkit/*.py", "appkit/*.bat")


def git_ignored(root: Path, paths: list[Path]) -> set[Path]:
    """Which of these files git ignores (.gitignore and the local-only .git/info/exclude)."""
    git = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    rels = "".join(p.relative_to(root).as_posix() + "\0" for p in paths)
    try:
        r = subprocess.run([git, "check-ignore", "--stdin", "-z"], cwd=root, input=rels,
                           capture_output=True, text=True, encoding="utf-8")
    except OSError as e:
        raise SystemExit(f"can't run git to leave out ignored files ({e})")
    if r.returncode not in (0, 1):  # 1 = none of them ignored
        raise SystemExit(f"git check-ignore failed: {r.stderr.strip()}")
    return {root / rel for rel in r.stdout.split("\0") if rel}


def files(app: AppInfo, rel: ReleaseInfo) -> list[Path]:
    out: list[Path] = []
    left_out = MAINTAINER_TOOLS | set(rel.exclude_names)
    for pattern in (*rel.include, *APPKIT_FILES):
        out += [p for p in app.root.glob(pattern) if p.is_file() and p.name not in left_out]
    out = sorted(set(out))
    ignored = git_ignored(app.root, out)
    return [p for p in out if p not in ignored]


def zip_path(app: AppInfo, version: str, out_dir: Path | None = None) -> Path:
    return (out_dir or app.root / "dist") / f"{app.zip_stem}-{version}{PYTHON_ZIP_SUFFIX}"


def build(app: AppInfo, rel: ReleaseInfo, out_dir: Path | None = None) -> Path:
    missing = [p for p in (*rel.required, "VERSION", "tools/self_update.py", f"{app.package}/__main__.py")
               if not (app.root / p).exists()]
    if missing:
        raise SystemExit(f"missing: {', '.join(missing)}")
    picked = files(app, rel)
    out = zip_path(app, local_version(app.root), out_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    rels = [p.relative_to(app.root).as_posix() for p in picked]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p, name in zip(picked, rels):
            z.write(p, f"{app.zip_top}/{name}")
        # What this version ships, so the updater can remove files a later version drops.
        z.writestr(f"{app.zip_top}/{MANIFEST}", manifest_text(rels))
    raw = sum(p.stat().st_size for p in picked)
    print(f"{len(picked)} files, {raw / 1e6:.1f} MB -> {out.name}: {out.stat().st_size / 1e6:.2f} MB", flush=True)
    return out


def zip_fingerprints(app: AppInfo, zpath: Path) -> dict[str, list]:
    """{"radar/live.py": [size, sha256], ...} for every file of a Python zip, as it lands in an install."""
    top = app.zip_top + "/"
    out = {}
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            if info.is_dir() or not info.filename.startswith(top):
                continue
            data = z.read(info)
            out[info.filename[len(top):]] = [len(data), hashlib.sha256(data).hexdigest()]
    return dict(sorted(out.items()))


def previous_files(app: AppInfo) -> dict | None:
    """The Python file list of the latest published release (None if it has none, or offline)."""
    from . import exe_update, fetch
    try:
        latest = fetch.latest(app)
        if not latest or not latest.get("py_files_url"):
            return None
        return exe_update.fetch_file_list(app, latest["py_files_url"],
                                          expected_size=latest.get("py_files_size") or 0,
                                          expected_digest=latest.get("py_files_digest") or "")["files"]
    except Exception as e:
        print(f"(No Python file list from the last release: {e}. This one gets no small update.)", flush=True)
        return None


def small_update_files(app: AppInfo, zpath: Path, prev: dict | None) -> list[Path]:
    """The file list and (when there's a last release to compare with) the small update zip for the
    Python zip at zpath; prev: the last release's file list (previous_files)."""
    files = zip_fingerprints(app, zpath)
    names = [] if prev is None else [n for n, fp in files.items() if prev.get(n) != fp]
    stem = zpath.name[:-len(PYTHON_ZIP_SUFFIX)]
    lst = zpath.with_name(stem + PY_FILES_SUFFIX)
    lst.write_text(json.dumps({"version": local_version(app.root), "files": files, "update_zip": names}),
                   encoding="utf-8")
    if prev is None:
        print(f"-> {lst.name} (no earlier list: the next release gets the first small update)", flush=True)
        return [lst]
    patch = zpath.with_name(stem + PY_PATCH_ZIP_SUFFIX)
    top = app.zip_top + "/"
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(patch, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n in names:
            z.writestr(src.getinfo(top + n), src.read(top + n))
    print(f"-> {patch.name}: {patch.stat().st_size / 1e6:.2f} MB ({len(names)} of {len(files)} files), "
          f"{lst.name}", flush=True)
    return [patch, lst]


def main(app: AppInfo, rel: ReleaseInfo) -> int:
    print(f"wrote {build(app, rel)}")
    return 0
