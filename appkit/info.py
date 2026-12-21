"""What appkit needs to know about an app.

Each app describes itself once: an AppInfo in <package>/appinfo.py (used while it runs, in both
editions) and a ReleaseInfo in tools/release_config.py (used only to build and publish releases).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class AppInfo:
    name: str                # as players see it: "PoT Quest Overlay" (window titles, messages)
    package: str             # the Python package: "potoverlay" (`python -m <package>` runs the app)
    repo: str                # GitHub "owner/name" that releases come from
    root: Path               # the install: the source folder (Python edition) or the exe's folder
    exe_name: str            # "PoTQuestOverlay.exe"
    zip_top: str             # folder name inside the release zips
    zip_stem: str            # release file names start with it: f"{zip_stem}-{version}-Python.zip"
    # Player files an update never overwrites or removes, even if a release happened to contain
    # them. "x/" is a folder; "x." matches every name that starts with it (state.json backups).
    keep: tuple[str, ...]
    log_file: str            # relative to root: where the exe's finishing step notes what happened
    still_running: str       # the hint when the program's files are in use: "Is ... still open? Close it there"
    files_stay: str          # "your settings in config.json stay": said when the app can't be started
    notes_file: str = ""     # relative to root: the release notes, for the app to show once ("" = none)
    first_zip_before: str = ""   # updaters before this version install the release's first zip
    skip_flag_after: str = ""   # versions after this one understand --skip-update ("" = every version)
    after_pip: tuple[str, ...] = ()  # python arguments run after requirements.txt changed (a trim script)
    # Copies one release file over the install (rel, src, dst); None = a plain copy. For files that
    # mix shipped data and the player's own (PoT: quests made in the quest editor).
    copy_file: Callable[[str, Path, Path], None] | None = None
    # The repo is private: requests sign in (GH_TOKEN / GITHUB_TOKEN, or Git's stored GitHub sign-in)
    # and only releases with this app's Python zip count (see fetch).
    private: bool = False

    @property
    def user_agent(self) -> str:
        return f"{self.package}-updater"


MAINTAINER_TOOLS = frozenset({"make_release.py", "publish_release.py", "build_exe.py", "release_config.py"})
# What a version ships, in both editions' release files, so the updater can remove files a later
# version drops (appkit.self_update.apply_files reads it).
MANIFEST = "MANIFEST.txt"


def manifest_text(rels: list[str]) -> str:
    return "\n".join(sorted([*rels, MANIFEST])) + "\n"


@dataclass(frozen=True)
class ReleaseInfo:
    # The Python zip: these globs (relative to root) minus git-ignored files, MAINTAINER_TOOLS and
    # exclude_names. appkit's own files are always added.
    include: tuple[str, ...]
    required: tuple[str, ...]        # the zip isn't built if one is missing
    product_name: str                # in the exe's Properties > Details
    icon: str                        # the exe's icon, relative to root
    add_data: tuple[tuple[str, str], ...] = ()  # (folder relative to root, folder in the bundle)
    shipped: tuple[str, ...] = ()    # globs copied next to the exe (data, README...)
    exe_required: tuple[str, ...] = ()  # must be in the built folder, or the build stops
    hidden: tuple[str, ...] = ()     # modules PyInstaller can't see (imported in functions, --run tools)
    exclude_modules: tuple[str, ...] = ()  # never in the exe (on top of build_exe.DEFAULT_EXCLUDE)
    local_only: tuple[str, ...] = ()  # local-only modules (.git/info/exclude): the build stops if one gets in
    trim: tuple[str, ...] = ()       # globs inside _internal to delete (on top of build_exe.DEFAULT_TRIM)
    company: str = "FluffyTeddyy"
    exclude_names: tuple[str, ...] = ()  # file names left out of the Python zip (on top of MAINTAINER_TOOLS)
    # The Python edition's small updates: each release also gets ...-Python-files.json (every file
    # with its size and SHA-256) and ...-Python-update.zip (only what changed since the last release),
    # so an update downloads the changed files only (see make_release and self_update).
    python_update: bool = False
    # Files (relative to root) attached to each release as they are, after the zips: e.g. a lone
    # installer people can download on its own.
    attach: tuple[str, ...] = ()


def parse_version(v: str) -> tuple:
    """"v1.2" -> (1, 2, 0): versions compare as tuples."""
    parts = []
    for p in v.strip().lstrip("vV").split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts + [0] * (3 - len(parts)))


def local_version(root: Path) -> str:
    """The VERSION in root ("0" if there's none)."""
    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"
