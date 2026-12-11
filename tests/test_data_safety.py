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


def test_wiki_links_stay_on_the_wiki(tmp_path, monkeypatch):
    from urllib.parse import urlsplit
    cache = tmp_path / "cache"
    monkeypatch.setattr(data, "CACHE_DIR", cache)
    other, odd = "5d1b36a186f7742523398434", "5d1b36a186f7742523398435"
    write_cache(cache, hideout={}, hideout_en={}, traders_en={}, tasks={"tasks": {}}, tasks_en={},
                items_en={f"{ITEM} Name": "Metal fuel tank", f"{other} Name": "Pistol grip (Black)",
                          f"{odd} Name": "Odd?name#x"})
    db = HideoutDb("pve")
    # no saved links yet: the page named like the item
    assert db.wiki_url(ITEM) == data.WIKI_BASE + "Metal_fuel_tank"
    data._save_wiki_links("pve", {
        ITEM: {"wikiLink": data.WIKI_BASE + "Metal_fuel_tank"},
        other: {"wikiLink": data.WIKI_BASE + "Pistol_grip"},       # colour variants share a page
        odd: {"wikiLink": "https://attacker.example/wiki/x"}})     # not the wiki: ignored
    assert db.wiki_url(other) == data.WIKI_BASE + "Pistol_grip"   # picks up the newly saved file
    for iid in (ITEM, other, odd):
        url = urlsplit(db.wiki_url(iid))
        assert (url.scheme, url.netloc, url.query, url.fragment) == ("https", "escapefromtarkov.fandom.com", "", "")
        assert url.path.startswith("/wiki/")
