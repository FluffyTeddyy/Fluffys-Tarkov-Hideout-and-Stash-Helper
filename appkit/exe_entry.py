"""The exe's entry point (each app's packaging/exe_entry.py calls run()):

    <App>.exe [args]                  the app, like `python -m <package>`
    <App>.exe --run <tool> [args]     one of the app's tools, like `python -m <tool>` (only those listed)
    <App>.exe --finish-update ...     a new version installing itself (appkit.exe_update)
    <App>.exe --selftest              checks a build (appkit.build_exe runs it after every build)
"""
from __future__ import annotations

import sys
from typing import Callable

from .info import AppInfo


def pipes_as_stdout() -> None:
    """The exe has no console, so Python starts without sys.stdout. When something runs it with its
    output piped back (a tool's progress, the selftest's result), write to that pipe."""
    import ctypes
    import msvcrt
    import os
    k32 = ctypes.windll.kernel32
    k32.GetStdHandle.restype = ctypes.c_void_p
    invalid = ctypes.c_void_p(-1).value
    for name, which in (("stdout", -11), ("stderr", -12)):
        if getattr(sys, name) is not None:
            continue
        h = k32.GetStdHandle(which)
        if not h or h == invalid:
            continue
        try:
            fd = msvcrt.open_osfhandle(h, os.O_WRONLY)
            setattr(sys, name, open(fd, "w", encoding="utf-8", errors="replace", buffering=1))
        except OSError:
            pass


def qt_image_problems(formats=("png", "ico")) -> list[str]:
    """Image formats Qt can't read in this build (a plugin left out). Needs a Q(Core)Application."""
    from PySide6.QtGui import QImageReader
    have = {bytes(f).decode() for f in QImageReader.supportedImageFormats()}
    return [f"Qt can't read {f}" for f in formats if f not in have]


def report(problems: list[str]) -> int:
    """The selftest's last line ("selftest: ok" or the problems), and its exit code."""
    print("selftest: " + ("; ".join(problems) if problems else "ok"), flush=True)
    return 1 if problems else 0


def run(app: AppInfo, main: Callable[[], int], selftest: Callable[[], int] | None = None,
        tools: tuple[str, ...] = ()) -> int:
    args = sys.argv[1:]
    if args[:1] == ["--selftest"]:
        pipes_as_stdout()
        return selftest() if selftest else report([])
    if args[:1] == ["--finish-update"]:
        from .exe_update import finish_update
        return finish_update(app, args[1:])
    if args[:1] == ["--run"]:
        if len(args) < 2 or args[1] not in tools:
            return 2
        import runpy
        pipes_as_stdout()
        sys.argv = [args[1], *args[2:]]
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
        return 0
    return main()
