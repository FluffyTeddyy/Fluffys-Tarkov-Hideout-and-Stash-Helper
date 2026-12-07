"""The exe edition's updater: picking the right zip, unpacking it, and swapping the new exe in."""
import io
import json
import zipfile
from pathlib import Path

import pytest

from hideouthelper import exe_update
from tools import self_update


def _fake_app(folder: Path, version: str, marker: str) -> Path:
    (folder / "_internal" / "PySide6").mkdir(parents=True)
    (folder / exe_update.EXE_NAME).write_text(f"exe {marker}", encoding="utf-8")
    (folder / "_internal" / "lib.dll").write_text(f"lib {marker}", encoding="utf-8")
    (folder / "_internal" / "PySide6" / "Qt6Core.dll").write_text(f"qt {marker}", encoding="utf-8")
    (folder / "VERSION").write_text(version + "\n", encoding="utf-8")
    return folder


def _zip_of(folder: Path, out: Path, top: str = "Tarkov-Hideout-Helper") -> Path:
    with zipfile.ZipFile(out, "w") as z:
        for p in folder.rglob("*"):
            if p.is_file():
                z.write(p, f"{top}/{p.relative_to(folder).as_posix()}")
    return out


def test_swap_replaces_app_and_keeps_player_files(tmp_path):
    app = _fake_app(tmp_path / "app", "1.0.0", "old")
    (app / "_internal" / "gone_in_new.dll").write_text("x", encoding="utf-8")
    for name, text in {"state.json": '{"levels": {"x": 2}}', "config.json": '{"hotkey": "F8"}'}.items():
        (app / name).write_text(text, encoding="utf-8")
    (app / "data" / "cache").mkdir(parents=True)
    (app / "data" / "cache" / "pve_hideout.json").write_text("{}", encoding="utf-8")
    new = _fake_app(tmp_path / "new", "1.1.0", "new")

    exe_update.swap(new, app / exe_update.EXE_NAME)

    assert (app / exe_update.EXE_NAME).read_text(encoding="utf-8") == "exe new"
    assert (app / "_internal" / "PySide6" / "Qt6Core.dll").read_text(encoding="utf-8") == "qt new"
    assert not (app / "_internal" / "gone_in_new.dll").exists()
    assert (app / "VERSION").read_text(encoding="utf-8").strip() == "1.1.0"
    assert (app / "state.json").read_text(encoding="utf-8") == '{"levels": {"x": 2}}'
    assert (app / "config.json").read_text(encoding="utf-8") == '{"hotkey": "F8"}'
    assert (app / "data" / "cache" / "pve_hideout.json").exists()
    # the old copies wait next to it until the updated app starts and cleans up
    assert sorted(p.name for p in exe_update.leftovers(app)) == ["HideoutHelper.exe.old", "VERSION.old", "_internal.old"]


def test_swap_puts_everything_back_when_copying_fails(tmp_path, monkeypatch):
    app = _fake_app(tmp_path / "app", "1.0.0", "old")
    new = _fake_app(tmp_path / "new", "1.1.0", "new")

    def broken_copytree(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(exe_update.shutil, "copytree", broken_copytree)
    with pytest.raises(OSError):
        exe_update.swap(new, app / exe_update.EXE_NAME)

    assert (app / exe_update.EXE_NAME).read_text(encoding="utf-8") == "exe old"
    assert (app / "_internal" / "lib.dll").read_text(encoding="utf-8") == "lib old"
    assert (app / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"
    assert exe_update.leftovers(app) == []


def test_unpack_finds_the_new_exe_and_refuses_other_zips(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    z = _zip_of(_fake_app(tmp_path / "build", "1.1.0", "new"), tmp_path / "rel.zip")
    found = exe_update.unpack(z, root)
    assert found == root / exe_update.UPDATE_DIR / "Tarkov-Hideout-Helper"
    assert (found / exe_update.EXE_NAME).exists()

    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("Tarkov-Hideout-Helper/hideouthelper/app.py", "")  # the Python edition's zip
    with pytest.raises(ValueError):
        exe_update.unpack(bad, root)

    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../outside.txt", "")
    with pytest.raises(ValueError):
        exe_update.unpack(evil, root)


def test_download_reports_progress_and_can_be_cancelled(tmp_path):
    src = tmp_path / "big.bin"
    src.write_bytes(b"x" * 600_000)
    seen = []
    exe_update.download(src.as_uri(), tmp_path / "out.bin", lambda d, t: seen.append((d, t)))
    assert (tmp_path / "out.bin").read_bytes() == src.read_bytes()
    assert seen[-1] == (600_000, 600_000)
    with pytest.raises(InterruptedError):
        exe_update.download(src.as_uri(), tmp_path / "out2.bin", lambda d, t: False)


def test_latest_tells_the_two_zips_apart(monkeypatch):
    base = "https://example.invalid/"
    rel = {"tag_name": "v1.3.0", "body": "notes", "assets": [
        {"name": "Tarkov-Hideout-Helper-1.3.0-Python.zip", "browser_download_url": base + "py", "size": 1},
        {"name": "Tarkov-Hideout-Helper-1.3.0-Windows.zip", "browser_download_url": base + "exe", "size": 70}]}

    def fake_urlopen(req, timeout=None):
        return io.BytesIO(json.dumps(rel).encode())
    monkeypatch.setattr(self_update.urllib.request, "urlopen", fake_urlopen)
    got = self_update.latest()
    assert got["zip_url"] == base + "py" and got["exe_zip_url"] == base + "exe" and got["exe_zip_size"] == 70

    rel["assets"] = rel["assets"][:1]  # a release without the exe zip
    got = self_update.latest()
    assert got["zip_url"] == base + "py" and got["exe_zip_url"] == ""


def _failing_finish(tmp_path, monkeypatch, old_version: str, answers: list[int]):
    """finish_update where swap fails until the player stops clicking Retry; returns what it started."""
    app = _fake_app(tmp_path / "app", old_version, "old")
    new = _fake_app(tmp_path / "new", "1.3.0", "new")
    monkeypatch.setattr(exe_update, "app_dir", lambda: new)
    monkeypatch.setattr(exe_update, "_wait_for_exit", lambda pid: None)
    swaps, started = [], []

    def busy_swap(new_dir, exe):
        swaps.append(exe)
        raise PermissionError("in use")
    monkeypatch.setattr(exe_update, "swap", busy_swap)
    monkeypatch.setattr(exe_update, "_message", lambda text, flags: answers.pop(0))
    monkeypatch.setattr(exe_update, "_start", lambda exe, args, target: started.append(args))
    code = exe_update.finish_update([str(app / exe_update.EXE_NAME), "1"])
    return code, swaps, started


def test_failed_install_can_be_retried_and_restarts_without_updating(tmp_path, monkeypatch):
    code, swaps, started = _failing_finish(tmp_path, monkeypatch, "1.3.0", [exe_update.IDRETRY, 2])
    assert code == 1 and len(swaps) == 2  # tried, Retry, tried again, Cancel
    assert started == [[exe_update.SKIP_FLAG]]  # so it doesn't download the same update again at once


def test_failed_install_doesnt_restart_versions_that_would_loop(tmp_path, monkeypatch):
    code, swaps, started = _failing_finish(tmp_path, monkeypatch, "1.2.0", [2])
    assert code == 1 and started == []  # 1.2.0 doesn't know --skip-update


def test_repair_and_clean_up_keep_the_only_copy(tmp_path):
    app = _fake_app(tmp_path / "app", "1.2.0", "old")
    (app / "_internal").rename(app / "_internal.old")  # a rollback that couldn't put it back
    assert exe_update.leftovers(app) == []  # never deleted as a leftover
    exe_update._repair(app / exe_update.EXE_NAME)
    assert (app / "_internal" / "lib.dll").read_text(encoding="utf-8") == "lib old"


def test_update_waits_for_the_last_clean_up(tmp_path):
    (tmp_path / exe_update.UPDATE_DIR).mkdir()
    t = exe_update.clean_up(tmp_path)
    assert t is not None and exe_update.wait_for_clean_up(5)
    assert not (tmp_path / exe_update.UPDATE_DIR).exists()
