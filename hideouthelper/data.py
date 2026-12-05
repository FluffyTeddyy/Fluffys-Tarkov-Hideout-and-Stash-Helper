"""Hideout requirements from tarkov.dev (the PvE data set), cached in data/ so it works offline.

tarkov.dev publishes static JSON at json.tarkov.dev (the same files its website loads), which keeps
working even when its GraphQL API is down. Item icons come from assets.tarkov.dev and are cached
as PNG (Qt can't always read webp)."""
from __future__ import annotations

import json
import re
import logging
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

# Where config.json, state.json, VERSION and data/ live: the project folder, or next to
# HideoutHelper.exe in the exe edition (never inside its _internal folder).
FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
ICON_DIR = DATA_DIR / "icons"
JSON_BASE = "https://json.tarkov.dev/{mode}/{name}"
ASSET_BASE = "https://assets.tarkov.dev/"
FILES = ("hideout", "hideout_en", "items_en", "traders_en", "tasks", "tasks_en")
MAX_AGE = 12 * 3600  # re-download the data twice a day at most
ROUBLES = "5449016a4bdc2d6f028b456f"
DOLLARS = "5696686a4bdc2da3298b456a"
EUROS = "569668774bdc2da2298b4568"
CURRENCIES = {ROUBLES: "₽", DOLLARS: "$", EUROS: "€"}
SKILL_NAMES = {"HideoutManagement": "Hideout Management"}
USER_AGENT = "tarkov-hideout-helper/1.0"
MAX_QUEST_KINDS = 10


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
    kappa: bool = False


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
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def refresh_data(mode: str = "pve", force: bool = False) -> list[str]:
    """Download the data files that are missing or old. Returns problems (empty = all fine)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    problems = []
    for name in FILES:
        path = CACHE_DIR / f"{mode}_{name}.json"
        if not force and path.exists() and time.time() - path.stat().st_mtime < MAX_AGE:
            continue
        try:
            raw = _fetch(JSON_BASE.format(mode=mode, name=name))
            json.loads(raw)["data"]  # make sure it's real before replacing the cache
            path.write_bytes(raw)
        except Exception as e:  # offline, site down... keep the old copy
            log.warning("Could not download %s: %s", name, e)
            if not path.exists():
                problems.append(f"{name}: {e}")
    return problems


class HideoutDb:
    def __init__(self, mode: str = "pve"):
        def load(name):
            return json.loads((CACHE_DIR / f"{mode}_{name}.json").read_text(encoding="utf-8"))["data"]

        self._used: set[str] | None = None
        raw = load("hideout")
        names = load("hideout_en")
        self.item_names: dict[str, str] = {}
        self.item_short: dict[str, str] = {}
        for k, v in load("items_en").items():
            iid, _, kind = k.partition(" ")
            if kind == "Name":
                self.item_names[iid] = v
            elif kind == "ShortName":
                self.item_short[iid] = v
        traders = load("traders_en")
        trader_name = {k.split(" ")[0]: v for k, v in traders.items() if k.endswith(" Nickname")}

        self.trader_names = trader_name
        self.quest_uses: dict[str, list[QuestUse]] = {}
        try:
            self._load_quests(load("tasks"), load("tasks_en"))
        except (OSError, ValueError, KeyError) as e:  # quests are extra: the hideout part still works
            log.warning("No quest data: %s", e)

        self.stations: dict[str, Station] = {}
        for sid, s in raw.items():
            st = Station(sid, names.get(s["name"], s["normalizedName"]), s["normalizedName"])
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
                    traders=[(trader_name.get(r["trader"], r["trader"]), r["value"])
                             for r in lv["traderRequirements"] if r.get("requirementType", "level") == "level"],
                    skills=[(SKILL_NAMES.get(r["skill"], names.get(r["skill"], r["skill"])), r["level"])
                            for r in lv["skillRequirements"]],
                ))
            st.levels.sort(key=lambda lv: lv.level)
            self.stations[sid] = st

    def _load_quests(self, raw: dict, names: dict) -> None:
        """Found-in-Raid hand-ins only: anything else can be bought back when the quest comes up.
        "Any of these" objectives with lots of items (any weapon, any armour...) are left out."""
        seen: dict[tuple[str, str], QuestUse] = {}
        for t in raw["tasks"].values():
            name = names.get(t["name"], t["name"])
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
                                 int(o.get("count") or 1), len(items), t.get("factionName") or "Any",
                                 bool(t.get("kappaRequired")))
                    seen[key] = u
                    self.quest_uses.setdefault(iid, []).append(u)

    def ordered(self) -> list[Station]:
        return sorted(self.stations.values(), key=lambda s: s.name)

    def by_name(self, name: str) -> Station | None:
        n = name.strip().lower()
        return next((s for s in self.stations.values() if s.name.lower() == n), None)

    def item_name(self, iid: str) -> str:
        return self.item_names.get(iid, iid)

    def short_name(self, iid: str) -> str:
        return self.item_short.get(iid) or self.item_name(iid)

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


# ---------- icons ----------
def icon_path(item_id: str) -> Path:
    return ICON_DIR / f"{item_id}.png"


def station_icon_path(st: Station) -> Path:
    return ICON_DIR / f"station-{st.normalized}.png"


def _download_image(url: str, dest: Path) -> bool:
    try:
        raw = _fetch(url, timeout=30)
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
        if img is None:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        return bool(cv2.imwrite(str(dest), img))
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
    if item_id in CURRENCIES:
        return f"{n:,}".replace(",", " ")
    return str(n)
