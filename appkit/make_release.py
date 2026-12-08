"""Builds the Python edition's release zip (maintainer only; publish_release runs it).

    python -m tools.make_release        # -> dist/<zip_stem>-<version>-Python.zip

The zip holds ReleaseInfo.include (plus appkit's own files) under one top folder, minus every file
git ignores (so local-only extras in .git/info/exclude never ship) and the maintainer tools, plus
MANIFEST.txt: what this version ships, so the updater can remove files a later version drops.
"""
from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

from .fetch import PYTHON_ZIP_SUFFIX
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


def main(app: AppInfo, rel: ReleaseInfo) -> int:
    print(f"wrote {build(app, rel)}")
    return 0
