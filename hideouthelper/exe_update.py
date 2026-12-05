"""Updates for the exe edition (HideoutHelper.exe). The Python edition updates with
tools/self_update.py, which run.bat starts.

On start the exe asks GitHub for the latest release (one request, about a second; skipped quietly
when offline or with "check_for_app_updates": false in config.json). When a newer release has the
exe zip, it is downloaded and unpacked into _update/ next to the exe, and the NEW exe is started as

    _update/<folder>/HideoutHelper.exe --finish-update <path of the running exe> <its process id>

while the running one quits. The new exe waits for the old one to close, moves the old
HideoutHelper.exe, _internal and VERSION aside (*.old), copies its own in, and starts the updated
app, which then deletes _update and the *.old copies. If copying fails the old files are put back.
Only those three are replaced: config.json, state.json, data/ and the log stay as they are.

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
import urllib.request
import zipfile
from pathlib import Path

log = logging.getLogger(__name__)

EXE_NAME = "HideoutHelper.exe"
REPLACED = ("_internal", "VERSION")  # besides the exe itself
UPDATE_DIR = "_update"
FINISH_FLAG = "--finish-update"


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
    from tools.self_update import HEADERS
    req = urllib.request.Request(url, headers={**HEADERS, "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            done += len(chunk)
            if progress and progress(done, total) is False:
                raise InterruptedError("cancelled")


def unpack(zpath: Path, root: Path) -> Path:
    """Unpacks a release's exe zip into root/_update; returns the folder holding the new exe."""
    dest = root / UPDATE_DIR
    shutil.rmtree(dest, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():  # refuse anything that would land outside the folder
            if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
                raise ValueError(f"unsafe path in update: {name}")
        z.extractall(dest)
    found = [p.parent for p in dest.rglob(EXE_NAME) if (p.parent / "_internal").is_dir()]
    if len(found) != 1 or not (found[0] / "VERSION").is_file():
        raise ValueError("the update zip doesn't look like this app")
    return found[0]


def start_new_version(new_dir: Path) -> None:
    """Starts the new exe in update mode; the caller must quit right after."""
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(new_dir / EXE_NAME), FINISH_FLAG, str(Path(sys.executable).resolve()), str(os.getpid())],
                     cwd=str(new_dir), creationflags=flags, close_fds=True)


def leftovers(root: Path) -> list[Path]:
    names = [UPDATE_DIR, UPDATE_DIR + ".zip", EXE_NAME + ".old"] + [n + ".old" for n in REPLACED]
    return [root / n for n in names if (root / n).exists()]


def clean_up(root: Path | None = None, tries: int = 30) -> None:
    """Deletes what an update left behind. Runs in the background: the process that did the update
    may take a moment to close."""
    root = root or app_dir()
    if not leftovers(root):
        return

    def run():
        for _ in range(tries):
            for p in leftovers(root):
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    try:
                        p.unlink()
                    except OSError:
                        pass
            if not leftovers(root):
                return
            time.sleep(1)
    threading.Thread(target=run, daemon=True, name="update-cleanup").start()


def run_update_ui(cfg: dict, local_version: str) -> bool:
    """Checks for a newer exe and installs it with a progress window. True = the new version is
    starting and this one has to quit; False = carry on (up to date, offline, cancelled, failed)."""
    if cfg.get("check_for_app_updates", True) is False:
        return False
    rel = check(local_version)
    if not rel:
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
    target = exe.parent
    pairs = [(new_dir / EXE_NAME, exe)] + [(new_dir / n, target / n) for n in REPLACED]
    for new, _ in pairs:
        if not new.exists():
            raise FileNotFoundError(new)
    moved: list[tuple[Path, Path]] = []
    created: list[Path] = []
    try:
        for _, cur in pairs:
            old = cur.with_name(cur.name + ".old")
            _retry(lambda: _remove(old))
            if cur.exists():
                _retry(lambda: cur.rename(old))
                moved.append((cur, old))
        for new, cur in pairs:
            created.append(cur)
            if new.is_dir():
                shutil.copytree(new, cur)
            else:
                shutil.copy2(new, cur)
    except Exception:
        for cur in created:
            try:
                _remove(cur)
            except OSError:
                pass
        for cur, old in moved:
            try:
                if not cur.exists():
                    old.rename(cur)
            except OSError:
                pass
        raise


def _note(target: Path, msg: str) -> None:
    try:
        with open(target / "hideouthelper.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" INFO update: {msg}\n")
    except OSError:
        pass


def finish_update(args: list[str]) -> int:
    """Entry point of --finish-update <old exe> <old pid> (see the module notes)."""
    if len(args) < 2:
        return 2
    exe, pid = Path(args[0]), int(args[1])
    new_dir = app_dir()
    _wait_for_exit(pid)
    try:
        swap(new_dir, exe)
        _note(exe.parent, f"installed {(new_dir / 'VERSION').read_text(encoding='utf-8').strip()}")
    except Exception as e:
        _note(exe.parent, f"failed: {e!r}")
        ctypes.windll.user32.MessageBoxW(None, f"Couldn't install the update ({e}).\n\n"
                                         "Starting the current version; it tries again next time.",
                                         "Hideout Helper update", 0x30)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=flags, close_fds=True)
    return 0
