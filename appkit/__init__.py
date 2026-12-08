"""appkit: auto-update, exe build and one-command releases, shared by FluffyTeddyy's Windows apps.

The canonical copy lives in its own repository; each app has a copy in its appkit/ folder, written
by that repository's sync.py (see SOURCE.txt). Don't edit an app's copy: change the canonical one,
run its tests, then sync it into every app.

    appkit.info            AppInfo / ReleaseInfo: what an app tells appkit about itself
    appkit.fetch           GitHub releases: the latest one, downloads, safe unpacking
    appkit.self_update     the Python edition's updater (run.bat runs it before every start)
    appkit.exe_update      the exe edition's updater (the exe checks on start; --finish-update)
    appkit.exe_entry       the exe's entry point: --selftest, --finish-update, --run <tool>
    appkit.make_release    builds the Python edition's zip       (maintainer only)
    appkit.build_exe       builds the exe edition with PyInstaller (maintainer only)
    appkit.publish_release bumps VERSION, builds, commits, pushes, creates the GitHub release
    appkit/setup_python.bat  finds or installs Python 3.12, makes .venv, installs requirements.txt
"""
from .info import AppInfo, ReleaseInfo, local_version, parse_version  # noqa: F401
