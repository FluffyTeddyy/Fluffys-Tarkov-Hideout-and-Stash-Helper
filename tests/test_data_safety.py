"""Downloaded tarkov.dev data must not reach file paths or Qt rich text unchecked."""
import json

from hideouthelper import data
from hideouthelper.data import HideoutDb, Station

ITEM = "5d1b36a186f7742523398433"
BAD_ID = "..\\..\\..\\Desktop\\photo"
TAG = '<img src="file://attacker.example/s/a.png">'


def write_cache(cache, **files):
    cache.mkdir(parents=True)
    for name, content in files.items():
        (cache / f"pve_{name}.json").write_text(json.dumps({"data": content}), encoding="utf-8")


def test_icon_paths_stay_in_the_icon_folder():
    icons = data.ICON_DIR.resolve()
    assert data.icon_path(ITEM) == data.ICON_DIR / f"{ITEM}.png"  # real ids keep their cached file
    assert data.icon_path(BAD_ID).resolve().parent == icons
    st = Station("s", "Lavatory", "a\\..\\..\\..\\x")
    assert data.station_icon_path(st).resolve().parent == icons
    assert data.station_icon_path(Station("s", "Lavatory", "lavatory")).name == "station-lavatory.png"


def test_names_lose_html_tags(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setattr(data, "CACHE_DIR", cache)
    level = {"level": 1, "itemRequirements": [{"item": ITEM, "count": 1}], "stationLevelRequirements": [],
             "traderRequirements": [{"trader": "t1", "value": 2}], "skillRequirements": []}
    write_cache(cache,
                hideout={"s1": {"name": "s1 Name", "normalizedName": "lavatory", "levels": [level]}},
                hideout_en={"s1 Name": f"Lava{TAG}tory"},
                items_en={f"{ITEM} Name": f"Metal fuel tank{TAG}", f"{ITEM} ShortName": "<b>Tank</b>"},
                traders_en={"t1 Nickname": f"Pra{TAG}por"},
                tasks={"tasks": {"q1": {"id": "q1", "name": "q1 name", "trader": "t1", "objectives": [
                    {"type": "giveItem", "foundInRaid": True, "items": [ITEM], "count": 1}]}}},
                tasks_en={"q1 name": f"Shortage{TAG}"})
    db = HideoutDb("pve")
    shown = [db.item_name(ITEM), db.short_name(ITEM), db.stations["s1"].name, db.trader_names["t1"],
             db.stations["s1"].level(1).traders[0][0], db.quest_uses[ITEM][0].name]
    assert not any("<" in s or ">" in s for s in shown), shown
    assert db.item_name(ITEM).startswith("Metal fuel tank") and db.short_name(ITEM) == "bTank/b"
