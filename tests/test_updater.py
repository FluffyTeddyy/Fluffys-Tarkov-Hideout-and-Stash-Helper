"""The self-updater with the helper's settings: a newer release replaces the app's files but never
your progress or settings. (The updater itself is shared and tested in the appkit repository.)"""
import dataclasses
import sys
import zipfile
from pathlib import Path

from appkit import self_update
from hideouthelper.appinfo import APP
from tools import make_release

ROOT = Path(__file__).resolve().parent.parent


def _install_fresh(zip_path: Path, dest: Path) -> Path:
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(dest)
    return dest / make_release.TOP


def test_update_keeps_progress_and_replaces_code(tmp_path):
    v1 = make_release.build(tmp_path / "dist1")
    names = zipfile.ZipFile(v1).namelist()
    top = make_release.TOP
    assert f"{top}/hideouthelper/app.py" in names and f"{top}/MANIFEST.txt" in names
    assert f"{top}/tools/self_update.py" in names and f"{top}/tools/slim.py" in names
    assert f"{top}/hideouthelper/appinfo.py" in names
    assert {f"{top}/appkit/{n}" for n in ("__init__.py", "self_update.py", "fetch.py", "info.py", "exe_update.py",
                                           "setup_python.bat")} <= set(names)
    assert not any("/tests/" in n or n.endswith(("make_release.py", "publish_release.py", "build_exe.py",
                                                  "release_config.py", "state.json", "config.json"))
                   for n in names)
    assert v1.name.endswith("-Python.zip")  # self_update and exe_update tell the release files apart by name

    app = _install_fresh(v1, tmp_path / "user")
    (app / "state.json").write_text('{"levels": {"x": 2}}', encoding="utf-8")
    (app / "state.json.bak").write_text("backup", encoding="utf-8")
    (app / "config.json").write_text('{"hotkey": "F8"}', encoding="utf-8")
    (app / "data" / "cache").mkdir(parents=True)
    (app / "data" / "cache" / "pve_hideout.json").write_text("{}", encoding="utf-8")

    # a "newer release": changed code, a new file, one file dropped, and a stray state.json
    src = tmp_path / "v2" / top
    with zipfile.ZipFile(v1) as z:
        z.extractall(tmp_path / "v2")
    (src / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    (src / "hideouthelper" / "new_module.py").write_text("X = 1\n", encoding="utf-8")
    (src / "hideouthelper" / "winutil.py").unlink()
    (src / "state.json").write_text("{}", encoding="utf-8")
    manifest = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file())
    (src / "MANIFEST.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    v2 = tmp_path / "v2.zip"
    with zipfile.ZipFile(v2, "w") as z:
        for p in src.rglob("*"):
            if p.is_file():
                z.write(p, f"{top}/{p.relative_to(src).as_posix()}")

    self_update.install_zip(dataclasses.replace(APP, root=app), v2, "9.9.9")
    assert (app / "VERSION").read_text(encoding="utf-8").strip() == "9.9.9"
    assert (app / "hideouthelper" / "new_module.py").exists()
    assert not (app / "hideouthelper" / "winutil.py").exists()  # dropped by the new version
    assert (app / "state.json").read_text(encoding="utf-8") == '{"levels": {"x": 2}}'
    assert (app / "state.json.bak").read_text(encoding="utf-8") == "backup"
    assert (app / "config.json").read_text(encoding="utf-8") == '{"hotkey": "F8"}'
    assert (app / "data" / "cache" / "pve_hideout.json").exists()


def test_the_live_checkout_never_updates_itself():
    assert (ROOT / ".git").exists()  # this folder is a git checkout: tools.self_update leaves it alone
    assert self_update.update(APP) == 0


def test_appkit_matches_the_canonical_copy():
    canonical = ROOT.parent / "appkit"
    if not (canonical / "sync.py").exists():
        return  # the appkit repository isn't next to this one
    sys.path.insert(0, str(canonical))
    import sync
    assert sync.differences(ROOT) == [], "edit appkit in its own repository, then run its sync.py"
