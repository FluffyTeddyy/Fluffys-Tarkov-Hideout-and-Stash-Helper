"""The exe edition's updater with the helper's settings: finishing an update keeps your progress,
and the messages name the helper. (The updater itself is shared and tested in the appkit repository:
small updates, swapping, rolling back, Retry/Cancel.)"""
import json
import sys
from pathlib import Path

from appkit import exe_update
from hideouthelper.appinfo import APP

ROOT = Path(__file__).resolve().parent.parent


def _fake_app(folder: Path, version: str, marker: str) -> Path:
    (folder / "_internal" / "PySide6").mkdir(parents=True)
    (folder / APP.exe_name).write_text(f"exe {marker}", encoding="utf-8")
    (folder / "_internal" / "lib.dll").write_text(f"lib {marker}", encoding="utf-8")
    (folder / "_internal" / "PySide6" / "Qt6Core.dll").write_text(f"qt {marker}", encoding="utf-8")
    (folder / "VERSION").write_text(version + "\n", encoding="utf-8")
    return folder


def test_finish_update_keeps_player_files(tmp_path, monkeypatch):
    app = _fake_app(tmp_path / "Tarkov-Hideout-Helper", "1.3.0", "old")
    for name, text in {"state.json": '{"levels": {"x": 2}}', "config.json": '{"hotkey": "F8"}'}.items():
        (app / name).write_text(text, encoding="utf-8")
    (app / "data" / "cache").mkdir(parents=True)
    (app / "data" / "cache" / "pve_hideout.json").write_text("{}", encoding="utf-8")
    new = _fake_app(app / "_update" / "Tarkov-Hideout-Helper", "1.4.0", "new")
    (new / "README.md").write_text("readme", encoding="utf-8")
    (new / "state.json").write_text("{}", encoding="utf-8")  # a release never should, but just in case
    (new / "MANIFEST.txt").write_text("MANIFEST.txt\nREADME.md\n", encoding="utf-8")
    started = []
    monkeypatch.setattr(exe_update, "app_dir", lambda: new)
    monkeypatch.setattr(exe_update, "_wait_for_exit", lambda pid, timeout_s=60: None)
    monkeypatch.setattr(exe_update.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))

    assert exe_update.finish_update(APP, [str(app / APP.exe_name), "1"]) == 0
    assert (app / APP.exe_name).read_text(encoding="utf-8") == "exe new"
    assert (app / "_internal" / "PySide6" / "Qt6Core.dll").read_text(encoding="utf-8") == "qt new"
    assert (app / "VERSION").read_text(encoding="utf-8").strip() == "1.4.0"
    assert (app / "README.md").read_text(encoding="utf-8") == "readme"
    assert json.loads((app / "state.json").read_text(encoding="utf-8")) == {"levels": {"x": 2}}
    assert (app / "config.json").read_text(encoding="utf-8") == '{"hotkey": "F8"}'
    assert (app / "data" / "cache" / "pve_hideout.json").exists()
    assert "installed 1.4.0" in (app / "hideouthelper.log").read_text(encoding="utf-8")
    assert started == [[str(app / APP.exe_name)]]


def test_failed_install_names_the_helper(tmp_path, monkeypatch):
    app = _fake_app(tmp_path / "app", "1.3.0", "old")
    new = _fake_app(tmp_path / "new", "1.4.0", "new")
    boxes, started = [], []
    monkeypatch.setattr(exe_update, "app_dir", lambda: new)
    monkeypatch.setattr(exe_update, "_wait_for_exit", lambda pid, timeout_s=60: None)

    def busy(a, new_dir, exe):
        raise PermissionError("in use")
    monkeypatch.setattr(exe_update, "swap", busy)
    monkeypatch.setattr(exe_update, "_message", lambda a, text, flags: boxes.append(text) or 2)
    monkeypatch.setattr(exe_update, "_start", lambda a, exe, args, target: started.append(args))
    assert exe_update.finish_update(APP, [str(app / APP.exe_name), "1"]) == 1
    assert "Hideout Helper still open in another window" in boxes[0]
    assert started == [[exe_update.SKIP_FLAG]]  # 1.3.0 knows it: no update loop


def test_exe_entry_and_release_settings():
    sys.path.insert(0, str(ROOT / "packaging"))
    import exe_entry
    from tools.release_config import RELEASE
    assert callable(exe_entry.selftest)
    assert (ROOT / RELEASE.icon).exists()
    assert APP.exe_name == "HideoutHelper.exe"  # installed exes look for this name
