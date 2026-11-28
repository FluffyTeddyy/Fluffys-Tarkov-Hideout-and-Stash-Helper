"""Hideout requirements from tarkov.dev (the PvE data set), cached in data/ so it works offline.

tarkov.dev publishes static JSON at json.tarkov.dev (the same files its website loads), which keeps
working even when its GraphQL API is down. Item icons come from assets.tarkov.dev and are cached
as PNG (Qt can't always read webp)."""
from __future__ import annotations

import json
import logging
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
ICON_DIR = DATA_DIR / "icons"
JSON_BASE = "https://json.tarkov.dev/{mode}/{name}"
ASSET_BASE = "https://assets.tarkov.dev/"
FILES = ("hideout", "hideout_en", "items_en", "traders_en")
MAX_AGE = 12 * 3600  # re-download the data twice a day at most
ROUBLES = "5449016a4bdc2d6f028b456f"
DOLLARS = "5696686a4bdc2da3298b456a"
EUROS = "569668774bdc2da2298b4568"
CURRENCIES = {ROUBLES: "₽", DOLLARS: "$", EUROS: "€"}
SKILL_NAMES = {"HideoutManagement": "Hideout Management"}
USER_AGENT = "tarkov-hideout-helper/1.0"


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

    def ordered(self) -> list[Station]:
        return sorted(self.stations.values(), key=lambda s: s.name)

    def by_name(self, name: str) -> Station | None:
        n = name.strip().lower()
        return next((s for s in self.stations.values() if s.name.lower() == n), None)

    def item_name(self, iid: str) -> str:
        return self.item_names.get(iid, iid)

    def short_name(self, iid: str) -> str:
        return self.item_short.get(iid) or self.item_name(iid)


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
