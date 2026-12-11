"""What the helper knows about your hideout: station levels and how many of each item you have.
Saved to state.json next to the app after every change."""
from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .data import ROOT, HideoutDb, ItemReq, QuestUse, Station, write_atomic

STATE_PATH = ROOT / "state.json"
log = logging.getLogger(__name__)


@dataclass
class Need:
    key: str
    item_id: str
    fir: bool
    total: int
    have: int | None
    uses: list[tuple[Station, int, int]] = field(default_factory=list)  # (station, level, count)
    # When only the other kind was scanned: ("max", n) = Found-in-Raid ones are among your n,
    # ("min", n) = you have at least your n Found-in-Raid ones.
    bound: tuple[str, int] | None = None
    # quest items (quests.quest_needs): (quests.QuestStatus, count) per quest, and how many
    # Found-in-Raid ones your hideout upgrades also need
    quests: list = field(default_factory=list)
    hideout: int = 0

    @property
    def req(self) -> ItemReq:
        """The requirement for the whole amount (its key is this need's key)."""
        return ItemReq(self.item_id, self.total, self.fir)

    @property
    def missing(self) -> int | None:
        if self.have is not None:
            return max(0, self.total - self.have)
        if self.bound == ("max", 0):
            return self.total  # none at all, so no Found-in-Raid ones either
        if self.bound and self.bound[0] == "min" and self.bound[1] >= self.total:
            return 0
        return None

    @property
    def missing_range(self) -> tuple[int, int] | None:
        """(at least, at most) still to find when the exact count isn't known."""
        if self.missing is not None:
            return self.missing, self.missing
        if self.bound is None:
            return None
        kind, n = self.bound
        return (max(0, self.total - n), self.total) if kind == "max" else (0, max(0, self.total - n))


class State:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self.levels: dict[str, int] = {}          # station id -> built level (0 = not built)
        self.have: dict[str, dict] = {}           # ItemReq.key -> {"count": n, "at": unix time}
        self.hidden: set[str] = set()             # stations you don't care about
        # stations being upgraded right now; their level above is the one being built, since its
        # items are already handed in
        self.upgrading: set[str] = set()
        self.done_quests: set[str] = set()        # quest names you've finished (marked in the search)
        self.player_level: int | None = None      # your level, for the quest list (None = not set)
        self.faction = "Any"                      # "USEC"/"BEAR": your side, for the quest list
        self.trader_ll: dict[str, int] = {}       # trader name -> your loyalty level with them (not set = unknown)
        self.reputation: dict[str, float] = {}    # trader name -> your reputation ("Fence" = Scav karma)
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                levels = {k: int(v) for k, v in raw.get("levels", {}).items()}
                have = {k: {"count": int(v["count"]), "at": float(v.get("at", 0))}
                        for k, v in raw.get("have", {}).items()}
                hidden, upgrading = set(raw.get("hidden", [])), set(raw.get("upgrading", []))
                done_quests = set(raw.get("done_quests", []))
                player_level = raw.get("player_level")
                player_level = None if player_level is None else int(player_level)
                faction = str(raw.get("faction", "Any"))
                trader_ll = {str(k): int(v) for k, v in (raw.get("trader_ll") or {}).items()}
                reputation = {str(k): float(v) for k, v in (raw.get("reputation") or {}).items()}
            except (ValueError, TypeError, AttributeError, KeyError, OSError) as e:
                self._keep_unreadable(e)
            else:
                self.levels, self.have, self.hidden = levels, have, hidden
                self.upgrading, self.done_quests = upgrading, done_quests
                self.player_level = player_level
                self.faction = faction if faction in ("USEC", "BEAR") else "Any"
                self.trader_ll, self.reputation = trader_ll, reputation

    def _keep_unreadable(self, err: Exception) -> None:
        """A state.json that can't be read is copied aside before the next save replaces it, so the
        progress in it isn't lost (updates keep every state.* file)."""
        copy = self.path.with_name(time.strftime("state.unreadable-%Y%m%d-%H%M%S.json"))
        try:
            shutil.copy2(self.path, copy)
            log.warning("Couldn't read %s (%s); starting empty, the old file is kept as %s", self.path, err, copy.name)
        except OSError as e:  # most likely locked rather than broken: save beside it, never over it
            log.warning("Couldn't read %s (%s) or keep a copy of it (%s); saving to state.unsaved.json",
                        self.path, err, e)
            self.path = self.path.with_name("state.unsaved.json")

    def save(self) -> None:
        write_atomic(self.path, json.dumps({"levels": self.levels, "have": self.have, "hidden": sorted(self.hidden),
                                            "upgrading": sorted(self.upgrading),
                                            "done_quests": sorted(self.done_quests),
                                            "player_level": self.player_level, "faction": self.faction,
                                            "trader_ll": self.trader_ll, "reputation": self.reputation}, indent=1))

    # ----- reads -----
    def level_of(self, st: Station) -> int | None:
        return self.levels.get(st.id)

    def have_of(self, req: ItemReq) -> int | None:
        v = self.have.get(req.key)
        return None if v is None else int(v["count"])

    def have_bound(self, req: ItemReq) -> tuple[str, int] | None:
        """The game shows only Found-in-Raid items for a FIR requirement and all of them otherwise.
        If just the other kind was scanned it still bounds this one (see Need.bound)."""
        if self.have_of(req) is not None:
            return None
        other = self.have_of(ItemReq(req.item_id, req.count, not req.fir))
        if other is None:
            return None
        return ("max", other) if req.fir else ("min", other)

    def have_age(self, req: ItemReq) -> float | None:
        v = self.have.get(req.key)
        return None if v is None else time.time() - float(v.get("at", 0))

    # ----- writes -----
    def set_level(self, st: Station, lvl: int | None) -> bool:
        if lvl is None:
            changed = st.id in self.levels
            self.levels.pop(st.id, None)
            return changed
        changed = self.levels.get(st.id) != lvl
        self.levels[st.id] = lvl
        return changed

    def set_quest_done(self, name: str, done: bool) -> None:
        (self.done_quests.add if done else self.done_quests.discard)(name)

    def set_upgrading(self, st: Station, on: bool) -> bool:
        changed = (st.id in self.upgrading) != on
        (self.upgrading.add if on else self.upgrading.discard)(st.id)
        return changed

    def apply_maxed(self, st: Station) -> bool:
        """A scan of the station's window showed it at its max level, built and not upgrading."""
        changed = self.set_level(st, st.max_level)
        return self.set_upgrading(st, False) or changed

    def apply_bar(self, st: Station, shown: int, upgrading: bool) -> bool:
        """A level read from the station bar. While it says "Upgrading" the bar still shows the old
        level, so count it as the one being built. Returns whether anything changed."""
        if upgrading:
            changed = self.set_level(st, min(shown + 1, st.max_level))
            return self.set_upgrading(st, True) or changed
        if st.id in self.upgrading and self.level_of(st) == shown + 1:
            return False  # still being built; the "Upgrading" text just wasn't read this time
        changed = self.set_level(st, shown)
        return self.set_upgrading(st, False) or changed

    def set_have(self, req: ItemReq, n: int) -> None:
        self.have[req.key] = {"count": max(0, int(n)), "at": time.time()}

    # ----- the shopping list -----
    def needs(self, db: HideoutDb, all_levels: bool = False, only: set[str] | None = None) -> list[Need]:
        """Everything still to collect for the next level of each station you track (or for every
        level you haven't built yet). Stations with an unknown level are left out. With only, just
        those stations count (the shopping list's station filter)."""
        out: dict[str, Need] = {}
        for st in db.ordered():
            cur = self.level_of(st)
            if cur is None or st.id in self.hidden or cur >= st.max_level:
                continue
            if only is not None and st.id not in only:
                continue
            last = st.max_level if all_levels else cur + 1
            for n in range(cur + 1, last + 1):
                lv = st.level(n)
                if lv is None:
                    continue
                for q in lv.items:
                    need = out.get(q.key)
                    if need is None:
                        need = out[q.key] = Need(q.key, q.item_id, q.fir, 0, self.have_of(q))
                    need.total += q.count
                    need.uses.append((st, n, q.count))
        for need in out.values():
            need.bound = self.have_bound(need.req)
        return list(out.values())

    # ----- what to scan next -----
    def scan_plan(self, needs: list[Need]) -> tuple[list[ScanStop], list[Need]]:
        """Which upgrade windows to open so every unknown count gets read, as few as possible.

        The game only shows a station's *next* level, so a count can be read at a station whose next
        level needs that same item (Found-in-Raid or not, as it must match). Returns the stops, most
        useful first, and the unknown items no window shows yet (only later levels need them)."""
        unknown = [n for n in needs if n.missing is None]
        windows: dict[str, ScanStop] = {}
        for n in unknown:
            for st, lvl, _ in n.uses:
                if lvl == (self.level_of(st) or 0) + 1 and st.id not in self.upgrading:
                    stop = windows.setdefault(st.id, ScanStop(st, lvl))
                    if n not in stop.items:
                        stop.items.append(n)
        stops: list[ScanStop] = []
        left = {n.key for n in unknown if any(n in s.items for s in windows.values())}
        while left:
            best = max(windows.values(), key=lambda s: (sum(n.key in left for n in s.items), -len(s.items)))
            best.new = [n for n in best.items if n.key in left]
            if not best.new:
                break
            left -= {n.key for n in best.new}
            stops.append(best)
            del windows[best.station.id]
        later = [n for n in unknown if not any(n in s.items for s in stops)]
        return stops, later

    def after_upgrade(self, needs: list[Need]) -> list[ScanStop]:
        """Stations being upgraded whose next window will show unknown counts once they're done."""
        out: dict[str, ScanStop] = {}
        for n in needs:
            if n.missing is not None:
                continue
            for st, lvl, _ in n.uses:
                if st.id in self.upgrading and lvl == (self.level_of(st) or 0) + 1:
                    stop = out.setdefault(st.id, ScanStop(st, lvl))
                    stop.items.append(n)
                    stop.new.append(n)
        return list(out.values())


@dataclass
class ScanStop:
    station: Station
    level: int                                              # the upgrade window to open
    items: list[Need] = field(default_factory=list)          # unknown counts it shows
    new: list[Need] = field(default_factory=list)            # ...that no earlier stop already covers


# ----- can I sell it? -----
@dataclass
class ItemUse:
    station: Station
    level: int
    count: int
    fir: bool
    when: str  # "next" (the next level), "later", or "unknown" (the station's level isn't known)


@dataclass
class SellAdvice:
    uses: list[ItemUse]
    have: int | None          # how many of any kind (None = not scanned; a FIR count alone doesn't give it)
    have_fir: int | None      # how many of them are Found in Raid (None = never scanned)
    quests: list[QuestUse] = field(default_factory=list)  # FIR hand-ins of quests not marked done
    done_quests: list[QuestUse] = field(default_factory=list)

    @property
    def needed(self) -> int:
        """Still needed by stations whose level is known (next and later levels)."""
        return sum(u.count for u in self.uses if u.when != "unknown")

    @property
    def needed_fir(self) -> int:
        return sum(u.count for u in self.uses if u.when != "unknown" and u.fir)

    @property
    def maybe(self) -> list[ItemUse]:
        return [u for u in self.uses if u.when == "unknown"]

    @property
    def spare(self) -> int | None:
        """How many you could sell and still finish every upgrade (None = your count isn't known)."""
        if self.have is None:
            return None
        return max(0, self.have - self.needed)


def sell_advice(state: State, db: HideoutDb, item_id: str) -> SellAdvice:
    """Which hideout upgrades you haven't built still need this item, and how many you can spare.
    Hidden stations don't count. Stations whose level isn't known count as "maybe"."""
    uses: list[ItemUse] = []
    for st in db.ordered():
        if st.id in state.hidden:
            continue
        cur = state.level_of(st)
        for lv in st.levels:
            if cur is not None and lv.level <= cur:
                continue
            when = "unknown" if cur is None else ("next" if lv.level == cur + 1 else "later")
            for q in lv.items:
                if q.item_id == item_id:
                    uses.append(ItemUse(st, lv.level, q.count, q.fir, when))
    have = state.have_of(ItemReq(item_id, 0, False))
    have_fir = state.have_of(ItemReq(item_id, 0, True))
    qs = db.quest_uses.get(item_id, [])
    from .quests import all_done  # quests.py builds on this module
    done = all_done(db, state) if qs else set()
    return SellAdvice(uses, have, have_fir, [q for q in qs if q.name not in done], [q for q in qs if q.name in done])
