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
FILES = ("hideout", "hideout_en", "items_en", "traders_en", "tasks", "tasks_en")
MAX_AGE = 12 * 3600  # re-download the data twice a day at most
ROUBLES = "5449016a4bdc2d6f028b456f"
DOLLARS = "5696686a4bdc2da3298b456a"
EUROS = "569668774bdc2da2298b4568"
CURRENCIES = {ROUBLES: "₽", DOLLARS: "$", EUROS: "€"}
SKILL_NAMES = {"HideoutManagement": "Hideout Management"}
USER_AGENT = "tarkov-hideout-helper/1.0"
MAX_QUEST_KINDS = 10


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
        self.quest_uses: dict[str, list[QuestUse]] = {}
        try:
            self._load_quests(load("tasks"), load("tasks_en"))
        except (OSError, ValueError, KeyError) as e:  # quests are extra: the hideout part still works
            log.warning("No quest data: %s", e)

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
