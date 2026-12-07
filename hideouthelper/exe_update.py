"""Updates for the exe edition (HideoutHelper.exe). The Python edition updates with
tools/self_update.py, which run.bat starts.

On start the exe asks GitHub for the latest release (one request, about a second; skipped quietly
when offline or with "check_for_app_updates": false in config.json). When a newer release has the
exe zip, it is downloaded and unpacked into _update/ next to the exe, and the NEW exe is started as

    _update/<folder>/HideoutHelper.exe --finish-update <path of the running exe> <its process id>

while the running one quits. The new exe waits for the old one to close, moves the old
HideoutHelper.exe, _internal and VERSION aside (*.old), copies its own in, and starts the updated
app, which then deletes _update and the *.old copies. Only those three are replaced: config.json,
state.json, data/ and the log stay as they are. If copying fails (most often: another copy of the
helper is still running), the old files are put back and you can quit that copy and retry, or start
the current version with --skip-update, so it doesn't download the same update again straight away.

Keep the --finish-update arguments as they are: an installed exe hands them to the next version.
"""
from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

EXE_NAME = "HideoutHelper.exe"
REPLACED = ("_internal", "VERSION")  # besides the exe itself
UPDATE_DIR = "_update"
FINISH_FLAG = "--finish-update"
# A restart after an update couldn't be installed: start without checking for updates this time.
# Versions up to 1.2.0 don't know it (see _knows_skip_flag).
SKIP_FLAG = "--skip-update"
_cleanup: threading.Thread | None = None  # clean_up's thread, so an update waits for it
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
MB_WARNING, MB_ERROR, MB_RETRYCANCEL, IDRETRY = 0x30, 0x10, 0x5, 4


# ---------- in the running app ----------
def app_dir() -> Path:
    return Path(sys.executable).resolve().parent


def check(local_version: str) -> dict | None:
    """The newer release if there is one with an exe zip, else None (also when offline)."""
    from tools import self_update
    try:
        rel = self_update.latest()
    except Exception as e:  # offline, GitHub down, rate limited...
        log.info("Couldn't check for updates: %s", e)
        return None
    if not rel or not rel.get("exe_zip_url"):
        return None
    if self_update.parse(rel["version"]) <= self_update.parse(local_version):
        return None
    return rel


def download(url: str, dest: Path, progress=None) -> None:
    """progress(done_bytes, total_bytes) -> False cancels (raises InterruptedError)."""
    from tools import self_update
    self_update.download(url, dest, progress)


def unpack(zpath: Path, root: Path) -> Path:
    """Unpacks a release's exe zip into root/_update; returns the folder holding the new exe."""
    dest = root / UPDATE_DIR
    shutil.rmtree(dest, ignore_errors=True)
    from tools import self_update
    self_update.safe_extract(zpath, dest)
    found = [p.parent for p in dest.rglob(EXE_NAME) if (p.parent / "_internal").is_dir()]
    if len(found) != 1 or not (found[0] / "VERSION").is_file():
        raise ValueError("the update zip doesn't look like this app")
    return found[0]


def start_new_version(new_dir: Path) -> None:
    """Starts the new exe in update mode; the caller must quit right after."""
    subprocess.Popen([str(new_dir / EXE_NAME), FINISH_FLAG, str(Path(sys.executable).resolve()), str(os.getpid())],
                     cwd=str(new_dir), creationflags=_DETACHED, close_fds=True)


def _parts(root: Path) -> list[Path]:
    """What an update replaces: the exe, _internal and VERSION."""
    return [root / EXE_NAME, *(root / n for n in REPLACED)]


def _old(p: Path) -> Path:
    return p.with_name(p.name + ".old")


def leftovers(root: Path) -> list[Path]:
    """What an update left behind. A *.old copy whose original is missing is not a leftover: after an
    install that couldn't be undone it's the only copy of the program (finish_update puts it back)."""
    found = [root / UPDATE_DIR, root / (UPDATE_DIR + ".zip")] + [_old(p) for p in _parts(root) if p.exists()]
    return [p for p in found if p.exists()]


def clean_up(root: Path | None = None, tries: int = 30) -> threading.Thread | None:
    """Deletes what an update left behind. Runs in the background: the process that did the update
    may take a moment to close."""
    root = root or app_dir()
    if not leftovers(root):
        return None

    def run():
        for _ in range(tries):
            for p in leftovers(root):
                try:
                    _remove(p)
                except OSError:
                    pass
            if not leftovers(root):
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


def run_update_ui(cfg: dict, local_version: str) -> bool:
    """Checks for a newer exe and installs it with a progress window. True = the new version is
    starting and this one has to quit; False = carry on (up to date, offline, cancelled, failed)."""
    if cfg.get("check_for_app_updates", True) is False:
        return False
    rel = check(local_version)
    if not rel:
        return False
    if not wait_for_clean_up():
        log.info("The last update's files are still in use; installing %s next time", rel["version"])
        return False
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

    root = app_dir()
    notes = rel["notes"][:600]
    dlg = QProgressDialog(f"Updating Hideout Helper to {rel['version']} (you have {local_version})…"
                          + (f"\n\n{notes}" if notes else ""), "Skip for now", 0, 100)
    dlg.setWindowTitle("Hideout Helper update")
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.setMinimumWidth(460)
    dlg.setMinimumDuration(0)
    dlg.setValue(0)
    total_guess = rel.get("exe_zip_size") or 0

    def progress(done, total):
        total = total or total_guess
        if total:
            dlg.setValue(min(99, int(done * 100 / total)))
        QApplication.processEvents()
        return not dlg.wasCanceled()

    zpath = root / (UPDATE_DIR + ".zip")
    try:
        download(rel["exe_zip_url"], zpath, progress)
        dlg.setLabelText(f"Installing Hideout Helper {rel['version']}…")
        dlg.setCancelButton(None)
        QApplication.processEvents()
        new_dir = unpack(zpath, root)
        start_new_version(new_dir)
        log.info("Update to %s downloaded; the new version takes over", rel["version"])
        return True
    except InterruptedError:
        log.info("Update to %s skipped", rel["version"])
    except Exception as e:  # never stop the app from starting
        log.exception("Update to %s failed", rel["version"])
        QMessageBox.warning(None, "Hideout Helper update",
                            f"Couldn't install the update to {rel['version']} ({e}).\n\n"
                            "Starting the current version; it tries again next time.")
    finally:
        dlg.close()
        try:
            zpath.unlink()
        except OSError:
            pass
    clean_up(root)
    return False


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


def swap(new_dir: Path, exe: Path) -> None:
    """Replaces exe (and the _internal and VERSION next to it) with the ones in new_dir.
    On failure everything is put back as it was and the error is raised."""
    pairs = list(zip(_parts(new_dir), _parts(exe.parent)))
    for new, _ in pairs:
        if not new.exists():
            raise FileNotFoundError(new)
    created: list[Path] = []
    try:
        for _, cur in pairs:  # a stale *.old goes first, so every *.old left is one this moved aside
            _retry(lambda: _remove(_old(cur)))
            if cur.exists():
                _retry(lambda: cur.rename(_old(cur)))
        for new, cur in pairs:
            created.append(cur)
            if new.is_dir():
                shutil.copytree(new, cur)
            else:
                shutil.copy2(new, cur)
    except Exception:
        for cur in created:
            try:
                _retry(lambda: _remove(cur))
            except OSError:
                pass
        _repair(exe)
        raise


def _note(target: Path, msg: str) -> None:
    try:
        with open(target / "hideouthelper.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" INFO update: {msg}\n")
    except OSError:
        pass


def _message(text: str, flags: int) -> int:
    """A Windows message box (the finishing exe has no Qt window); returns the button clicked."""
    return ctypes.windll.user32.MessageBoxW(None, text, "Hideout Helper update", flags)


def _knows_skip_flag(target: Path) -> bool:
    """Whether the installed (old) version understands SKIP_FLAG: every version after 1.2.0 does.
    An older one would download the same update again at once, so it isn't restarted."""
    try:
        from tools import self_update
        return self_update.parse(self_update.local_version(target)) > self_update.parse("1.2.0")
    except Exception:
        return False


def _repair(exe: Path) -> None:
    """After a failed install: anything still missing (the rollback couldn't put it back) comes back
    from its *.old copy."""
    for cur in _parts(exe.parent):
        old = _old(cur)
        if not cur.exists() and old.exists():
            try:
                _retry(lambda: old.rename(cur))
            except OSError:
                pass


def _start(exe: Path, args: list[str], target: Path) -> None:
    try:
        subprocess.Popen([str(exe), *args], cwd=str(target), creationflags=_DETACHED, close_fds=True)
    except OSError as e:
        _note(target, f"couldn't start {exe.name}: {e!r}")
        _message(f"Couldn't start the Hideout Helper ({e}).\n\nIts files are in {target}. If it doesn't start, "
                 "download it again from the project page (your progress in state.json stays).", MB_ERROR)


def finish_update(args: list[str]) -> int:
    """Entry point of --finish-update <old exe> <old pid> (see the module notes)."""
    if len(args) < 2:
        return 2
    exe, pid = Path(args[0]), int(args[1])
    target = exe.parent
    new_dir = app_dir()
    _wait_for_exit(pid)
    knows_skip = _knows_skip_flag(target)
    while True:
        try:
            swap(new_dir, exe)
            break
        except Exception as e:
            _note(target, f"failed: {e!r}")
            then = ("Cancel starts the current version; it tries the update again next time." if knows_skip else
                    "Cancel: start the helper again yourself later; it tries the update again then.")
            if _message(f"Couldn't install the update ({e}).\n\nIs the Hideout Helper still open in another "
                        f"window? Close it there, then click Retry.\n\n{then}",
                        MB_WARNING | MB_RETRYCANCEL) == IDRETRY:
                continue
            _repair(exe)
            if knows_skip:
                _start(exe, [SKIP_FLAG], target)
            return 1
    _note(target, f"installed {(new_dir / 'VERSION').read_text(encoding='utf-8').strip()}")
    _start(exe, [], target)
    return 0
