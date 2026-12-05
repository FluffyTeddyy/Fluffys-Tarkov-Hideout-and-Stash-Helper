"""Build the Python edition's release zip (maintainer tool; tools.publish_release runs it).

    python -m tools.make_release        # -> dist/Tarkov-Hideout-Helper-<version>-Python.zip

A release also carries the exe edition's zip, built by tools/build_exe.py.

Left out: .venv and the downloaded data (setup.bat and the app fetch those), the tests and their
screenshots (players don't need them), your config.json / state.json, and every file git ignores.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOP = "Tarkov-Hideout-Helper"  # folder name inside the zip
ZIP_SUFFIX = "-Python.zip"     # the exe edition's zip ends in -Windows.zip (tools/build_exe.py)

INCLUDE = [
    "hideouthelper/*.py",
    "hideouthelper/assets/*",
    "tools/*.py",
    "setup.bat", "run.bat",
    "requirements.txt", "README.md", "VERSION",
]
EXCLUDE_NAMES = {"make_release.py", "publish_release.py", "make_icon.py", "build_exe.py"}  # maintainer tools, not for players


def git_ignored(paths: list[Path]) -> set[Path]:
    git = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    rels = "".join(p.relative_to(ROOT).as_posix() + "\0" for p in paths)
    try:
        r = subprocess.run([git, "check-ignore", "--stdin", "-z"], cwd=ROOT, input=rels,
                           capture_output=True, text=True, encoding="utf-8")
    except OSError as e:
        raise SystemExit(f"can't run git to leave out ignored files ({e})")
    if r.returncode not in (0, 1):  # 1 = none of them ignored
        raise SystemExit(f"git check-ignore failed: {r.stderr.strip()}")
    return {ROOT / rel for rel in r.stdout.split("\0") if rel}


def files() -> list[Path]:
    out: list[Path] = []
    for pattern in INCLUDE:
        out += [p for p in ROOT.glob(pattern) if p.is_file() and p.name not in EXCLUDE_NAMES]
    out = sorted(set(out))
    ignored = git_ignored(out)
    return [p for p in out if p not in ignored]


def build(out_dir: Path | None = None) -> Path:
    picked = files()
    for need in ("hideouthelper/app.py", "setup.bat", "run.bat", "VERSION", "tools/self_update.py"):
        if not (ROOT / need).exists():
            raise SystemExit(f"missing: {need}")
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    dist = out_dir or ROOT / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    out = dist / f"{TOP}-{version}{ZIP_SUFFIX}"
    rels = [p.relative_to(ROOT).as_posix() for p in picked]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p, rel in zip(picked, rels):
            z.write(p, f"{TOP}/{rel}")
        # What this version ships, so the updater can remove files a later version drops.
        z.writestr(f"{TOP}/MANIFEST.txt", "\n".join(sorted(rels + ["MANIFEST.txt"])) + "\n")
    print(f"{len(picked)} files -> {out.name}: {out.stat().st_size / 1e3:.0f} KB")
    return out


def main() -> int:
    build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
