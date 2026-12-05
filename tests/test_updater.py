"""The self-updater: a newer release replaces the app's files but never your progress or settings."""
import zipfile
from pathlib import Path

from tools import make_release, self_update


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
    assert not any("/tests/" in n or n.endswith(("make_release.py", "publish_release.py", "build_exe.py",
                                                  "state.json", "config.json")) for n in names)
    assert v1.name.endswith("-Python.zip")  # self_update and exe_update tell the two zips apart by name

    app = _install_fresh(v1, tmp_path / "user")
    (app / "state.json").write_text('{"levels": {"x": 2}}', encoding="utf-8")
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

    self_update.install_zip(v2, "9.9.9", root=app)
    assert (app / "VERSION").read_text(encoding="utf-8").strip() == "9.9.9"
    assert (app / "hideouthelper" / "new_module.py").exists()
    assert not (app / "hideouthelper" / "winutil.py").exists()  # dropped by the new version
    assert (app / "state.json").read_text(encoding="utf-8") == '{"levels": {"x": 2}}'
    assert (app / "config.json").read_text(encoding="utf-8") == '{"hotkey": "F8"}'
    assert (app / "data" / "cache" / "pve_hideout.json").exists()


def test_refuses_a_zip_that_isnt_this_app(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("something/readme.txt", "hi")
    app = tmp_path / "app"
    app.mkdir()
    try:
        self_update.install_zip(bad, "1.0.0", root=app)
    except ValueError:
        pass
    else:
        raise AssertionError("installed a zip that isn't the app")
    assert list(app.iterdir()) == []


def test_version_order():
    assert self_update.parse("v1.0.10") > self_update.parse("1.0.9")
    assert self_update.parse("1.1") == self_update.parse("1.1.0")
