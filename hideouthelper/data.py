"""Hideout requirements from tarkov.dev (the PvE data set), cached in data/ so it works offline.

tarkov.dev publishes static JSON at json.tarkov.dev (the same files its website loads), which keeps
working even when its GraphQL API is down. Item icons come from assets.tarkov.dev and are cached
as PNG (Qt can't always read webp)."""
from __future__ import annotations

import gzip
import json
import re
import logging
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

# Where config.json, state.json, VERSION and data/ live: the project folder, or next to
# HideoutHelper.exe in the exe edition (never inside its _internal folder).
from .appinfo import FROZEN, ROOT  # noqa: F401  (FROZEN: app.py uses data.FROZEN)

log = logging.getLogger(__name__)
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
ICON_DIR = DATA_DIR / "icons"
JSON_BASE = "https://json.tarkov.dev/{mode}/{name}"
ASSET_BASE = "https://assets.tarkov.dev/"
FILES = ("hideout", "hideout_en", "items_en", "traders", "traders_en", "tasks", "tasks_en")
MAX_AGE = 12 * 3600  # re-download the data twice a day at most
ROUBLES = "5449016a4bdc2d6f028b456f"
DOLLARS = "5696686a4bdc2da3298b456a"
EUROS = "569668774bdc2da2298b4568"
CURRENCIES = {ROUBLES: "₽", DOLLARS: "$", EUROS: "€"}
SKILL_NAMES = {"HideoutManagement": "Hideout Management"}
USER_AGENT = "tarkov-hideout-helper/1.0"
MAX_QUEST_KINDS = 10
FENCE = "Fence"  # his reputation is your Scav karma


def _plain(text: str) -> str:
    """A name from tarkov.dev without < and >: the UI shows names as Qt rich text, where a tag such as
    <img src="file://..."> would make Windows open a network path. No real name has them."""
    return text.replace("<", "").replace(">", "")


def write_atomic(path: Path, raw: bytes | str) -> None:
    """Writes via path.tmp + replace, so a write that's cut off never leaves a broken file behind."""
    tmp = path.with_suffix(".tmp")
    if isinstance(raw, str):
        tmp.write_text(raw, encoding="utf-8")
    else:
        tmp.write_bytes(raw)
    tmp.replace(path)


def _file_name(text: str) -> str:
    """An id from tarkov.dev made safe as a file name (real ids are letters and digits already)."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", text)


@dataclass
class ItemReq:
    item_id: str
    count: int
    fir: bool

    @property
    def key(self) -> str:
        """Your stash count is per item, and Found-in-Raid needs count only FIR copies."""
        return f"{self.item_id}|{'fir' if self.fir else 'any'}"


@dataclass
class Level:
    level: int
    construction_time: int
    items: list[ItemReq]
    stations: list[tuple[str, int]]  # (station id, level) that must be built first
    traders: list[tuple[str, int]]   # (trader name, loyalty level)
    skills: list[tuple[str, int]]    # (skill name, level)


@dataclass
class QuestUse:
    """A quest that takes this item as a Found-in-Raid hand-in."""
    task_id: str
    name: str
    trader: str
    count: int
    kinds: int = 1         # >1: the quest takes any of this many items ("3 drinking water items")
    faction: str = "Any"   # "USEC"/"BEAR" when only that side gets the quest


@dataclass
class HandIn:
    """A Found-in-Raid hand-in of a quest: count of one item, or of any of a few items."""
    items: list[str]
    count: int


@dataclass
class Quest:
    id: str
    name: str
    trader: str
    min_level: int                     # the quest's own minimum player level
    faction: str = "Any"               # "USEC"/"BEAR" when only that side gets it
    wiki: str = ""
    kappa: bool = False
    # quests that come before it: (quest name, statuses it needs: "complete", "active", "failed")
    requires: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    one_of: list[str] = field(default_factory=list)  # or: any one of these quests done unlocks it
    trader_levels: list[tuple[str, int]] = field(default_factory=list)  # (trader, loyalty level)
    trader_quests: int = 0             # how many of its trader's quests must be done first (wiki)
    # trader reputation it needs: (trader, ">=" / "<=" / "<" / ">", value); Fence's is Scav karma
    reputation: list[tuple[str, str, float]] = field(default_factory=list)
    story: bool = False                # unlocks through a story chapter (wiki)
    edition: str = ""                  # only for buyers of this game edition (wiki)
    other_reqs: bool = False           # the wiki lists other requirements the app doesn't understand
    hand_ins: list[HandIn] = field(default_factory=list)                # Found-in-Raid ones only
    need_level: int = 0                # its own level, or the level its trader loyalty levels need
    level: int = 0                     # player level it needs, counting every quest before it


@dataclass
class Station:
    id: str
    name: str
    normalized: str
    levels: list[Level] = field(default_factory=list)

    @property
    def max_level(self) -> int:
        return max((lv.level for lv in self.levels), default=0)

    def level(self, n: int) -> Level | None:
        return next((lv for lv in self.levels if lv.level == n), None)

    @property
    def image_url(self) -> str:
        return f"{ASSET_BASE}station-{self.normalized}.png"


def _fetch(url: str, timeout: float = 60) -> bytes:
    # gzip: tarkov.dev's JSON shrinks about 9x (the 17 MB items file comes down as ~2 MB)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body


def refresh_data(mode: str = "pve", force: bool = False) -> list[str]:
    """Download the data files that are missing or old. Returns problems (empty = all fine)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def one(name: str) -> str | None:
        path = CACHE_DIR / f"{mode}_{name}.json"
        if not force and path.exists() and time.time() - path.stat().st_mtime < MAX_AGE:
            return None
        try:
            raw = _fetch(JSON_BASE.format(mode=mode, name=name))
            json.loads(raw)["data"]  # make sure it's real before replacing the cache
            write_atomic(path, raw)
        except Exception as e:  # offline, site down... keep the old copy
            log.warning("Could not download %s: %s", name, e)
            if not path.exists():
                return f"{name}: {e}"
        return None

    with ThreadPoolExecutor(len(FILES)) as ex:  # all at once: the start waits for the slowest only
        return [p for p in ex.map(one, FILES) if p]


class HideoutDb:
    def __init__(self, mode: str = "pve"):
        self.mode = mode

        def load(name):
            return json.loads((CACHE_DIR / f"{mode}_{name}.json").read_text(encoding="utf-8"))["data"]

        self._used: set[str] | None = None
        self._wiki: dict | None = None
        self._wiki_mtime = 0.0
        raw = load("hideout")
        names = load("hideout_en")
        self.item_names: dict[str, str] = {}
        self.item_short: dict[str, str] = {}
        for k, v in load("items_en").items():
            iid, _, kind = k.partition(" ")
            if kind == "Name":
                self.item_names[iid] = _plain(v)
            elif kind == "ShortName":
                self.item_short[iid] = _plain(v)
        traders = load("traders_en")
        trader_name = {k.split(" ")[0]: _plain(v) for k, v in traders.items() if k.endswith(" Nickname")}

        self.trader_names = trader_name
        # (trader name, loyalty level) -> player level that loyalty level needs
        self.trader_ll: dict[tuple[str, int], int] = {}
        try:
            for tid, t in load("traders").items():
                for lv in t.get("levels") or []:
                    need = int(lv.get("requiredPlayerLevel") or 0)
                    self.trader_ll[(trader_name.get(tid, ""), int(lv["level"]))] = need
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:  # only makes quest levels less exact
            log.warning("No trader levels: %s", e)
        self.load_quests()

        self.stations: dict[str, Station] = {}
        for sid, s in raw.items():
            st = Station(sid, _plain(names.get(s["name"], s["normalizedName"])), s["normalizedName"])
            for lv in s["levels"]:
                st.levels.append(Level(
                    level=lv["level"],
                    construction_time=lv.get("constructionTime") or 0,
                    items=[ItemReq(r["item"], int(r["count"]),
                                   bool((r.get("attributes") or {}).get("foundInRaid")))
                           for r in lv["itemRequirements"]],
                    # A level also "requires" the station's own previous level; that's implied.
                    stations=[(r["station"], r["level"]) for r in lv["stationLevelRequirements"]
                              if r["station"] != sid],
                    traders=[(trader_name.get(r["trader"]) or _plain(r["trader"]), r["value"])
                             for r in lv["traderRequirements"] if r.get("requirementType", "level") == "level"],
                    skills=[(_plain(SKILL_NAMES.get(r["skill"], names.get(r["skill"], r["skill"]))), r["level"])
                            for r in lv["skillRequirements"]],
                ))
            st.levels.sort(key=lambda lv: lv.level)
            self.stations[sid] = st

    def load_quests(self) -> None:
        """(Re)loads the quests from tarkov.dev's files plus what the wiki adds (refresh_quest_wiki)."""
        self.quest_uses: dict[str, list[QuestUse]] = {}
        self.quests: dict[str, Quest] = {}  # by name (USEC and BEAR copies are one quest)
        try:
            tasks, task_names = (json.loads((CACHE_DIR / f"{self.mode}_{n}.json").read_text(encoding="utf-8"))["data"]
                                 for n in ("tasks", "tasks_en"))
            self._load_quests(tasks, task_names)
            self._load_quest_list(tasks, task_names)
        except (OSError, ValueError, KeyError, TypeError) as e:  # quests are extra: the hideout part still works
            log.warning("No quest data: %s", e)
            self.quest_uses, self.quests = {}, {}

    def _load_quests(self, raw: dict, names: dict) -> None:
        """Found-in-Raid hand-ins only: anything else can be bought back when the quest comes up.
        "Any of these" objectives with lots of items (any weapon, any armour...) are left out."""
        seen: dict[tuple[str, str], QuestUse] = {}
        for t in raw["tasks"].values():
            name = _plain(names.get(t["name"], t["name"]))
            for o in t["objectives"]:
                if o.get("type") != "giveItem" or not o.get("foundInRaid") or o.get("optional"):
                    continue
                items = o.get("items") or []
                if not items or len(items) > MAX_QUEST_KINDS:
                    continue
                for iid in items:
                    key = (name, iid)
                    if key in seen:  # USEC and BEAR copies of one quest, or a 2nd hand-in of it
                        u = seen[key]
                        if u.task_id != t["id"]:
                            if u.faction != t.get("factionName", "Any"):
                                u.faction = "Any"
                            continue
                        u.count += int(o.get("count") or 1)
                        continue
                    u = QuestUse(t["id"], name, self.trader_names.get(t["trader"], ""),
                                 int(o.get("count") or 1), len(items), t.get("factionName") or "Any")
                    seen[key] = u
                    self.quest_uses.setdefault(iid, []).append(u)

    def _load_quest_list(self, raw: dict, names: dict) -> None:
        """Every quest with what unlocks it, so the quest list can leave out ones that are far off.
        USEC and BEAR copies of a quest share its name and become one Quest."""
        tasks = raw["tasks"]
        name_of = {tid: _plain(names.get(t["name"], t["name"])) for tid, t in tasks.items()}
        for tid, t in tasks.items():
            name = name_of[tid]
            faction = t.get("factionName") or "Any"
            requires = [(name_of[r["task"]], tuple(r.get("status") or ("complete",)))
                        for r in t.get("taskRequirements") or [] if r.get("task") in name_of]
            trader_levels = [(self.trader_names.get(r["trader"], ""), int(r["value"]))
                             for r in t.get("traderRequirements") or []
                             if r.get("requirementType", "level") == "level" and r.get("trader")]
            reputation = [(self.trader_names.get(r["trader"], ""), str(r.get("compareMethod") or ">="),
                           float(r["value"]))
                          for r in t.get("traderRequirements") or []
                          if r.get("requirementType") == "reputation" and r.get("trader")]
            q = self.quests.get(name)
            if q is not None:  # the other side's copy
                if q.faction != faction:
                    q.faction = "Any"
                q.min_level = min(q.min_level, int(t.get("minPlayerLevel") or 0))
                q.requires += [r for r in requires if r not in q.requires and r[0] != name]
                q.trader_levels += [r for r in trader_levels if r not in q.trader_levels]
                q.reputation += [r for r in reputation if r not in q.reputation]
                continue
            q = Quest(tid, name, self.trader_names.get(t.get("trader"), ""), int(t.get("minPlayerLevel") or 0),
                      faction=faction, wiki=t.get("wikiLink") or "", kappa=bool(t.get("kappaRequired")),
                      requires=[r for r in requires if r[0] != name], trader_levels=trader_levels,
                      reputation=reputation)
            for o in t.get("objectives") or []:
                if o.get("type") != "giveItem" or not o.get("foundInRaid") or o.get("optional"):
                    continue
                items = list(o.get("items") or [])
                if not items or len(items) > MAX_QUEST_KINDS:
                    continue
                same = next((h for h in q.hand_ins if h.items == items), None)
                if same:  # a 2nd hand-in of the same items
                    same.count += int(o.get("count") or 1)
                else:
                    q.hand_ins.append(HandIn(items, int(o.get("count") or 1)))
            self.quests[name] = q
        self._add_wiki_quest_info()

        for q in self.quests.values():
            q.need_level = max([q.min_level] + [self.trader_ll.get(tl, 0) for tl in q.trader_levels])

        # The level a quest really needs: its own, or that of the quests that have to come first.
        done: dict[str, int] = {}

        def level(name: str, path: frozenset) -> int:
            if name in done:
                return done[name]
            q = self.quests[name]
            lv = q.need_level
            path = path | {name}  # guards against a loop in the data
            for r, _ in q.requires:
                if r in self.quests and r not in path:
                    lv = max(lv, level(r, path))
            any_of = [level(r, path) for r in q.one_of if r in self.quests and r not in path]
            if any_of:
                lv = max(lv, min(any_of))
            done[name] = lv
            return lv

        for q in self.quests.values():
            q.level = level(q.name, frozenset())

    def _add_wiki_quest_info(self) -> None:
        """tarkov.dev leaves out what unlocks about half the quests (no level, no quest before it: the
        game gates them on trader loyalty and on how many of that trader's quests are done). The wiki's
        quest infobox has the trader loyalty level, the player level and the quests before it."""
        pages = load_quest_wiki()
        if not pages:
            return
        by_title: dict[str, str] = {}
        for q in self.quests.values():
            by_title.setdefault(_title_key(quest_wiki_title(q)), q.name)
        for q in self.quests.values():
            by_title.setdefault(_title_key(q.name), q.name)
        traders = set(self.trader_names.values())
        for q in self.quests.values():
            w = pages.get(quest_wiki_title(q))
            if not isinstance(w, dict):
                continue
            q.min_level = max(q.min_level, int(w.get("level") or 0))
            q.trader_quests = int(w.get("quests") or 0)
            # the infobox's loyalty level is for the quest's own trader; the Requirements section names others
            wanted = [(q.trader, int(w.get("ll") or 0))] if q.trader else []
            wanted += [(str(t), int(n)) for t, n in w.get("traders") or [] if str(t) in traders]
            for trader, ll in wanted:
                old = max((n for t, n in q.trader_levels if t == trader), default=0)
                if ll > 1 and ll > old:
                    q.trader_levels = [tl for tl in q.trader_levels if tl[0] != trader] + [(trader, ll)]
            karma = w.get("karma")
            if karma and not any(r[0] == FENCE for r in q.reputation):
                q.reputation.append((FENCE, str(karma[0]), float(karma[1])))
            q.story = bool(w.get("story"))
            q.edition = str(w.get("edition") or "")
            q.other_reqs = bool(w.get("other")) and not (w.get("traders") or karma or q.story or q.edition)
            if q.requires or q.one_of:  # tarkov.dev's own list wins
                continue
            before = []
            for title, status in w.get("previous") or []:
                name = by_title.get(_title_key(str(title)))
                if name and name != q.name and name not in (b[0] for b in before):
                    before.append((name, ("active",) if status == "active" else ("complete",)))
            if w.get("any") and len(before) > 1:
                q.one_of = [b[0] for b in before]
            else:
                q.requires = before

    def ordered(self) -> list[Station]:
        return sorted(self.stations.values(), key=lambda s: s.name)

    def by_name(self, name: str) -> Station | None:
        n = name.strip().lower()
        return next((s for s in self.stations.values() if s.name.lower() == n), None)

    def item_name(self, iid: str) -> str:
        return self.item_names.get(iid) or _plain(iid)

    def short_name(self, iid: str) -> str:
        return self.item_short.get(iid) or self.item_name(iid)

    def wiki_url(self, iid: str) -> str:
        """The item's page on the Tarkov wiki: tarkov.dev's link when it has one (colour variants and
        presets share a page), otherwise the page named like the item."""
        path = _wiki_cache(self.mode)
        try:
            mtime = path.stat().st_mtime
            if self._wiki is None or mtime != self._wiki_mtime:  # refresh_wiki_links may have renewed it
                self._wiki, self._wiki_mtime = json.loads(path.read_text(encoding="utf-8")), mtime
        except (OSError, ValueError):
            self._wiki = self._wiki or {}
        page = self._wiki.get(iid) if isinstance(self._wiki, dict) else None
        if not isinstance(page, str) or not page:
            page = self.item_name(iid).strip().replace(" ", "_")
        # every character outside a page title's usual ones is %-encoded: the link can't leave the wiki
        return WIKI_BASE + urllib.parse.quote(urllib.parse.unquote(page), safe="_-.,()'!/:")

    def search(self, query: str, limit: int = 8) -> list[str]:
        """Items whose name or short name matches every word of query, best matches first:
        exact, then starts-with, then every word starting a word of the name; hideout items before
        others. Matches in the middle of a word ("gpu" in "Magpul") only show when nothing better does."""
        words = query.lower().split()
        if not words:
            return []
        if self._used is None:
            self._used = {q.item_id for st in self.stations.values() for lv in st.levels for q in lv.items}
        q = " ".join(words)
        good, weak = [], []
        for iid, name in self.item_names.items():
            n, s = name.lower(), self.item_short.get(iid, "").lower()
            hay = f"{n} {s}"
            if not all(w in hay for w in words):
                continue
            tokens = re.split(r"[^a-z0-9]+", hay)
            if q in (n, s):
                rank = 0
            elif n.startswith(q) or s.startswith(q):
                rank = 1
            elif all(any(t.startswith(w) for t in tokens) for w in words):
                rank = 2
            else:
                weak.append((iid not in self._used, len(name), name, iid))
                continue
            good.append((rank, iid not in self._used, len(name), name, iid))
        found = sorted(good) or sorted(weak)
        return [f[-1] for f in found[:limit]]


# ---------- flea market prices ----------
PRICE_MAX_AGE = 20 * 60  # tarkov.dev rescans the flea every few minutes; don't fetch more than this


@dataclass
class Price:
    """What tarkov.dev saw on the flea market for one item (roubles; None = not on the flea)."""
    lowest: int | None        # cheapest offer at its last scan
    avg24h: int | None        # average of the cheapest offers over the last 24 hours
    low24h: int | None
    high24h: int | None
    offers: int               # how many offers its last scan saw
    trader: str               # trader that pays the most ("" = none buys it)
    trader_price: int
    slots: int                # size in the stash (width x height)
    min_level: int | None     # player level the flea needs for this item
    scanned: str              # ISO time of tarkov.dev's last flea scan of it


def _price_cache(mode: str) -> Path:
    return CACHE_DIR / f"{mode}_prices.json"


def load_prices(mode: str, trader_names: dict[str, str], max_age: float = PRICE_MAX_AGE) -> dict[str, Price]:
    """Flea prices for every item. Downloads tarkov.dev's item file (~17 MB) at most every
    max_age seconds and keeps just the prices; uses the saved copy when offline."""
    path = _price_cache(mode)
    raw = None
    if not path.exists() or time.time() - path.stat().st_mtime > max_age:
        try:
            items = _fetch_items(mode)
            keep = ("lastLowPrice", "avg24hPrice", "low24hPrice", "high24hPrice", "lastOfferCount",
                    "width", "height", "minLevelForFlea", "lastScan", "sellToTrader")
            raw = {iid: {k: it.get(k) for k in keep} for iid, it in items.items()}
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            write_atomic(path, json.dumps(raw))
            _save_wiki_links(mode, items)  # same file: keeps the wiki links fresh for free
        except Exception as e:  # offline: fall back to the last copy
            log.warning("Could not download prices: %s", e)
            if not path.exists():
                raise
    if raw is None:
        raw = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for iid, it in raw.items():
        best = max(it.get("sellToTrader") or [], key=lambda t: t.get("priceRUB") or 0, default=None)
        out[iid] = Price(it.get("lastLowPrice"), it.get("avg24hPrice"), it.get("low24hPrice"),
                         it.get("high24hPrice"), int(it.get("lastOfferCount") or 0),
                         trader_names.get(best["trader"], "") if best else "",
                         int(best.get("priceRUB") or 0) if best else 0,
                         max(1, int(it.get("width") or 1) * int(it.get("height") or 1)),
                         it.get("minLevelForFlea"), it.get("lastScan") or "")
    return out


def prices_age(mode: str) -> float | None:
    """Seconds since the prices were downloaded (None = never)."""
    p = _price_cache(mode)
    return time.time() - p.stat().st_mtime if p.exists() else None


def _fetch_items(mode: str) -> dict:
    """tarkov.dev's full item file (~17 MB): prices, wiki links, sizes, keyed by item id."""
    items = json.loads(_fetch(JSON_BASE.format(mode=mode, name="items"), timeout=90))["data"]["items"]
    if not isinstance(items, dict):
        raise ValueError("unexpected items file")
    return items


# ---------- wiki links ----------
WIKI_BASE = "https://escapefromtarkov.fandom.com/wiki/"
WIKI_MAX_AGE = 7 * 24 * 3600  # new items get wiki pages rarely; the name-built link covers the gap


def _wiki_cache(mode: str) -> Path:
    return CACHE_DIR / f"{mode}_wiki.json"


def _save_wiki_links(mode: str, items: dict) -> None:
    """Keep item id -> wiki page name (only links that point into the Tarkov wiki)."""
    pages = {}
    for iid, it in items.items():
        link = it.get("wikiLink") if isinstance(it, dict) else None
        if isinstance(link, str) and link.startswith(WIKI_BASE) and len(link) > len(WIKI_BASE):
            pages[iid] = link[len(WIKI_BASE):]
    if pages:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        write_atomic(_wiki_cache(mode), json.dumps(pages))


def refresh_wiki_links(mode: str, max_age: float = WIKI_MAX_AGE) -> None:
    """Download the wiki links when the saved ones are missing or older than max_age. Runs in a
    background thread at start-up; failures only mean name-built links until next time."""
    path = _wiki_cache(mode)
    if path.exists() and time.time() - path.stat().st_mtime < max_age:
        return
    try:
        _save_wiki_links(mode, _fetch_items(mode))
    except Exception as e:
        log.warning("Could not download wiki links: %s", e)


# ---------- what unlocks a quest, from the wiki ----------
WIKI_API = "https://escapefromtarkov.fandom.com/api.php"
QUEST_WIKI = CACHE_DIR / "wiki_quests.json"  # same for PvP and PvE
WIKI_BATCH = 50  # page titles per request (the API's limit)
QUEST_WIKI_VERSION = 4  # raise when parse_quest_page() reads more: an older saved copy is then read again


def quest_wiki_title(q: Quest) -> str:
    """The wiki page title of a quest: from tarkov.dev's link, else its name."""
    if q.wiki.startswith(WIKI_BASE) and len(q.wiki) > len(WIKI_BASE):
        return urllib.parse.unquote(q.wiki[len(WIKI_BASE):].split("#")[0]).replace("_", " ").strip()
    return q.name


def _title_key(title: str) -> str:
    return " ".join(title.replace("_", " ").split()).casefold()


def _infobox(text: str) -> dict[str, str]:
    """The fields of the page's {{Infobox quest ...}}, keys in lower case."""
    m = re.search(r"\{\{\s*Infobox quest", text, re.I)
    if not m:
        return {}
    depth, i = 0, m.start()
    while i < len(text):  # find the template's own closing }} (fields hold templates too)
        if text.startswith("{{", i):
            depth, i = depth + 1, i + 2
        elif text.startswith("}}", i):
            depth, i = depth - 1, i + 2
            if depth == 0:
                break
        else:
            i += 1
    fields = {}
    for part in re.split(r"\n\s*\|", "\n" + text[m.end():i - 2]):
        key, eq, value = part.partition("=")
        if eq:
            fields[key.strip().lower()] = value.strip()
    return fields


def _number(text: str) -> int:
    m = re.search(r"\d+", text or "")
    return int(m.group()) if m else 0


def parse_quest_page(text: str) -> dict | None:
    """What a quest page's infobox says unlocks it: {trader, ll, quests, level, previous: [[title, status]],
    any, other}; quests = how many of the trader's quests must be done first; other = the page lists
    requirements that aren't quests or levels (a story chapter, Scav karma); status "active" for
    "Accept [[quest]]" (taking that quest is enough), "complete" otherwise; any = the previous quests
    are alternatives ("A or B")."""
    f = _infobox(text)
    if not f:
        return None
    given = re.search(r"\[\[([^\]|#]+)", f.get("given by", ""))
    previous, last, other = [], 0, False
    prev = f.get("previous", "")
    for m in re.finditer(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", prev):
        title, before = m.group(1).strip(), prev[last:m.start()]
        last = m.end()
        if "#" in title or ":" in title:  # a section ("See requirements") or a file/category link
            other = other or "#" in title
            continue
        previous.append([title, "active" if re.search(r"\baccept", before, re.I) else "complete"])
    return {"trader": given.group(1).strip() if given else "", "ll": _number(f.get("ll requirement", "")),
            "quests": _number(f.get("ll quests", "")), "other": other, "level": _number(f.get("pmc level", "")),
            "previous": previous,
            "any": bool(re.search(r"(^|[\s>])or([\s<]|$)", re.sub(r"\[\[[^\]]*\]\]", " ", prev), re.I))}


def parse_requirements(text: str) -> dict:
    """What a quest page's ==Requirements== section says beyond quests and levels: {traders: [[trader, LL]],
    karma: [compare, value] or None, story: unlocks in a story chapter, edition: only for that game edition}."""
    m = re.search(r"==\s*Requirements\s*==(.*?)(?=\n==[^=]|\Z)", text, re.S | re.I)
    sec = m.group(1) if m else ""
    traders = []
    for line in sec.splitlines():
        lm = re.search(r"loyalty level\s*(\d+)\s*with(.*)", line, re.I)
        for t in re.findall(r"\[\[([^\]|#]+)", lm.group(2)) if lm else []:
            traders.append([t.strip(), int(lm.group(1))])
    karma = None
    km = re.search(r"scav karma(?:\]\])?\s+of\s+(at least|at most|no more than|)\s*([+\-−]?)\s*(\d+(?:\.\d+)?)",
                   sec, re.I)
    if km:
        value = float(km.group(3)) * (-1 if km.group(2) in "-−" and km.group(2) else 1)
        how = km.group(1).lower()
        karma = [">=" if how == "at least" else "<=" if how else "<=" if value < 0 else ">=", value]
    em = re.search(r"only available to (?:buyers|owners) of the \"?([^\"\n]+?)\"? edition", text, re.I)
    return {"traders": traders, "karma": karma, "edition": em.group(1).strip() if em else "",
            "story": bool(re.search(r"\bstory\b|\[\[Icebreaker\]\]|\[\[Boreas\]\]", sec, re.I))}


def load_quest_wiki() -> dict:
    """Saved wiki quest info: page title -> parse_quest_page() result (None = no such quest page)."""
    try:
        raw = json.loads(QUEST_WIKI.read_text(encoding="utf-8"))
        pages = raw.get("pages") if raw.get("version") == QUEST_WIKI_VERSION else None
        return pages if isinstance(pages, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def refresh_quest_wiki(titles: list[str], max_age: float = WIKI_MAX_AGE) -> bool:
    """Read the quest pages' infoboxes from the wiki (only each page's top part, 50 pages a request)
    when the saved copy is older than max_age or misses a quest. True when it saved a new copy.
    Runs in a background thread; failures only mean tarkov.dev's data alone until next time."""
    titles = sorted({t for t in titles if t})
    old = load_quest_wiki()
    fresh = QUEST_WIKI.exists() and time.time() - QUEST_WIKI.stat().st_mtime < max_age
    if not titles or (fresh and all(t in old for t in titles)):
        return False

    def texts_of(batch: list[str], whole: bool = False) -> dict:
        """Page title asked for -> its wikitext (top part only unless whole), None when there's no page."""
        query = {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                 "format": "json", "formatversion": "2", "redirects": "1", "titles": "|".join(batch)}
        if not whole:
            query["rvsection"] = "0"
        d = json.loads(_fetch(f"{WIKI_API}?{urllib.parse.urlencode(query)}", timeout=30))["query"]
        renamed = {r["from"]: r["to"] for r in (d.get("normalized") or []) + (d.get("redirects") or [])}
        texts = {}
        for p in d.get("pages") or []:
            revs = p.get("revisions") or []
            if revs:
                texts[p["title"]] = revs[0].get("slots", {}).get("main", {}).get("content") or ""
        out = {}
        for t in batch:
            seen, now = set(), t
            while now in renamed and now not in seen:  # normalized, then redirected
                seen.add(now)
                now = renamed[now]
            out[t] = texts.get(now)
        return out

    def read(batch: list[str]) -> dict:
        return {t: parse_quest_page(text) if text else None for t, text in texts_of(batch).items()}

    pages: dict = {}
    asked = {t: t for t in titles}  # our title -> the page title read
    try:
        for i in range(0, len(titles), WIKI_BATCH):
            pages.update(read(titles[i:i + WIKI_BATCH]))
        # a link to a page of the same name that isn't the quest (the Immunity skill): try "<name> (quest)"
        retry = [t for t, p in pages.items() if p is None and not t.endswith(" (quest)")][:WIKI_BATCH]
        if retry:
            for t, p in read([f"{t} (quest)" for t in retry]).items():
                pages[t[:-len(" (quest)")]] = p
                asked[t[:-len(" (quest)")]] = t
        # pages that point to their Requirements section (Scav karma, other traders, story): read them whole
        other = [t for t, p in pages.items() if p and p.get("other")]
        for i in range(0, len(other), WIKI_BATCH):
            texts = texts_of([asked[t] for t in other[i:i + WIKI_BATCH]], whole=True)
            for t in other[i:i + WIKI_BATCH]:
                pages[t].update(parse_requirements(texts.get(asked[t]) or ""))
    except Exception as e:
        log.warning("Could not read quest pages from the wiki: %s", e)
        return False
    got = sum(p is not None for p in pages.values())
    if got < len(titles) // 2:  # the wiki changed its layout?
        log.warning("Only %d of %d quest pages on the wiki could be read", got, len(titles))
        return False
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    write_atomic(QUEST_WIKI, json.dumps({"version": QUEST_WIKI_VERSION, "pages": pages}))
    return True


# ---------- icons ----------
def icon_path(item_id: str) -> Path:
    return ICON_DIR / f"{_file_name(item_id)}.png"


def station_icon_path(st: Station) -> Path:
    return ICON_DIR / f"station-{_file_name(st.normalized)}.png"


def _download_image(url: str, dest: Path) -> bool:
    try:
        raw = _fetch(url, timeout=30)
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
        ok, png = cv2.imencode(".png", img) if img is not None else (False, None)
        if not ok:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(dest, png.tobytes())  # a half-written icon would count as downloaded
        return True
    except Exception as e:
        log.warning("Icon download failed for %s: %s", url, e)
        return False


def ensure_item_icon(item_id: str) -> Path | None:
    p = icon_path(item_id)
    if p.exists() or _download_image(f"{ASSET_BASE}{item_id}-icon.webp", p):
        return p
    return None


def ensure_station_icon(st: Station) -> Path | None:
    p = station_icon_path(st)
    if p.exists() or _download_image(st.image_url, p):
        return p
    return None


def load_item_icon_bgr(item_id: str) -> np.ndarray | None:
    p = ensure_item_icon(item_id)
    if not p:
        return None
    img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 3 and img.shape[2] == 4:  # flatten transparency onto Tarkov's dark tile colour
        a = img[:, :, 3:4].astype(np.float32) / 255.0
        img = (img[:, :, :3].astype(np.float32) * a + 40 * (1 - a)).astype(np.uint8)
    return img


def format_count(item_id: str, n: int) -> str:
    """Money as "1 200 000" with non-breaking spaces, so a label never wraps inside the number."""
    if item_id in CURRENCIES:
        return f"{n:,}".replace(",", "\u00a0")
    return str(n)


def format_money(item_id: str, n: int) -> str:
    """A money amount with its symbol: "100 980 ₽" (non-breaking spaces)."""
    return f"{format_count(item_id, n)}\u00a0{CURRENCIES[item_id]}"
