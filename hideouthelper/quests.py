"""Which quests are done, which you can take now, and the Found-in-Raid items they still need."""
from __future__ import annotations

from dataclasses import dataclass, field

from .data import FENCE, HandIn, HideoutDb, ItemReq, Quest
from .state import Need, State

FACTIONS = ("Any", "USEC", "BEAR")


def implied_done(db: HideoutDb, done: set[str]) -> set[str]:
    """Quests you must have finished because a quest you marked done comes after them."""
    out: set[str] = set()
    todo = [n for n in done if n in db.quests]
    while todo:
        q = db.quests[todo.pop()]
        for r, statuses in q.requires:
            # "active" only: the earlier quest just had to be started, so it may still be open
            if r in db.quests and r not in out and r not in done and ("complete" in statuses or "failed" in statuses):
                out.add(r)
                todo.append(r)
    return out


def all_done(db: HideoutDb, state: State) -> set[str]:
    return state.done_quests | implied_done(db, state.done_quests)


@dataclass
class QuestStatus:
    quest: Quest
    status: str                                        # "done", "available" or "locked"
    implied: bool = False                              # done because a later quest is marked done
    after: list[str] = field(default_factory=list)     # quests still to do before it unlocks
    after_any: list[str] = field(default_factory=list)  # or: one of these quests still to do
    level_short: bool = False                          # your level is too low for it
    trader_short: int = 0                              # how many more of its trader's quests to do first
    need_level: int = 0                                # player level it needs (see statuses())
    trader_low: list[tuple[str, int]] = field(default_factory=list)  # loyalty levels you still need
    rep_short: list[tuple[str, str, float]] = field(default_factory=list)  # reputation it needs, not met
    unchecked: list[tuple[str, str, float]] = field(default_factory=list)  # reputation you haven't entered

    @property
    def why_locked(self) -> list[str]:
        """Plain reasons, for the quest list."""
        q, out = self.quest, []
        if self.after:
            out.append("finish " + ", ".join(self.after))
        if self.after_any:
            out.append("finish one of " + " / ".join(self.after_any))
        if self.trader_short:
            out.append(f"finish {self.trader_short} more {q.trader} quest{'s' if self.trader_short > 1 else ''}")
        out += [f"reach {t} loyalty level {ll}" for t, ll in self.trader_low]
        out += [reputation_text(*r) for r in self.rep_short]
        if self.level_short:
            out.append(f"reach level {self.need_level}")
        return out


def reputation_text(trader: str, how: str, value: float) -> str:
    """("Fence", ">=", 3) -> "Scav karma at least +3"."""
    what = "Scav karma" if trader == FENCE else f"{trader} reputation"
    v = f"{value:+g}"
    return {">=": f"{what} at least {v}", ">": f"{what} above {v}", "<": f"{what} below {v}",
            "<=": f"{what} {v} or lower"}.get(how, f"{what} {how} {v}")


COMPARE = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b,
           "<": lambda a, b: a < b, "=": lambda a, b: a == b, "==": lambda a, b: a == b}


def for_faction(q: Quest, faction: str) -> bool:
    return faction == "Any" or q.faction in ("Any", faction)


def statuses(db: HideoutDb, state: State) -> dict[str, QuestStatus]:
    """Every quest of your side with what keeps it locked. A trader loyalty level you entered
    (state.trader_ll) is checked as it is; one you didn't counts through the player level it needs.
    Reputation (Scav karma for Fence) is checked only once you've entered it."""
    done = all_done(db, state)
    trader_ll = getattr(db, "trader_ll", {})
    level, faction = state.player_level, state.faction
    out: dict[str, QuestStatus] = {}
    per_trader: dict[str, int] = {}
    for n in done:
        if n in db.quests:
            per_trader[db.quests[n].trader] = per_trader.get(db.quests[n].trader, 0) + 1

    def one(name: str, path: frozenset) -> QuestStatus:
        if name in out:
            return out[name]
        q = db.quests[name]
        if name in done:
            s = QuestStatus(q, "done", implied=name not in state.done_quests)
        else:
            after = []
            for r, sts in q.requires:
                if r not in db.quests or r in done:
                    continue
                if "active" in sts and r not in path and one(r, path | {name}).status == "available":
                    continue  # it only has to be started
                if r not in after and for_faction(db.quests[r], faction):
                    after.append(r)
            any_of = [r for r in q.one_of if r in db.quests and for_faction(db.quests[r], faction)]
            after_any = [] if not any_of or any(r in done for r in any_of) else any_of
            need = q.need_level
            if any(t in state.trader_ll for t, _ in q.trader_levels):
                need = max([q.min_level] + [trader_ll.get(tl, 0) for tl in q.trader_levels
                                            if tl[0] not in state.trader_ll])
            trader_low = [(t, ll) for t, ll in q.trader_levels if t in state.trader_ll and state.trader_ll[t] < ll]
            rep_short = [r for r in q.reputation if r[0] in state.reputation
                         and not COMPARE.get(r[1], COMPARE[">="])(state.reputation[r[0]], r[2])]
            unchecked = [r for r in q.reputation if r[0] not in state.reputation]
            short = level is not None and need > level
            trader = max(0, q.trader_quests - per_trader.get(q.trader, 0))
            locked = after or after_any or short or trader or trader_low or rep_short
            s = QuestStatus(q, "locked" if locked else "available", after=after, after_any=after_any,
                            level_short=short, trader_short=trader, need_level=need, trader_low=trader_low,
                            rep_short=rep_short, unchecked=unchecked)
        out[name] = s
        return s

    for name, q in db.quests.items():
        if for_faction(q, faction):
            one(name, frozenset())
    return {n: s for n, s in out.items() if for_faction(s.quest, faction)}


def with_hand_ins(sts: dict[str, QuestStatus]) -> list[QuestStatus]:
    """The quests that take Found-in-Raid items: available ones first, then locked ones by the level
    they need, then done ones."""
    order = {"available": 0, "locked": 1, "done": 2}
    return sorted((s for s in sts.values() if s.quest.hand_ins),
                  key=lambda s: (order[s.status], s.quest.level, s.quest.trader, s.quest.name))


def quest_needs(state: State, quests: list[QuestStatus], hideout: dict[str, int] | None = None
                ) -> tuple[list[Need], list[tuple[QuestStatus, HandIn]]]:
    """Found-in-Raid items the given (not done) quests take: single items added up (Need.quests),
    and the "any of these" hand-ins separately. hideout: item id -> Found-in-Raid count your hideout
    upgrades still need (Need.hideout)."""
    out: dict[str, Need] = {}
    groups: list[tuple[QuestStatus, HandIn]] = []
    for s in quests:
        if s.status == "done":
            continue
        for h in s.quest.hand_ins:
            if len(h.items) > 1:
                groups.append((s, h))
                continue
            req = ItemReq(h.items[0], 0, True)
            n = out.get(req.key)
            if n is None:
                n = out[req.key] = Need(req.key, req.item_id, True, 0, state.have_of(req))
            n.total += h.count
            n.quests.append((s, h.count))
    for n in out.values():
        n.bound = state.have_bound(n.req)
        n.hideout = (hideout or {}).get(n.item_id, 0)
    return list(out.values()), groups
