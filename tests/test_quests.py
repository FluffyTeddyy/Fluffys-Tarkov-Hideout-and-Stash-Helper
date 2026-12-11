"""Quest unlocking, done quests and the Found-in-Raid items quests still need."""
from types import SimpleNamespace

from hideouthelper.data import HandIn, ItemReq, Quest, parse_quest_page
from hideouthelper.quests import all_done, quest_needs, statuses, with_hand_ins
from hideouthelper.state import State


def fake_db(*quests: Quest):
    return SimpleNamespace(quests={q.name: q for q in quests})


def chain_db():
    """A -> B -> C (C takes 2 FIR salewa), D needs B only started, E is USEC only, F needs one of A / E."""
    return fake_db(
        Quest("a", "A", "Prapor", 1, hand_ins=[HandIn(["salewa"], 1)]),
        Quest("b", "B", "Prapor", 5, requires=[("A", ("complete",))], need_level=5),
        Quest("c", "C", "Therapist", 10, requires=[("B", ("complete",))], need_level=10,
              hand_ins=[HandIn(["salewa"], 2), HandIn(["gpu", "tetriz"], 1)]),
        Quest("d", "D", "Prapor", 0, requires=[("B", ("active",))]),
        Quest("e", "E", "Prapor", 0, faction="USEC"),
        Quest("f", "F", "Skier", 0, one_of=["A", "E"]),
        Quest("g", "G", "Prapor", 0, trader_quests=2),
    )


def test_marking_a_quest_done_counts_the_ones_before_it(tmp_path):
    db, state = chain_db(), State(tmp_path / "s.json")
    state.set_quest_done("C", True)
    assert all_done(db, state) == {"A", "B", "C"}
    sts = statuses(db, state)
    assert sts["C"].status == "done" and not sts["C"].implied
    assert sts["A"].status == "done" and sts["A"].implied


def test_locked_until_earlier_quests_are_done(tmp_path):
    db, state = chain_db(), State(tmp_path / "s.json")
    sts = statuses(db, state)
    assert sts["A"].status == "available"
    assert sts["B"].status == "locked" and sts["B"].after == ["A"]
    assert sts["B"].why_locked == ["finish A"]
    assert sts["D"].status == "locked"       # B isn't available yet, so it can't be started
    state.set_quest_done("A", True)
    sts = statuses(db, state)
    assert sts["B"].status == "available"
    assert sts["D"].status == "available"    # B only has to be started
    assert sts["C"].status == "locked"


def test_player_level(tmp_path):
    db, state = chain_db(), State(tmp_path / "s.json")
    state.set_quest_done("A", True)
    state.player_level = 4
    s = statuses(db, state)["B"]
    assert s.status == "locked" and s.level_short and s.why_locked == ["reach level 5"]
    state.player_level = 5
    assert statuses(db, state)["B"].status == "available"
    state.player_level = None                # not set: levels aren't checked
    assert statuses(db, state)["B"].status == "available"


def test_faction_and_one_of(tmp_path):
    db, state = chain_db(), State(tmp_path / "s.json")
    assert statuses(db, state)["F"].after_any == ["A", "E"]
    state.faction = "BEAR"
    sts = statuses(db, state)
    assert "E" not in sts
    assert sts["F"].after_any == ["A"]
    state.set_quest_done("A", True)
    assert statuses(db, state)["F"].status == "available"


def test_trader_quests_count(tmp_path):
    db, state = chain_db(), State(tmp_path / "s.json")
    s = statuses(db, state)["G"]
    assert s.trader_short == 2 and s.why_locked == ["finish 2 more Prapor quests"]
    state.set_quest_done("B", True)          # B and (implied) A are Prapor quests
    assert statuses(db, state)["G"].status == "available"


def test_quest_items_added_up(tmp_path):
    db, state = chain_db(), State(tmp_path / "s.json")
    state.set_have(ItemReq("salewa", 1, True), 1)
    sts = with_hand_ins(statuses(db, state))
    assert [s.quest.name for s in sts] == ["A", "C"]  # available before locked
    needs, groups = quest_needs(state, sts, {"salewa": 3})
    (n,) = needs
    assert (n.item_id, n.fir, n.total, n.have, n.missing, n.hideout) == ("salewa", True, 3, 1, 2, 3)
    assert [(s.quest.name, c) for s, c in n.quests] == [("A", 1), ("C", 2)]
    assert [(s.quest.name, h.items) for s, h in groups] == [("C", ["gpu", "tetriz"])]
    state.set_quest_done("A", True)
    needs, _ = quest_needs(state, with_hand_ins(statuses(db, state)))
    assert needs[0].total == 2 and needs[0].hideout == 0


def test_player_level_and_faction_are_saved(tmp_path):
    state = State(tmp_path / "s.json")
    state.player_level, state.faction = 23, "BEAR"
    state.save()
    again = State(tmp_path / "s.json")
    assert (again.player_level, again.faction) == (23, "BEAR")


def test_parse_quest_wiki_page():
    page = """{{Multiple choice|x}}
{{Infobox quest
|given by        =[[Mechanic]]
|LL requirement  =3
|LL quests       =5
|previous        =[[First in Line]]<br/>or<br/>[[Operation Aquarius]]
|leads to        =[[Signal - Part 1]]
|image           ={{Some|template}}
}}
Text"""
    p = parse_quest_page(page)
    assert p["trader"] == "Mechanic" and p["ll"] == 3 and p["quests"] == 5 and p["any"] and not p["other"]
    assert p["previous"] == [["First in Line", "complete"], ["Operation Aquarius", "complete"]]
    p = parse_quest_page("{{Infobox quest\n|previous =Accept [[Chemical - Part 4]]\n|PMC level =40\n}}")
    assert p["previous"] == [["Chemical - Part 4", "active"]] and p["level"] == 40 and not p["any"]
    p = parse_quest_page("{{Infobox quest\n|previous =[[Oil Change#Requirements|See requirements]]\n}}")
    assert p["previous"] == [] and p["other"]
    assert parse_quest_page("A skill page") is None


def test_real_quest_levels_follow_their_chain(db):
    assert len(db.quests) > 300
    for q in db.quests.values():
        assert q.level >= q.need_level >= q.min_level
        for r, _ in q.requires:
            if r in db.quests:
                assert q.level >= db.quests[r].level, (q.name, r)
    assert any(q.hand_ins for q in db.quests.values())
