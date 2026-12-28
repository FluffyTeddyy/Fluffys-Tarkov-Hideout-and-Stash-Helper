"""The exe edition's updater. (The Python edition updates with appkit.self_update, from run.bat.)

On start the exe asks GitHub for the latest release (one request, about a second; skipped quietly
when offline or with "check_for_app_updates": false in config.json). When a newer release has the
exe zip, the new version is put together in _update/ next to the exe, from one of two downloads:

- the small update zip (usually a few MB): when every file this install lacks is in it. The
  release's file list (...-Windows-files.json) has each file's size and SHA-256; files this install
  already has (Qt, OpenCV... in _internal) are copied from here, and every file is checked.
- the full exe zip otherwise, or if anything about the small one doesn't add up.

Then the NEW exe is started as

    _update/<folder>/<App>.exe --finish-update <path of the running exe> <its process id> [args]

while the running one quits. The new exe waits for the old one to close, moves the old exe,
_internal and VERSION aside (*.old), copies its own in, then copies the release's other files
(data, README...) like the Python edition's updater does: the player's files (AppInfo.keep) stay.
Then it starts the updated app (with the same args), which deletes _update and the *.old copies.
If copying the program fails (most often: another copy of the app is still running), the old files
are put back, and the player can close that copy and retry, or start the current version with
--skip-update, so it doesn't download the same update again straight away.

Keep the --finish-update arguments as they are: an installed exe hands them to the next version.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import fetch
from .info import AppInfo, local_version, parse_version

log = logging.getLogger("appkit.exe_update")

REPLACED = ("_internal", "VERSION")  # besides the exe itself
UPDATE_DIR = "_update"
FINISH_FLAG = "--finish-update"
# A restart after an update couldn't be installed: start without checking for updates this time.
# Versions up to AppInfo.skip_flag_after don't know it (see _knows_skip_flag).
SKIP_FLAG = "--skip-update"
MB_WARNING, MB_ERROR, MB_RETRYCANCEL, IDRETRY = 0x30, 0x10, 0x5, 4
_cleanup: threading.Thread | None = None  # clean_up's thread, so an update waits for it
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


# ---------- in the running app ----------
def app_dir() -> Path:
    return Path(sys.executable).resolve().parent


def check(app: AppInfo, current: str) -> dict | None:
    """The newer release if there is one with an exe zip, else None (also when offline)."""
    try:
        rel = fetch.latest(app)
    except Exception as e:  # offline, GitHub down, rate limited...
        log.info("Couldn't check for %s updates: %s", app.name, e)
        return None
    if not rel or not rel.get("exe_zip_url"):
        return None
    if parse_version(rel["version"]) <= parse_version(current):
        log.info("%s %s is up to date", app.name, current)
        return None
    return rel


def _extract(zpath: Path, root: Path) -> Path:
    dest = root / UPDATE_DIR
    shutil.rmtree(dest, ignore_errors=True)
    fetch.safe_extract(zpath, dest)
    return dest


def unpack(app: AppInfo, zpath: Path, root: Path) -> Path:
    """Unpacks a release's exe zip into root/_update; returns the folder holding the new exe."""
    dest = _extract(zpath, root)
    found = [p.parent for p in dest.rglob(app.exe_name) if (p.parent / "_internal").is_dir()]
    if len(found) != 1 or not (found[0] / "VERSION").is_file():
        raise ValueError(f"the update zip doesn't look like {app.name}")
    return found[0]


# ---------- the small update ----------
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


_digests: dict[str, tuple[int, int, str]] = {}  # path -> (size, mtime, sha256): each file hashed once


def _same(p: Path, size: int, digest: str) -> bool:
    """p is the listed file. A file already hashed (the check before an update, then the copy) isn't
    hashed again unless it changed since (size or modification time)."""
    try:
        st = p.stat()
        if st.st_size != size:
            return False
        key = str(p.resolve())
        known = _digests.get(key)
        if known is None or known[:2] != (st.st_size, st.st_mtime_ns):
            known = _digests[key] = (st.st_size, st.st_mtime_ns, sha256(p))
        return known[2] == digest
    except OSError:
        return False


def files_needed(files: dict, root: Path, tick=None) -> list[str]:
    """The files of a release (its file list) this install doesn't have as they are. tick() after
    each file (the update window stays responsive while ~200 MB are checked)."""
    need = []
    for n, (size, digest) in files.items():
        if not _same(root / n, size, digest):
            need.append(n)
        if tick:
            tick()
    return need


def fetch_file_list(app: AppInfo, url: str, expected_size: int = 0, expected_digest: str = "") -> dict:
    raw = fetch.read_bytes(app, url, expected_size=expected_size, expected_digest=expected_digest)
    lst = json.loads(raw.decode("utf-8"))
    if not isinstance(lst.get("files"), dict) or not isinstance(lst.get("update_zip"), list):
        raise ValueError("unexpected file list")
    bad = [n for n in [*lst["files"], *lst["update_zip"]] if not isinstance(n, str) or fetch.unsafe(n)]
    if bad:  # the same rule as zip entries: every file stays inside the install
        raise ValueError(f"unsafe path in file list: {bad[0]}")
    return lst


def small_update(app: AppInfo, rel: dict, root: Path, tick=None) -> dict | None:
    """The release's file list if its update zip has everything this install lacks, else None."""
    if not rel.get("patch_zip_url") or not rel.get("files_url"):
        return None
    lst = fetch_file_list(app, rel["files_url"],
                          expected_size=rel.get("files_size") or 0,
                          expected_digest=rel.get("files_digest") or "")
    need = files_needed(lst["files"], root, tick)
    missing = set(need) - set(lst["update_zip"])
    if missing:
        log.info("The small update lacks %d file(s) this install needs (e.g. %s): full download",
                 len(missing), sorted(missing)[0])
        return None
    return lst


def unpack_small(app: AppInfo, zpath: Path, lst: dict, root: Path, tick=None) -> Path:
    """Puts the new version together in root/_update: the update zip, plus the files this install
    already has (copied). Every file is checked against the release's list."""
    dest = _extract(zpath, root)
    found = [p.parent for p in dest.rglob(app.exe_name)]
    if len(found) != 1:
        raise ValueError(f"the update zip doesn't look like {app.name}")
    new_dir = found[0]
    files = lst["files"]
    for n, (size, digest) in files.items():
        p = new_dir / n
        if p.is_file():  # from the zip: must be exactly the listed file
            if not _same(p, size, digest):
                raise ValueError(f"{n} in the update zip isn't the listed file")
            continue
        src = root / n
        if not _same(src, size, digest):  # changed since the check: let the full zip do it
            raise ValueError(f"{n} isn't the same here any more")
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, p)
        if p.stat().st_size != size:
            raise ValueError(f"copying {n} failed")
        if tick:
            tick()
    extra = [p for p in new_dir.rglob("*") if p.is_file() and p.relative_to(new_dir).as_posix() not in files]
    if extra or not (new_dir / "_internal").is_dir() or not (new_dir / "VERSION").is_file():
        raise ValueError("the update doesn't match its file list")
    return new_dir


def start_new_version(app: AppInfo, new_dir: Path, args: list[str]) -> None:
    """Starts the new exe in update mode; the caller must quit right after."""
    subprocess.Popen([str(new_dir / app.exe_name), FINISH_FLAG, str(Path(sys.executable).resolve()),
                      str(os.getpid()), *args], cwd=str(new_dir), creationflags=_DETACHED, close_fds=True)


def _parts(app: AppInfo, folder: Path) -> list[Path]:
    """What an update replaces: the exe, _internal and VERSION."""
    return [folder / app.exe_name, *(folder / n for n in REPLACED)]


def _old(p: Path) -> Path:
    return p.with_name(p.name + ".old")


def leftovers(app: AppInfo, root: Path) -> list[Path]:
    """What an update left behind. A *.old copy whose original is missing is not a leftover: after an
    install that couldn't be undone it's the only copy of the program (finish_update puts it back)."""
    found = [root / UPDATE_DIR, root / (UPDATE_DIR + ".zip")] + [_old(p) for p in _parts(app, root) if p.exists()]
    return [p for p in found if p.exists()]


def clean_up(app: AppInfo, root: Path | None = None, tries: int = 30) -> threading.Thread | None:
    """Deletes what an update left behind. Runs in the background: the process that did the update
    may take a moment to close."""
    root = root or app_dir()
    if not leftovers(app, root):
        return None

    def run():
        for _ in range(tries):
            for p in leftovers(app, root):
                try:
                    _remove(p)
                except OSError:
                    pass
            if not leftovers(app, root):
                return
            time.sleep(1)
    global _cleanup
    t = _cleanup = threading.Thread(target=run, daemon=True, name="update-cleanup")
    t.start()
    return t


def wait_for_clean_up(timeout_s: float = 40) -> bool:
    """True once clean_up is done. An update must wait for it: it deletes _update and _update.zip,
    the very paths a new update is downloaded and unpacked to."""
    t = _cleanup
    if t is not None:
        t.join(timeout_s)
        return not t.is_alive()
    return True


def prepare(app: AppInfo, rel: dict, root: Path, zpath: Path, progress=None,
            status=lambda text, installing=False: None) -> Path:
    """Downloads the new version and puts it together in root/_update (the small update if it's
    enough, the full zip otherwise); returns the folder of the new exe."""
    def sized(size):  # GitHub may not say how big the download is: the release does
        return lambda done, total: progress(done, total or size) if progress else True

    lst = None
    try:
        status("Checking which files changed…")
        lst = small_update(app, rel, root, tick=lambda: status("Checking which files changed…"))
    except Exception as e:  # no list, offline for a moment...: the full zip still works
        log.info("No small update (%s): full download", e)
    if lst is not None:
        size = rel.get("patch_zip_size") or 0
        try:
            status(f"Downloading the changed files ({size / 1e6:.1f} MB)…")
            fetch.download(app, rel["patch_zip_url"], zpath, sized(size),
                           expected_size=size, expected_digest=rel.get("patch_zip_digest") or "")
            status("Installing…", installing=True)
            new_dir = unpack_small(app, zpath, lst, root, tick=lambda: status("Installing…", installing=True))
            log.info("Small update to %s ready (%.1f MB downloaded)", rel["version"], zpath.stat().st_size / 1e6)
            return new_dir
        except InterruptedError:
            raise
        except Exception as e:
            log.warning("The small update didn't work (%s): downloading the full version", e)
            shutil.rmtree(root / UPDATE_DIR, ignore_errors=True)
    size = rel.get("exe_zip_size") or 0
    status(f"Downloading ({size / 1e6:.0f} MB)…")
    fetch.download(app, rel["exe_zip_url"], zpath, sized(size),
                   expected_size=size, expected_digest=rel.get("exe_zip_digest") or "")
    status("Installing…", installing=True)
    return unpack(app, zpath, root)


def _notes_name(app: AppInfo) -> str:
    """The release notes travel in the new version's folder under this name (as they always have)."""
    return Path(app.notes_file).name if app.notes_file else ""


def run_update_ui(app: AppInfo, cfg: dict, current: str, args: list[str] = ()) -> bool:
    """Checks for a newer exe and installs it with a progress window (needs a QApplication).
    True = the new version is starting and this one has to quit; False = carry on (up to date,
    offline, skipped, failed). args are handed to the new version (e.g. --with-game)."""
    if cfg.get("check_for_app_updates", True) is False:
        return False
    rel = check(app, current)
    if not rel:
        return False
    if not wait_for_clean_up():
        log.info("The last update's files are still in use; installing %s next time", rel["version"])
        return False
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

    root = app_dir()
    notes = rel["notes"][:600]
    log.info("A new version of %s is out: %s (you have %s)", app.name, rel["version"], current)
    head = f"Updating {app.name} to {rel['version']} (you have {current})"
    dlg = QProgressDialog("", "Skip for now", 0, 100)
    dlg.setWindowTitle(f"{app.name} update")
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.setMinimumWidth(460)
    dlg.setMinimumDuration(0)
    dlg.setValue(0)

    def status(text, installing=False):
        dlg.setLabelText("\n".join(filter(None, (head, text))) + (f"\n\n{notes}" if notes else ""))
        if installing:
            dlg.setCancelButton(None)
        else:  # downloading (again, after a small update that didn't work out): it can be skipped
            dlg.setCancelButtonText("Skip for now")
        QApplication.processEvents()

    def progress(done, total):
        if total:
            dlg.setValue(min(99, int(done * 100 / total)))
        QApplication.processEvents()
        return not dlg.wasCanceled()

    status("")
    zpath = root / (UPDATE_DIR + ".zip")
    try:
        new_dir = prepare(app, rel, root, zpath, progress, status)
        if app.notes_file:
            from .self_update import write_notes
            write_notes(new_dir / _notes_name(app), rel)
        start_new_version(app, new_dir, list(args))
        log.info("Update to %s downloaded; the new version takes over", rel["version"])
        return True
    except InterruptedError:
        log.info("Update to %s skipped", rel["version"])
    except Exception as e:  # never stop the app from starting
        log.exception("Update to %s failed", rel["version"])
        QMessageBox.warning(None, f"{app.name} update",
                            f"Couldn't install the update to {rel['version']} ({e}).\n\n"
                            "Starting the current version; it tries again next time.")
    finally:
        dlg.close()
        try:
            zpath.unlink()
        except OSError:
            pass
    clean_up(app, root)
    return False


def update_on_start(app: AppInfo, cfg: dict, current: str, argv: list[str]) -> bool:
    """What the exe does on every start, after creating its QApplication: deletes the last update's
    leftovers, then checks for a newer version, unless SKIP_FLAG is in argv. argv: the app's
    arguments (without SKIP_FLAG's handling) that a new version gets too. True = quit now."""
    clean_up(app)
    if SKIP_FLAG in argv:
        log.info("The update couldn't be installed last time: no update check this start")
        return False
    return run_update_ui(app, cfg, current, [a for a in argv if a != SKIP_FLAG])


# ---------- in the new exe, started with --finish-update ----------
def _wait_for_exit(pid: int, timeout_s: float = 60) -> None:
    SYNCHRONIZE = 0x00100000
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(SYNCHRONIZE, False, pid)
    if h:  # no handle = it's gone already
        k32.WaitForSingleObject(h, int(timeout_s * 1000))
        k32.CloseHandle(h)


def _retry(fn, tries: int = 20):
    for i in range(tries):
        try:
            return fn()
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.5)  # an antivirus scan or the old process still letting go


def _remove(p: Path) -> None:
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()


def swap(app: AppInfo, new_dir: Path, exe: Path) -> None:
    """Replaces exe (and the _internal and VERSION next to it) with the ones in new_dir.
    On failure everything is put back as it was and the error is raised."""
    pairs = list(zip(_parts(app, new_dir), _parts(app, exe.parent)))
    for new, _ in pairs:
        if not new.exists():
            raise FileNotFoundError(new)
    created: list[Path] = []
    try:
        for _, cur in pairs:  # a stale *.old goes first, so every *.old left is one this moved aside
            if cur.exists():
                _retry(lambda: _remove(_old(cur)))
                _retry(lambda: cur.rename(_old(cur)))
            # else: a *.old without its original is the only copy (see leftovers): _repair needs it
        for new, cur in pairs:
            created.append(cur)
            if new.is_dir():
                shutil.copytree(new, cur)
            else:
                shutil.copy2(new, cur)
    except Exception:
        for cur in created:
            try:
                _retry(lambda: _remove(cur), tries=5)
            except OSError:
                pass
        _repair(app, exe)
        raise


def _note(app: AppInfo, target: Path, msg: str) -> None:
    """A line in the installed app's log."""
    try:
        log_path = target / app.log_file
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" INFO update: {msg}\n")
    except OSError:
        pass


def _message(app: AppInfo, text: str, flags: int) -> int:
    """A Windows message box (the finishing exe has no Qt window); returns the button clicked."""
    return ctypes.windll.user32.MessageBoxW(None, text, f"{app.name} update", flags)


def _knows_skip_flag(app: AppInfo, target: Path) -> bool:
    """Whether the installed (old) version understands SKIP_FLAG. An older one would download the
    same update again at once, so it isn't restarted."""
    try:
        return parse_version(local_version(target)) > parse_version(app.skip_flag_after)
    except Exception:
        return False


def _repair(app: AppInfo, exe: Path) -> None:
    """After a failed install: anything still missing (the rollback couldn't put it back) comes back
    from its *.old copy."""
    for cur in _parts(app, exe.parent):
        old = _old(cur)
        if not cur.exists() and old.exists():
            try:
                _retry(lambda: old.rename(cur))
            except OSError:
                pass


def _start(app: AppInfo, exe: Path, args: list[str], target: Path) -> None:
    try:
        subprocess.Popen([str(exe), *args], cwd=str(target), creationflags=_DETACHED, close_fds=True)
    except OSError as e:
        _note(app, target, f"couldn't start {exe.name}: {e!r}")
        _message(app, f"Couldn't start {app.name} ({e}).\n\nIts files are in {target}. If it doesn't start, "
                      f"download it again from the project page ({app.files_stay}).", MB_ERROR)


def finish_update(app: AppInfo, args: list[str]) -> int:
    """Entry point of --finish-update <old exe> <old pid> [args] (see the module notes)."""
    if len(args) < 2:
        return 2
    exe, pid, rest = Path(args[0]), int(args[1]), args[2:]
    target = exe.parent
    new_dir = app_dir()
    _wait_for_exit(pid)
    knows_skip = _knows_skip_flag(app, target)
    while True:
        try:
            swap(app, new_dir, exe)
            break
        except Exception as e:
            _note(app, target, f"failed: {e!r}")
            then = ("Cancel starts the current version; it tries the update again next time." if knows_skip else
                    f"Cancel: start {app.name} again yourself later; it tries the update again then.")
            if _message(app, f"Couldn't install the update ({e}).\n\n{app.still_running}, then click Retry."
                             f"\n\n{then}", MB_WARNING | MB_RETRYCANCEL) == IDRETRY:
                continue
            _repair(app, exe)
            if knows_skip:
                _start(app, exe, [SKIP_FLAG, *rest], target)
            return 1
    version = local_version(new_dir)
    notes = _notes_name(app)
    try:  # data, README...: the program is in place already, so a problem here isn't fatal
        from .self_update import apply_files
        swapped = [p.name + "/" if p.is_dir() else p.name for p in _parts(app, new_dir)]  # in place already
        apply_files(app, new_dir, target, skip=tuple(filter(None, (*swapped, notes))))
    except Exception as e:
        _note(app, target, f"couldn't copy all of {version}'s data files: {e!r}")
    if notes and (new_dir / notes).is_file():
        try:
            (target / app.notes_file).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(new_dir / notes, target / app.notes_file)
        except OSError:
            pass
    _note(app, target, f"installed {version}")
    _start(app, exe, rest, target)
    return 0
