"""Publish a new version: everyone's helper installs it the next time they start it
(run.bat for the Python edition, HideoutHelper.exe for the exe edition).

    .venv\\Scripts\\python -m tools.publish_release "What changed"            # 1.2.3 -> 1.2.4
    .venv\\Scripts\\python -m tools.publish_release "What changed" --minor    # 1.2.3 -> 1.3.0
    .venv\\Scripts\\python -m tools.publish_release "What changed" --version 2.0.0

Bumps VERSION and the README's "Latest version" line, builds both zips (make_release: Python edition, build_exe: exe edition), commits
and pushes everything to GitHub, and creates a GitHub release with both zips attached.
Run it with the .venv's Python: the exe is built from its packages. Needs Git and the GitHub CLI,
signed in. --no-exe leaves the exe zip out (exe players then stay on their version).

The Python zip is uploaded first, on its own: run.bat updaters from before 1.3.0 install the
release's first .zip, so it has to stay the first one.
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

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
README = ROOT / "README.md"
LATEST_LINE = re.compile(r"Latest version: [0-9.]+, released [A-Z][a-z]+ [0-9]{4}")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def latest_line(text: str, version: str, day: datetime.date) -> str:
    """The README with its "Latest version: 1.2.0, released December 2026" line for this release."""
    return LATEST_LINE.sub(f"Latest version: {version}, released {MONTHS[day.month - 1]} {day.year}", text, count=1)


def exe(name: str, *fallbacks: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for f in fallbacks:
        if Path(f).exists():
            return f
    sys.exit(f"{name} not found. Install it (winget install {'Git.Git' if name == 'git' else 'GitHub.cli'}).")


GIT = exe("git", r"C:\Program Files\Git\cmd\git.exe")
GH = exe("gh", r"C:\Program Files\GitHub CLI\gh.exe")
os.environ["PATH"] = str(Path(GIT).parent) + os.pathsep + os.environ.get("PATH", "")


def run(*args: str) -> None:
    print(">", " ".join(Path(args[0]).stem if i == 0 else a for i, a in enumerate(args)), flush=True)
    if subprocess.run(list(args), cwd=ROOT).returncode != 0:
        sys.exit(f"failed: {' '.join(args[1:])}")


def check_asset_order(tag: str, first: str) -> None:
    """Older run.bat updaters take the release's first .zip: make sure that's the Python one."""
    r = subprocess.run([GH, "api", f"repos/{{owner}}/{{repo}}/releases/tags/{tag}", "--jq", ".assets[].name"],
                       cwd=ROOT, capture_output=True, text=True)
    names = [n for n in r.stdout.split() if n.lower().endswith(".zip")]
    if names and names[0] != first:
        print(f"WARNING: the first zip of {tag} is {names[0]}, not {first}. run.bat installs from before 1.3.0 "
              "can't update until the exe zip is deleted from the release and uploaded again.", flush=True)


def bumped(current: str, minor: bool) -> str:
    major, mi, patch = (list(map(int, current.split("."))) + [0, 0, 0])[:3]
    return f"{major}.{mi + 1}.0" if minor else f"{major}.{mi}.{patch + 1}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("notes", help="what changed (shown when people update)")
    ap.add_argument("--minor", action="store_true", help="bigger update: 1.2.3 -> 1.3.0")
    ap.add_argument("--version", help="set the version yourself, e.g. 2.0.0")
    ap.add_argument("--no-exe", action="store_true", help="don't build or attach the exe zip")
    args = ap.parse_args()

    current = VERSION_FILE.read_text(encoding="utf-8").strip()
    new = args.version or bumped(current, args.minor)
    VERSION_FILE.write_text(new + "\n", encoding="utf-8")
    print(f"Version {current} -> {new}", flush=True)
    readme = README.read_text(encoding="utf-8")
    if LATEST_LINE.search(readme):
        README.write_text(latest_line(readme, new, datetime.date.today()), encoding="utf-8")
    else:
        print("README has no 'Latest version: ...' line to update", flush=True)

    sys.path.insert(0, str(ROOT))
    from tools import build_exe, make_release
    try:
        zip_path = make_release.build()
        exe_zip = None if args.no_exe else build_exe.build()
    except BaseException:
        VERSION_FILE.write_text(current + "\n", encoding="utf-8")
        README.write_text(readme, encoding="utf-8")
        raise

    run(GIT, "add", "-A")
    run(GIT, "commit", "-m", f"v{new}: {args.notes}", "-m", "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
    run(GIT, "push")
    # The Python zip goes up first and on its own: see the notes at the top.
    run(GH, "release", "create", f"v{new}", str(zip_path), "--title", f"v{new}", "--notes", args.notes)
    if exe_zip:
        run(GH, "release", "upload", f"v{new}", str(exe_zip))
        check_asset_order(f"v{new}", zip_path.name)
    print(f"\nPublished v{new}. Everyone gets it the next time they start the helper.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
