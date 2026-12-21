"""Publishes a new version: every player's app installs it the next time it starts (maintainer only).

    .venv\\Scripts\\python -m tools.publish_release "What changed"            # 1.2.3 -> 1.2.4
    .venv\\Scripts\\python -m tools.publish_release "What changed" --minor    # 1.2.3 -> 1.3.0
    .venv\\Scripts\\python -m tools.publish_release "What changed" --version 2.0.0

Bumps VERSION and the README's "Latest version: ..." line, builds the Python zip (make_release),
its small update (ReleaseInfo.python_update) and the exe edition (build_exe), then runs
`git add -A`, commits, pushes, and creates the GitHub release (plus ReleaseInfo.attach files).
Run it with the app's .venv Python: the exe is built from its packages. Needs Git and the GitHub
CLI, signed in. --no-exe leaves the exe edition out (exe players then stay on their version).

The Python zip is uploaded first, on its own. Old run.bat updaters install the first .zip GitHub
lists (it lists assets by name), so the end checks that it still comes first (first_zip_warning).
Updaters since the Python small update skip its -Python-update.zip.
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .fetch import PY_PATCH_ZIP_SUFFIX
from .info import AppInfo, ReleaseInfo

LATEST_LINE = re.compile(r"Latest version: [0-9.]+, released [A-Z][a-z]+ [0-9]{4}")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
CO_AUTHOR = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def latest_line(text: str, version: str, day: datetime.date) -> str:
    """The README with its "Latest version: 1.2.0, released December 2026" line for this release."""
    return LATEST_LINE.sub(f"Latest version: {version}, released {MONTHS[day.month - 1]} {day.year}", text, count=1)


def find_exe(name: str, *fallbacks: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for f in fallbacks:
        if Path(f).exists():
            return f
    sys.exit(f"{name} not found. Install it (winget install {'Git.Git' if name == 'git' else 'GitHub.cli'}).")


def bumped(current: str, minor: bool) -> str:
    major, mi, patch = (list(map(int, current.split("."))) + [0, 0, 0])[:3]
    return f"{major}.{mi + 1}.0" if minor else f"{major}.{mi}.{patch + 1}"


def first_zip_warning(app: AppInfo, new: str, names: list[str], zip_name: str) -> str:
    """A warning when old updaters would take another zip of the release than the Python zip, else "".

    Old run.bat updaters install the first .zip GitHub lists (by name, not upload order) that isn't
    an exe zip. A private app's updater has only ever taken the -Python.zip, so the small update
    zip listed before it is fine there.
    """
    zips = [n for n in names if n.lower().endswith(".zip")]
    if app.private:
        zips = [n for n in zips if not n.endswith(PY_PATCH_ZIP_SUFFIX)]
    if not zips or zips[0] == zip_name:
        return ""
    before = f" from before {app.first_zip_before}" if app.first_zip_before else ""
    return (f"WARNING: the first zip of v{new} is {zips[0]}, not {zip_name}. run.bat installs{before} "
            "can't update until the other zips are deleted from the release and uploaded again.")


def main(app: AppInfo, rel: ReleaseInfo, argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("notes", help="what changed (shown to players when they update)")
    ap.add_argument("--minor", action="store_true", help="bigger update: 1.2.3 -> 1.3.0")
    ap.add_argument("--version", help="set the version yourself, e.g. 2.0.0")
    ap.add_argument("--no-exe", action="store_true", help="don't build or attach the exe edition")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)

    git = find_exe("git", r"C:\Program Files\Git\cmd\git.exe")
    gh = find_exe("gh", r"C:\Program Files\GitHub CLI\gh.exe")
    # The GitHub CLI calls git itself: make sure it can find it (e.g. a window opened before Git was installed).
    os.environ["PATH"] = str(Path(git).parent) + os.pathsep + os.environ.get("PATH", "")

    def run(*cmd: str, capture: bool = False) -> str:
        print(">", " ".join(Path(cmd[0]).stem if i == 0 else a for i, a in enumerate(cmd)), flush=True)
        r = subprocess.run(list(cmd), cwd=app.root, text=True, capture_output=capture)
        if r.returncode != 0:
            sys.exit(f"failed: {' '.join(cmd[1:])}\n{(r.stderr or '') if capture else ''}")
        return (r.stdout or "").strip()

    version_file, readme_file = app.root / "VERSION", app.root / "README.md"
    current = version_file.read_text(encoding="utf-8").strip()
    new = args.version or bumped(current, args.minor)
    version_file.write_text(new + "\n", encoding="utf-8")
    print(f"Version {current} -> {new}", flush=True)
    readme = readme_file.read_text(encoding="utf-8")
    if LATEST_LINE.search(readme):
        readme_file.write_text(latest_line(readme, new, datetime.date.today()), encoding="utf-8")
    else:
        print("README has no 'Latest version: ...' line to update", flush=True)

    from . import build_exe, make_release
    try:
        zip_path = make_release.build(app, rel)
        # The Python edition's small update and file list (ReleaseInfo.python_update)
        extra = make_release.small_update_files(app, zip_path, make_release.previous_files(app)) \
            if rel.python_update else []
        extra += [app.root / a for a in rel.attach]
        missing = [str(p) for p in extra if not p.is_file()]
        if missing:
            raise SystemExit(f"missing: {', '.join(missing)}")
        extra += [] if args.no_exe else build_exe.build(app, rel)  # full zip, update zip, file list
    except BaseException:
        version_file.write_text(current + "\n", encoding="utf-8")
        readme_file.write_text(readme, encoding="utf-8")
        raise

    run(git, "add", "-A")
    run(git, "commit", "-m", f"v{new}: {args.notes}", "-m", CO_AUTHOR)
    run(git, "push")
    # The Python zip goes up first and on its own: see the notes at the top.
    run(gh, "release", "create", f"v{new}", str(zip_path), "--title", f"v{new}", "--notes", args.notes)
    if extra:
        run(gh, "release", "upload", f"v{new}", *map(str, extra))
        names = run(gh, "api", f"repos/{{owner}}/{{repo}}/releases/tags/v{new}", "--jq", ".assets[].name",
                    capture=True).split()
        warning = first_zip_warning(app, new, names, zip_path.name)
        if warning:
            print(warning, flush=True)
    print(f"\nPublished v{new}. Everyone gets it the next time they start {app.name}.", flush=True)
    return 0
