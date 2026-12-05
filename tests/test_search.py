"""The search box: finding items by name and telling whether the hideout still needs them."""
import pytest

from hideouthelper.data import HideoutDb, ItemReq, refresh_data
from hideouthelper.state import State, sell_advice


@pytest.fixture(scope="module")
def db():
    problems = refresh_data("pve")
    assert not problems, problems
    return HideoutDb("pve")


def first(db, query):
    return db.item_name(db.search(query)[0])


def test_search_finds_by_name_and_short_name(db):
    assert first(db, "wires") == "Bundle of wires"
    assert first(db, "corrugated hose") == "Corrugated hose"
    assert first(db, "RUB") == "Roubles"  # short name, exact
    assert {db.item_name(i) for i in db.search("cpu")[:2]} == {"PC CPU", "CPU fan"}


def test_search_skips_matches_inside_words_when_better_ones_exist(db):
    # "gpu" is inside "Magpul", but the graphics card's short name is GPU
    assert [db.item_name(i) for i in db.search("gpu")] == ["Graphics card"]
    assert db.search("") == []
    assert db.search("zzzz no such item") == []


def wires_of(db):
    sec = db.by_name("Security")
    return sec, next(q for q in sec.level(3).items if q.count == 10)


def test_sell_advice_counts_every_unbuilt_level(db, tmp_path):
    st = State(tmp_path / "s.json")
    for s in db.stations.values():
        st.set_level(s, s.max_level)  # everything built...
    sec, wires = wires_of(db)
    st.set_level(sec, 2)               # ...except Security 3 (and 4, if it has one)
    adv = sell_advice(st, db, wires.item_id)
    assert {(u.station.name, u.when) for u in adv.uses} >= {("Security", "next")}
    assert all(u.station.name == "Security" for u in adv.uses)
    assert adv.spare is None           # never scanned
    st.set_have(wires, adv.needed + 7)
    assert sell_advice(st, db, wires.item_id).spare == 7
    st.set_have(wires, 1)
    assert sell_advice(st, db, wires.item_id).spare == 0


def test_sell_advice_nothing_needed_and_unknown_levels(db, tmp_path):
    st = State(tmp_path / "s.json")
    sec, wires = wires_of(db)
    adv = sell_advice(st, db, wires.item_id)  # no levels known at all
    assert adv.needed == 0 and adv.maybe and all(u.when == "unknown" for u in adv.uses)
    for s in db.stations.values():
        st.set_level(s, s.max_level)
    adv = sell_advice(st, db, wires.item_id)
    assert adv.uses == [] and adv.needed == 0
    st.set_have(ItemReq(wires.item_id, 0, False), 30)
    assert sell_advice(st, db, wires.item_id).spare == 30


def test_hidden_stations_dont_count(db, tmp_path):
    st = State(tmp_path / "s.json")
    for s in db.stations.values():
        st.set_level(s, s.max_level)
    sec, wires = wires_of(db)
    st.set_level(sec, 2)
    st.hidden.add(sec.id)
    assert sell_advice(st, db, wires.item_id).uses == []


def item(db, name):
    return next(k for k, v in db.item_names.items() if v == name)


def test_quests_that_take_it_found_in_raid(db, tmp_path):
    qs = {q.name: q for q in db.quest_uses[item(db, "Fleece fabric")]}
    assert qs["Textile - Part 2"].count == 10 and qs["Textile - Part 2"].trader == "Ragman"
    # Textile Part 1 has a USEC and a BEAR copy with the same hand-ins: listed once, for both
    t1 = [q for q in db.quest_uses[item(db, "Ripstop fabric")] if q.name == "Textile - Part 1"]
    assert len(t1) == 1 and t1[0].faction == "Any"
    # "any of these" hand-ins with lots of items (any weapon...) aren't listed
    assert all(q.kinds <= 10 for uses in db.quest_uses.values() for q in uses)


def test_done_quests_stop_counting(db, tmp_path):
    st = State(tmp_path / "s.json")
    fleece = item(db, "Fleece fabric")
    assert "Textile - Part 2" in {q.name for q in sell_advice(st, db, fleece).quests}
    st.set_quest_done("Textile - Part 2", True)
    st.save()
    adv = sell_advice(State(tmp_path / "s.json"), db, fleece)  # survives a restart
    assert "Textile - Part 2" not in {q.name for q in adv.quests}
    assert "Textile - Part 2" in {q.name for q in adv.done_quests}
