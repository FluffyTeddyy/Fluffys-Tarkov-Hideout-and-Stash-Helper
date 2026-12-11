"""Scanner checks against real screenshots (run: .venv\\Scripts\\python -m pytest tests)."""
from pathlib import Path

import cv2
import pytest

from hideouthelper.scanner import COUNT_RE, Scanner, ScanResult, _icon_score, to_int
from hideouthelper.state import State

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def scanner(db):
    return Scanner(db)


def names(db, res):
    return {db.item_name(q.item_id): h for q, h in res.have}


def test_security_upgrade_window(db, scanner):
    img = cv2.imread(str(FIX / "security_popup.webp"))
    res = scanner.scan(img)
    assert res.station.name == "Security"
    assert res.target_level == 3
    assert names(db, res) == {"NIXXOR lens": 1, "Working LCD": 2, "Bundle of wires": 4, "SSD drive": 1}
    assert not res.missing_reads
    bar = {db.stations[k].name: v for k, v in res.bar_levels.items()}
    assert bar == {"Lavatory": 2, "Medstation": 2, "Rest Space": 2, "Security": 2,
                   "Shooting Range": 1, "Water Collector": 2}


def test_security_upgrade_window_at_other_resolutions(db, scanner):
    """The UI scales with the screen; 1080p and 1440p should read the same."""
    base = cv2.imread(str(FIX / "security_popup.webp"))
    for h in (1080, 1440):
        img = cv2.resize(base, (round(base.shape[1] * h / base.shape[0]), h), interpolation=cv2.INTER_AREA
                         if h < base.shape[0] else cv2.INTER_CUBIC)
        res = scanner.scan(img)
        assert res.station.name == "Security", h
        assert names(db, res) == {"NIXXOR lens": 1, "Working LCD": 2, "Bundle of wires": 4, "SSD drive": 1}, h


SCAV_CASE = {"Golden rooster figurine": 0, "Lucky Scav Junk box": 1, "Bottle of Fierce Hatchling moonshine": 1,
             "Bronze lion figurine": 1, "Roler Submariner gold wrist watch": 2, "Golden neck chain": 4,
             "Gold skull ring": 2}


@pytest.mark.parametrize("h", [1200, 1080, 1440])
def test_station_not_built_yet(db, scanner, h):
    """A station you haven't built says "CONSTRUCTION REQUIREMENTS" (= level 1), its 0 is slashed,
    and the bar says "Locked" instead of a level."""
    base = cv2.imread(str(FIX / "scav_case_construction.jpg"))
    img = base if h == base.shape[0] else cv2.resize(
        base, (round(base.shape[1] * h / base.shape[0]), h),
        interpolation=cv2.INTER_AREA if h < base.shape[0] else cv2.INTER_CUBIC)
    res = scanner.scan(img)
    assert res.station.name == "Scav Case"
    assert res.target_level == 1
    assert names(db, res) == SCAV_CASE
    bar = {db.stations[k].name: v for k, v in res.bar_levels.items()}
    assert bar == {"Bitcoin Farm": 0, "Booze Generator": 0, "Library": 0, "Scav Case": 0, "Solar Power": 0,
                   "Weapon Rack": 0, "Gear Rack": 1}


def test_million_roubles_and_faint_tile_frames(db, scanner):
    """1 200 000/1 200 000: the plain OCR passes drop the middle "200" of the bold have-count, and only
    one tile frame shows, so the count row has to be found from the text."""
    res = scanner.scan(cv2.imread(str(FIX / "gear_rack_roubles.jpg")))
    assert res.station.name == "Gear Rack"
    assert res.target_level == 3
    assert names(db, res) == {"Roubles": 1200000, "Ratchet wrench": 1, "Body armor repair kit": 1,
                              'Set of files "Master"': 1, "KEKTAPE duct tape": 4, "Cordura polyamide fabric": 9,
                              "Energy-saving lamp": 15, "Metal spare parts": 15}


ROWS = [  # (station, level being built, box in station_rows.webp, expected have counts)
    ("Lavatory", 3, (440, 25, 1113, 125),
     {"Xenomorph sealing foam": 1, "Corrugated hose": 0, "Pressure gauge": 0, "Toolset": 1}),
    ("Vents", 3, (440, 170, 1113, 275),
     {"Printed circuit board": 5, "Electric motor": 2, "Metal spare parts": 6, "Bundle of wires": 13,
      "Car battery": 4}),
    ("Intelligence Center", 2, (440, 315, 1113, 420),
     {"Intelligence folder": 1, "Secure Flash drive": 3, "Power cord": 3, "Damaged hard drive": 6}),
    # four different items all needing 1: told apart by their icons
    ("Gear Rack", 1, (440, 455, 1113, 565),
     {"Electric drill": 1, "Sewing kit": 1, "Awl": 1, "Leatherman Multitool": 0, "Bolts": 3,
      "Fleece fabric": 0, "Energy-saving lamp": 3}),
    ("Nutrition Unit", 3, (440, 600, 1113, 717),
     {"Roubles": 98719, "Can of Majaica coffee beans": 5, "Pack of sodium bicarbonate": 0,
      "Smoked Chimney drain cleaner": 1}),
]


@pytest.mark.parametrize("station,level,box,expected", ROWS, ids=[r[0] for r in ROWS])
def test_requirement_rows(db, scanner, station, level, box, expected):
    img = cv2.imread(str(FIX / "station_rows.webp"))
    res = ScanResult()
    scanner.read_requirements(img, box, db.by_name(station).level(level).items, res)
    assert names(db, res) == expected


@pytest.mark.parametrize("text,have,need", [
    ("1/8 X", 1, 8), ("ø/1Ø X", 0, 10), ("98 719/125 ØØØx", 98719, 125000), ("ø/l X", 0, 1), ("13/14", 13, 14),
])
def test_count_parsing(text, have, need):
    m = COUNT_RE.search(text)
    assert (to_int(m.group(1)), to_int(m.group(2))) == (have, need)


def test_shopping_list_totals(db, tmp_path):
    st = State(tmp_path / "s.json")
    sec, vents = db.by_name("Security"), db.by_name("Vents")
    st.set_level(sec, 2)
    st.set_level(vents, 2)
    wires = next(q for q in sec.level(3).items if q.count == 10)
    st.set_have(wires, 13)
    need = {n.key: n for n in st.needs(db)}[wires.key]
    assert need.total == 10 + 14  # Security 3 + Vents 3 both want wires
    assert need.missing == 11


def test_fir_count_is_bounded_by_the_other_kind(db, tmp_path):
    """Bitcoin Farm 2 wants 15 CPU fans of any kind, level 3 wants 25 Found in Raid. Scanning 12/15
    means at most 12 of them are FIR, so the FIR row still needs at least 13 more."""
    st = State(tmp_path / "s.json")
    farm = db.by_name("Bitcoin Farm")
    st.set_level(farm, 1)
    fan_any = next(q for q in farm.level(2).items if db.short_name(q.item_id) == "CPU fan")
    fan_fir = next(q for q in farm.level(3).items if q.item_id == fan_any.item_id)
    assert not fan_any.fir and fan_fir.fir
    st.set_have(fan_any, 12)
    needs = {n.key: n for n in st.needs(db, all_levels=True)}
    fir = needs[fan_fir.key]
    assert fir.have is None and fir.bound == ("max", 12)
    assert fir.missing is None and fir.missing_range == (13, 25)
    st.set_have(fan_any, 0)  # none at all: then none are FIR either
    assert {n.key: n for n in st.needs(db, all_levels=True)}[fan_fir.key].missing == 25
    # the other way: a FIR count is a minimum for the any-kind count
    st2 = State(tmp_path / "s2.json")
    st2.set_level(farm, 1)
    st2.set_have(fan_fir, 20)
    any_need = {n.key: n for n in st2.needs(db)}[fan_any.key]
    assert any_need.bound == ("min", 20) and any_need.missing == 0


def test_scan_plan_picks_the_windows_that_show_unknown_counts(db, tmp_path):
    st = State(tmp_path / "s.json")
    sec, vents, farm = db.by_name("Security"), db.by_name("Vents"), db.by_name("Bitcoin Farm")
    st.set_level(sec, 2)
    st.set_level(vents, 2)
    st.set_level(farm, 1)
    for q in sec.level(3).items:  # Security 3 already scanned
        st.set_have(q, 0)
    stops, later = st.scan_plan(st.needs(db, all_levels=True))
    names = [s.station.name for s in stops]
    assert "Security" not in names  # nothing unknown there any more
    assert {"Vents", "Bitcoin Farm"} <= set(names)
    farm_stop = next(s for s in stops if s.station.name == "Bitcoin Farm")
    assert farm_stop.level == 2  # the game only shows the next level
    # FIR CPU fans are only needed at Bitcoin Farm 3, which can't be opened yet
    fan_fir = next(q for q in farm.level(3).items if q.fir and db.short_name(q.item_id) == "CPU fan")
    assert fan_fir.key in {n.key for n in later}
    # every unknown count is either in a stop or can't be scanned yet, and no stop is useless
    unknown = {n.key for n in st.needs(db, all_levels=True) if n.missing is None}
    assert unknown == {n.key for s in stops for n in s.new} | {n.key for n in later}
    assert all(s.new for s in stops)


def test_upgrading_station(db, scanner):
    """While a level is being built the window says "Upgrading (..)" and shows what was handed in,
    and the bar says "Upgrading" under each busy station (with its old level)."""
    res = scanner.scan(cv2.imread(str(FIX / "hall_of_fame_upgrading.jpg")))
    assert res.station.name == "Hall of Fame" and res.target_level == 2
    assert res.upgrading
    busy = {db.stations[k].name for k in res.bar_upgrading}
    assert busy == {"Hall of Fame", "Nutrition Unit", "Rest Space", "Security"}
    bar = {db.stations[k].name: v for k, v in res.bar_levels.items()}
    assert bar == {"Hall of Fame": 1, "Nutrition Unit": 2, "Rest Space": 2, "Security": 2,
                   "Air Filtering Unit": 0, "Bitcoin Farm": 0}
    # the other screens aren't upgrading
    assert not scanner.scan(cv2.imread(str(FIX / "security_popup.webp"))).upgrading


def test_upgrading_counts_as_the_new_level(db, tmp_path):
    st = State(tmp_path / "s.json")
    sec = db.by_name("Security")
    st.apply_bar(sec, 2, upgrading=True)
    assert st.level_of(sec) == 3 and sec.id in st.upgrading
    st.apply_bar(sec, 2, upgrading=False)  # "Upgrading" missed on a later scan: keep it
    assert st.level_of(sec) == 3 and sec.id in st.upgrading
    st.apply_bar(sec, 3, upgrading=False)  # done
    assert st.level_of(sec) == 3 and sec.id not in st.upgrading
    # its next window can't be opened while it's being built: listed apart, not as a stop
    st.apply_bar(sec, 2, upgrading=True)
    needs = st.needs(db)
    stops, _ = st.scan_plan(needs)
    assert "Security" not in {s.station.name for s in stops}
    waiting = st.after_upgrade(needs)
    if sec.level(4):
        assert [s.station.name for s in waiting] == ["Security"] and waiting[0].level == 4


def test_shopping_list_for_chosen_stations_only(db, tmp_path):
    st = State(tmp_path / "s.json")
    sec, vents = db.by_name("Security"), db.by_name("Vents")
    st.set_level(sec, 2)
    st.set_level(vents, 2)
    wires = next(q for q in sec.level(3).items if q.count == 10)
    need = {n.key: n for n in st.needs(db, only={sec.id})}[wires.key]
    assert need.total == 10 and [u[0].name for u in need.uses] == ["Security"]
    assert all(u[0].id == vents.id for n in st.needs(db, only={vents.id}) for u in n.uses)


def test_built_station_window_without_upgrades(db, scanner):
    """A station at its max level shows only "CURRENT BONUSES" (no requirements header, and no level
    number for one-level stations like the Library): the scan still knows which station it is."""
    res = scanner.scan(cv2.imread(str(FIX / "library_built_window.png")))
    assert res.station.name == "Library" and res.maxed
    assert res.target_level is None and not res.upgrading
    # windows with requirements aren't "maxed"
    for f in ("security_popup.webp", "hall_of_fame_upgrading.jpg", "scav_case_construction.jpg"):
        assert not scanner.scan(cv2.imread(str(FIX / f))).maxed, f


def test_maxed_window_clears_upgrading(db, tmp_path):
    """Scanning a station's max-level window ends its "Upgrading" tag: it's built."""
    st = State(tmp_path / "state.json")
    lib = next(s for s in db.stations.values() if s.name == "Library")
    st.set_level(lib, 1)
    st.set_upgrading(lib, True)  # left over from when it was being built
    assert st.apply_maxed(lib)
    assert st.level_of(lib) == 1 and lib.id not in st.upgrading
    assert not st.apply_maxed(lib)  # nothing left to change


def test_same_need_counts_go_to_the_right_items(db, scanner, monkeypatch):
    """PCB 12/15 and CPU fan 15/15 both need 15, so the icon above each count decides which is which.
    The tile frame glows as two "L" pieces; taking one piece cut the icon in half and made the two
    items score almost the same (the live scan stored them swapped)."""
    seen = {}
    real = scanner._assign

    def spy(img, reqs, reads, res):
        for r in reads:
            if r.need == 15:
                seen[r.have] = scanner._tile_above(img, r)
        return real(img, reqs, reads, res)

    monkeypatch.setattr(scanner, "_assign", spy)
    img = cv2.imread(str(FIX / "bitcoin_farm_same_need.jpg"))
    res = scanner.scan(img)
    have = {db.item_name(r.item_id): n for r, n in res.have}
    assert have["Printed circuit board"] == 12 and have["CPU fan"] == 15
    pcb, fan = (scanner.icon(next(r.item_id for r, _ in res.have if db.item_name(r.item_id) == n))
                for n in ("Printed circuit board", "CPU fan"))
    # each tile is clearly its own item, not a near tie
    for tile, right, wrong in ((seen[12], pcb, fan), (seen[15], fan, pcb)):
        assert tile.shape[0] > 50  # the whole ~60 px tile, not one corner of it
        assert _icon_score(tile, right) > _icon_score(tile, wrong) + 0.15
