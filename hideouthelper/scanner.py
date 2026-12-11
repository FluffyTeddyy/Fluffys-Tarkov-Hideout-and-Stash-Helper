"""Reads a hideout screenshot.

What it finds:
  * the open upgrade window: station name + "LEVEL 03 UPGRADE REQUIREMENTS" -> which level is next,
    and every "have/need" count under the requirement icons;
  * the station bar at the bottom: "Lavatory 02", "Medstation 02"... -> current level of each
    station that's visible, so one press also updates the stations you didn't open.

The requirement list itself (which items, how many, Found-in-Raid) comes from tarkov.dev, so the
scan only has to work out how many you HAVE of each one. Counts are matched to items by their
"need" number; when two items need the same amount, the icon above the count decides."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from .data import HideoutDb, ItemReq, Station, load_item_icon_bgr
from .ocr import Line, WindowsOcr

# OCR mix-ups between digits and look-alike letters in Tarkov's font.
DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "Ø": "0", "ø": "0", "θ": "0", "∅": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "|": "1", "i": "1",
                           "!": "1", "L": "1", "Z": "2", "z": "2", "S": "5", "s": "5", "B": "8", "g": "9",
                           "G": "6", "b": "6", "T": "7"})
_D = "0-9OoØøθ∅DQIl|i!LZzSsBgGbT"
NUM = rf"[{_D}](?:[{_D}]|[ ,. ](?=[0-9OoØøθ∅DQ]{{3}}))*"
COUNT_RE = re.compile(rf"({NUM})\s*[/7]\s*({NUM})")
HEADER_RE = re.compile(r"LEVE[LI1]\s*([0-9OoØøDIl]{1,2})\s+.*REQ", re.I)
# a station that isn't built yet says "CONSTRUCTION REQUIREMENTS" (that window is for level 1)
BUILD_HEADER_RE = re.compile(r"CONSTRUC\w*\s+REQ", re.I)
CONSTRUCTION_RE = re.compile(r"CONSTRUCTION\s+TIME|PRODUCTION|BACK|UPGRADE$|CONSTRUCT$|FUTURE\s+BONUS", re.I)
LOCKED_RE = re.compile(r"^Lock", re.I)
UPGRADING_RE = re.compile(r"Up\s*gr[ao]d[il1]n|Constructing", re.I)
BONUSES_RE = re.compile(r"CURRENT\s+BONUS", re.I)  # every station window shows its current bonuses


def is_header(text: str) -> bool:
    return bool(HEADER_RE.search(text) or BUILD_HEADER_RE.search(text))


def header_level(text: str) -> int | None:
    m = HEADER_RE.search(text)
    if m:
        return to_int(m.group(1))
    return 1 if BUILD_HEADER_RE.search(text) else None


def to_int(s: str) -> int | None:
    s = re.sub(r"[ ,. ]", "", s).translate(DIGIT_FIX)
    return int(s) if s.isdigit() else None


@dataclass
class CountRead:
    have: int
    need: int
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2


@dataclass
class ScanResult:
    station: Station | None = None
    target_level: int | None = None
    # requirement -> how many you have (only the ones that were read)
    have: list[tuple[ItemReq, int]] = field(default_factory=list)
    missing_reads: list[ItemReq] = field(default_factory=list)
    bar_levels: dict[str, int] = field(default_factory=dict)  # station id -> current level
    # stations the bar shows as "Upgrading" (their bar level is the one before the upgrade)
    bar_upgrading: set[str] = field(default_factory=set)
    upgrading: bool = False  # the open window's station is being upgraded to target_level right now
    maxed: bool = False  # the open window is a station at its max level: nothing left to build

    @property
    def found_anything(self) -> bool:
        return bool(self.station or self.bar_levels)


# ---------- helpers ----------
def _rows(lines: list[Line]) -> list[Line]:
    """Windows OCR sometimes splits one label ("Rest Space") into separate lines; join words that
    sit on the same baseline right next to each other."""
    words = sorted((w for ln in lines for w in ln.words), key=lambda w: (round(w.cy / 6), w.x))
    rows: list[Line] = []
    for w in sorted(words, key=lambda w: w.x):
        for r in rows:
            last = r.words[-1]
            if abs(last.cy - w.cy) < 0.45 * max(last.h, w.h) and 0 <= w.x - last.right < 1.2 * max(last.h, w.h) \
                    and abs(last.h - w.h) < 0.5 * max(last.h, w.h):
                r.words.append(w)
                break
        else:
            rows.append(Line([w]))
    return rows


def _clean(s: str) -> str:
    return re.sub(r"[^a-z ]", "", s.lower()).strip()


def match_station(text: str, db: HideoutDb) -> Station | None:
    """Exact-ish match of a whole label to a station name (a stray icon glyph in front is OK)."""
    t = _clean(text)
    if not t:
        return None
    words = t.split()
    candidates = {t}
    if len(words) > 1 and len(words[0]) <= 2:  # "d security" -> the lock icon read as a letter
        candidates.add(" ".join(words[1:]))
    best, best_r = None, 0.0
    for st in db.stations.values():
        n = st.name.lower()
        for c in candidates:
            r = difflib.SequenceMatcher(None, c, n).ratio()
            if r > best_r:
                best, best_r = st, r
    return best if best_r >= 0.86 else None


def text_mask(bgr: np.ndarray) -> np.ndarray:
    """Dark text on white: keeps the off-white digits, drops the red ✗ / blue ✓ and the background."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    keep = (hsv[:, :, 1] < 80) & (hsv[:, :, 2] > 130)
    out = np.full(bgr.shape[:2], 255, np.uint8)
    out[keep] = 255 - np.clip((hsv[:, :, 2][keep].astype(np.int32) - 60) * 2, 0, 255).astype(np.uint8)
    return out


def frame_mask(bgr: np.ndarray) -> np.ndarray:
    """The requirement icons have a thin light-cyan frame; their inside is a much darker blue."""
    b, g, r = (bgr[:, :, i].astype(np.int32) for i in range(3))
    m = ((b > 100) & (g > 90) & (b - r > 20)).astype(np.uint8) * 255
    return cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))


def find_tiles(bgr: np.ndarray, min_side: int = 24) -> list[tuple[int, int, int, int]]:
    """Square framed icon tiles (x, y, w, h), left to right."""
    # The frame glows brightest at its top-left and bottom-right corners and fades in between, so
    # a tile usually shows up as two "L" shapes whose boxes overlap: merge overlapping pieces.
    cnts, _ = cv2.findContours(frame_mask(bgr), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = [list(cv2.boundingRect(c)) for c in cnts]
    boxes = [[x, y, x + w, y + h] for x, y, w, h in boxes if max(w, h) >= min_side * 0.4]
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                t = 3  # pieces that just touch belong together too
                if a[0] < b[2] + t and b[0] < a[2] + t and a[1] < b[3] + t and b[1] < a[3] + t:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    out = [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes
           if x1 - x0 >= min_side and 0.85 < (x1 - x0) / max(y1 - y0, 1) < 1.18]
    out = _complete_tiles(out)
    return sorted(out, key=lambda r: (r[1] // max(r[3], 1), r[0]))


def _complete_tiles(sq: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """On a bright background the frame's middle fades out completely, leaving only its top-left and
    bottom-right corners, each a square of half the tile's size. Join such pairs, and grow a lone
    corner to the full tile using the top and bottom of its row."""
    sq = list(sq)
    joined = True
    while joined:
        joined = False
        for i, a in enumerate(sq):
            for j, b in enumerate(sq):
                if i == j or not (0.7 < a[2] / b[2] < 1.4):
                    continue
                s = max(a[2], b[2])
                gx, gy = b[0] - (a[0] + a[2]), b[1] - (a[1] + a[3])  # b below and right of a
                if -0.3 * s <= gx <= 0.5 * s and -0.3 * s <= gy <= 0.5 * s:
                    u = (a[0], a[1], b[0] + b[2] - a[0], b[1] + b[3] - a[1])
                    if 0.85 < u[2] / max(u[3], 1) < 1.18:
                        sq = [t for k, t in enumerate(sq) if k not in (i, j)] + [u]
                        joined = True
                        break
            if joined:
                break
    # rows: boxes whose heights overlap
    rows: list[list[tuple[int, int, int, int]]] = []
    for t in sorted(sq, key=lambda t: t[1]):
        for r in rows:
            if t[1] < max(q[1] + q[3] for q in r) + 0.2 * t[3]:
                r.append(t)
                break
        else:
            rows.append([t])
    out = []
    for r in rows:
        top, bottom = min(t[1] for t in r), max(t[1] + t[3] for t in r)
        size = bottom - top
        small = [t for t in r if t[3] < 0.7 * size]
        full = [t for t in r if t[3] >= 0.7 * size]
        if not small or not (1.6 * max(t[3] for t in small) <= size <= 2.6 * max(t[3] for t in small)):
            out += r
            continue
        out += full
        for x, y, w, h in small:
            if abs(y - top) < 0.25 * size:  # top-left corner
                g = (x, top, size, size)
            elif abs(y + h - bottom) < 0.25 * size:  # bottom-right corner
                g = (x + w - size, top, size, size)
            else:
                continue
            if all(abs(g[0] - f[0]) > 0.5 * size for f in out if abs(f[1] - top) < 0.5 * size):
                out.append(g)
    return out


@dataclass
class Group:
    ink: np.ndarray  # dark text on white, cropped tight
    x: int
    y: int
    w: int
    h: int


def _unslash_zeros(ink: np.ndarray) -> np.ndarray:
    """Tarkov draws 0 with a slash through it, which Windows OCR often refuses to read (it then drops
    the whole "0/1"). A slashed zero is a ring whose inside is cut into two holes lying diagonally
    (an 8's two holes are stacked straight); redraw those as a plain 0."""
    dark = (ink < 140).astype(np.uint8)
    cnts, hier = cv2.findContours(dark, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hier is None:
        return ink
    out = ink.copy()
    hier = hier[0]
    for i, c in enumerate(cnts):
        if hier[i][3] != -1:
            continue  # a hole, not a glyph
        holes, j = [], hier[i][2]
        while j != -1:
            if cv2.contourArea(cnts[j]) >= 2:
                holes.append((cv2.contourArea(cnts[j]), cv2.boundingRect(cnts[j])))
            j = hier[j][0]
        x, y, w, h = cv2.boundingRect(c)
        if len(holes) != 2 or h < 6 or not (0.4 < w / h < 1.0):
            continue
        if cv2.contourArea(c) < 0.66 * w * h:  # round outline (a 4 is more of a triangle)
            continue
        (a_area, (ax, ay, aw, ah)), (b_area, (bx, by, bw, bh)) = holes
        if min(a_area, b_area) < 0.4 * max(a_area, b_area):  # two halves of about the same size
            continue
        overlap = min(ay + ah, by + bh) - max(ay, by)  # an 8's holes don't share any rows
        if overlap < 0.3 * min(ah, bh):
            continue
        stroke = max(1, round(w * 0.2))
        out[y:y + h, x:x + w] = 255
        cv2.ellipse(out, (x + w // 2, y + h // 2), (max(1, (w - stroke) // 2), max(1, (h - stroke) // 2)),
                    0, 0, 360, int(ink[y:y + h, x:x + w].min()), stroke)
    return out


def count_groups(band: np.ndarray) -> list[Group]:
    """Split a strip into word-like groups of off-white glyphs, without the coloured ✓/✗ marks."""
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    s, v = hsv[:, :, 1], hsv[:, :, 2].astype(np.float32)
    m = ((s < 90) & (v > 110)).astype(np.uint8)
    # glow around a mark is strongly coloured; around the digits it isn't
    glow = cv2.dilate(((s > 110) & (v > 90)).astype(np.uint8), np.ones((5, 5), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    H = band.shape[0]
    comps = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if not (0.2 * H <= h <= 0.8 * H) or area < 3:
            continue
        if glow[y:y + h, x:x + w].mean() > 0.35:  # a ✓ or ✗
            continue
        comps.append((x, y, w, h, i))
    if not comps:
        return []
    th = int(np.median([c[3] for c in comps]))
    comps.sort()
    groups, cur = [], [comps[0]]
    for c in comps[1:]:
        px = max(p[0] + p[2] for p in cur)
        if c[0] - px > 1.1 * th:  # a big gap starts the next count
            groups.append(cur)
            cur = [c]
        else:
            cur.append(c)
    groups.append(cur)
    out = []
    ink_all = np.where(m > 0, 255 - np.clip((v - 60) * 2.2, 0, 255), 255).astype(np.uint8)
    for g in groups:
        x0 = min(c[0] for c in g)
        y0 = min(c[1] for c in g)
        x1 = max(c[0] + c[2] for c in g)
        y1 = max(c[1] + c[3] for c in g)
        if x1 - x0 < th:  # a lone stray mark
            continue
        keep = np.isin(lab[y0:y1, x0:x1], [c[4] for c in g])
        ink = np.where(keep, ink_all[y0:y1, x0:x1], 255).astype(np.uint8)
        ink = _unslash_zeros(cv2.copyMakeBorder(ink, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255))
        out.append(Group(ink, int(x0), int(y0), int(x1 - x0), int(y1 - y0)))
    return out


def _as_line(groups: list[Group], th: int, gap: int, bold: bool = False):
    """Glyph groups re-laid as one tidy line of dark text on white, each scaled to height th, for OCR.
    Returns the BGR image and each group's (x0, x1, group) in it."""
    parts, spans, x = [], [], 30
    for g in groups:
        ink = cv2.resize(g.ink, (max(1, round(g.ink.shape[1] * th / g.ink.shape[0])), th),
                         interpolation=cv2.INTER_CUBIC)
        if bold:
            ink = cv2.erode(np.where(ink < 150, 0, 255).astype(np.uint8), np.ones((2, 2), np.uint8))
        parts += [ink, np.full((th, gap), 255, np.uint8)]
        spans.append((x, x + ink.shape[1], g))
        x += ink.shape[1] + gap
    line = cv2.copyMakeBorder(np.hstack(parts), 25, 25, 30, 30, cv2.BORDER_CONSTANT, value=255)
    return cv2.cvtColor(line, cv2.COLOR_GRAY2BGR), spans


def counts_in_lines(lines: list[Line]) -> list[CountRead]:
    out = []
    for ln in lines:
        text, spans, pos = "", [], 0
        for w in ln.words:
            if text:
                text += " "
                pos += 1
            spans.append((pos, pos + len(w.text), w))
            text += w.text
            pos += len(w.text)
        for m in COUNT_RE.finditer(text):
            have, need = to_int(m.group(1)), to_int(m.group(2))
            if have is None or need is None or need == 0:
                continue
            ws = [w for a, b, w in spans if a < m.end() and b > m.start()]
            x0, y0 = min(w.x for w in ws), min(w.y for w in ws)
            x1, y1 = max(w.right for w in ws), max(w.bottom for w in ws)
            out.append(CountRead(have, need, x0, y0, x1 - x0, y1 - y0))
    return out


def _without_a_group(n: int) -> set[int]:
    """n with one of its 3-digit groups left out: 1 200 000 -> {1000, 1200} (the first group stays)."""
    groups = f"{n:,}".split(",")
    return {int("".join(groups[:i] + groups[i + 1:])) for i in range(1, len(groups))}


def _vote(reads: list[CountRead], valid_needs: set[int]) -> list[CountRead]:
    """Several OCR passes read the same spot; keep one answer per spot, the one most passes agree
    on (reads whose "need" isn't a real requirement count for nothing)."""
    groups: list[list[CountRead]] = []
    for r in reads:
        g = next((g for g in groups if abs(g[0].cx - r.cx) < max(g[0].w, r.w) * 0.6
                  and abs(g[0].y - r.y) < max(g[0].h, r.h)), None)
        if g is None:
            groups.append([r])
        else:
            g.append(r)
    out = []
    for g in groups:
        ok = [r for r in g if r.need in valid_needs]
        if not ok:
            continue
        tally: dict[tuple[int, int], list[CountRead]] = {}
        for r in ok:
            tally.setdefault((r.have, r.need), []).append(r)

        # OCR drops a whole digit group of a big number ("1 200 000" read as "1 000") but doesn't
        # add one: such a read also counts for the full number
        def votes(key):
            have, need = key
            return len(tally[key]) + sum(len(tally.get((h, need), ())) for h in _without_a_group(have))
        out.append(tally[max(tally, key=votes)][0])
    return sorted(out, key=lambda r: (round(r.y / max(r.h, 1) / 3), r.x))


def _icon_score(tile: np.ndarray, icon: np.ndarray) -> float:
    """How alike a screen tile and a tarkov.dev icon look (higher = more alike)."""
    size = 40
    a = cv2.resize(tile, (size, size), interpolation=cv2.INTER_AREA)
    b = cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA)
    # skip the corner badges (FIR tick, the "in stash" symbol)
    m = size // 6
    a, b = a[m:-m, m:-m], b[m:-m, m:-m]
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float32)
    ga, gb = ga - ga.mean(), gb - gb.mean()
    corr = float((ga * gb).sum() / (np.sqrt((ga ** 2).sum() * (gb ** 2).sum()) + 1e-6))
    ha = cv2.calcHist([a], [0, 1, 2], None, [6, 6, 6], [0, 256] * 3)
    hb = cv2.calcHist([b], [0, 1, 2], None, [6, 6, 6], [0, 256] * 3)
    cv2.normalize(ha, ha)
    cv2.normalize(hb, hb)
    hist = float(cv2.compareHist(ha, hb, cv2.HISTCMP_CORREL))
    return corr + 0.5 * hist


# ---------- the scanner ----------
class Scanner:
    def __init__(self, db: HideoutDb, ocr: WindowsOcr | None = None):
        self.db = db
        self.ocr = ocr or WindowsOcr()
        self._icon_cache: dict[str, np.ndarray | None] = {}

    def icon(self, iid: str) -> np.ndarray | None:
        if iid not in self._icon_cache:
            self._icon_cache[iid] = load_item_icon_bgr(iid)
        return self._icon_cache[iid]

    def scan(self, img: np.ndarray) -> ScanResult:
        res = ScanResult()
        lines = self.ocr.read(img)
        rows = _rows(lines)
        header = next((ln for ln in lines if is_header(ln.text)), None)
        if header is None:  # small text on big screens: try again enlarged
            lines2 = self.ocr.read(img, 2.0)
            header = next((ln for ln in lines2 if is_header(ln.text)), None)
            if header is not None:
                lines = lines2
                rows = _rows(lines)

        self._read_bar(img, rows, header, res)
        # the bar's names are small; read the bottom of the screen again, enlarged, for any it missed
        y0 = int(img.shape[0] * 0.85)
        strip = self.ocr.read(img[y0:], 2.0)
        for ln in strip:
            for w in ln.words:
                w.y += y0
        more = ScanResult()
        self._read_bar(img, _rows(strip), header, more)
        for sid, lvl in more.bar_levels.items():
            res.bar_levels.setdefault(sid, lvl)
        res.bar_upgrading |= more.bar_upgrading
        if header is None:  # no upgrade window open: only the station bar, or a maxed station's window
            self._read_maxed(lines, res)
            return res
        self._read_popup(img, lines, rows, header, res)
        return res

    def _read_maxed(self, lines: list[Line], res: ScanResult) -> None:
        """A station window without requirements: the station is at its max level. It shows the name
        and "CURRENT BONUSES" (one-level stations like the Library show no level number at all)."""
        bonus = next((ln for ln in lines if BONUSES_RE.search(ln.text)), None)
        if bonus is None:
            return
        above = [ln for ln in lines if ln.y < bonus.y]
        if any(UPGRADING_RE.search(ln.text) for ln in above):  # still being built
            return
        titles = [(ln, st) for ln in above if (st := match_station(ln.text, self.db))]
        if titles:
            res.station = max(titles, key=lambda t: t[0].y)[1]  # the window's title: nearest above
            res.maxed = True

    # ----- station bar -----
    def _read_bar(self, img, rows: list[Line], header: Line | None, res: ScanResult) -> None:
        digits = [w for r in rows for w in r.words if re.fullmatch(r"[0-9OoØøDIl]{2}", w.text)]
        locked = [w for r in rows for w in r.words if LOCKED_RE.match(w.text)]
        busy = [w for r in rows for w in r.words if UPGRADING_RE.search(w.text)]
        for r in rows:
            st = match_station(r.text, self.db)
            if st is None:
                continue
            h = r.bottom - r.y
            if header is not None and r.y < header.bottom:  # the popup's own title, not the bar
                continue

            def under(w, r=r, h=h):  # a word just under the name
                return r.cy < w.cy < r.cy + 2.5 * h and r.x - h < w.x < r.x + 2 * h

            # "Upgrading (07:30:57)" under the name while it's being built
            if any(under(w) for w in busy):
                res.bar_upgrading.add(st.id)
            near = [d for d in digits
                    if r.cy < d.cy < r.cy + 3 * h and r.x - 5 * h < d.right <= r.x + 0.5 * h]
            if near:
                lvl = to_int(min(near, key=lambda d: (r.x - d.right) + abs(d.cy - r.cy)).text)
            elif any(under(w) for w in locked):  # not built yet: "Locked" instead of a level
                lvl = 0
            else:  # e.g. drawn over the striped icon of a station that's being upgraded
                lvl = self._bar_digits(img, r)
            if lvl is not None and 0 <= lvl <= st.max_level:
                res.bar_levels[st.id] = lvl

    def _bar_digits(self, img, r: Line) -> int | None:
        """The level under a bar name ("02"), cut out as clean glyphs and read twice; kept only if
        both reads agree, since the icon behind it can be busy."""
        h = r.bottom - r.y
        reads: list[int] = []
        # a few crop sizes: the stripes behind it merge with the digits in some and not in others
        for k0, k1, a, b in ((0.8, 3.0, 3.0, 0.3), (0.9, 2.6, 2.6, 0.2), (1.0, 2.5, 2.5, 0.1)):
            y0, y1 = int(r.cy + k0 * h), int(r.cy + k1 * h)
            x0, x1 = int(max(0, r.x - a * h)), int(r.x + b * h)
            if y1 > img.shape[0] or x1 <= x0:
                continue
            groups = count_groups(img[y0:y1, x0:x1])
            if not groups:
                continue
            line, _ = _as_line(groups, 30, 20)
            for scale in (1.0, 1.5):
                text = " ".join(ln.text for ln in self.ocr.read(line, scale))
                m = re.fullmatch(r"\s*([0-9OoØøDIl]{2})\s*", text)
                if m and to_int(m.group(1)) is not None:
                    reads.append(to_int(m.group(1)))
        # trust it only when the reads agree
        return reads[0] if len(reads) >= 2 and len(set(reads)) == 1 else None

    # ----- the upgrade window -----
    def _read_popup(self, img, lines, rows, header: Line, res: ScanResult) -> None:
        target = header_level(header.text)
        hh = header.bottom - header.y
        # the station title: the nearest station label above the requirements header
        titles = [(r, match_station(r.text, self.db)) for r in rows
                  if r.bottom <= header.y and header.y - r.bottom < 20 * hh]
        titles = [(r, st) for r, st in titles if st is not None]
        if not titles:  # an upgrade window, but the station name wasn't readable
            return
        title, st = max(titles, key=lambda t: t[0].y)
        res.station = st
        # under the title: "Upgrading (07:30:57)" while this level is being built
        res.upgrading = any(UPGRADING_RE.search(ln.text) for ln in lines
                            if title.bottom - 2 <= ln.y < header.y and abs(ln.x - title.x) < 8 * hh)
        lvl = st.level(target) if target is not None else None
        if lvl is None:  # couldn't read which level the window is for
            return
        res.target_level = target

        # Region between the header and "CONSTRUCTION TIME" (or the buttons).
        y0 = int(header.bottom + 0.3 * hh)
        enders = [ln for ln in lines if ln.y > header.bottom and CONSTRUCTION_RE.search(ln.text)]
        y1 = int(min((ln.y for ln in enders), default=header.bottom + 25 * hh))
        x0 = int(max(0, header.cx - 22 * hh))
        x1 = int(min(img.shape[1], header.cx + 22 * hh))
        self.read_requirements(img, (x0, y0, x1, y1), lvl.items, res)

    def read_requirements(self, img, box, reqs: list[ItemReq], res: ScanResult) -> None:
        """Read the have/need counts inside box (x0, y0, x1, y1) and pair them with reqs."""
        x0, y0, x1, y1 = box
        region = img[y0:y1, x0:x1]
        if region.size == 0:
            return
        reads = []

        def ocr_into(src, ox, oy, scales):
            for scale in scales:
                for c in counts_in_lines(self.ocr.read(src, scale)):
                    c.x += ox
                    c.y += oy
                    reads.append(c)

        # 1) the whole area at once
        for src in (text_mask(region), region):
            ocr_into(src, x0, y0, (2.0, 3.0))
        # 2) the row of counts under the icons, cleaned up and re-laid as one tidy line of text
        #    (Windows OCR skips short bits of text floating on a busy background)
        def band_into(by0, by1):
            for c in self._read_band(region[by0:by1]):
                c.x += x0
                c.y += y0 + by0
                reads.extend([c, c])  # cleaner than the other passes: counts double in the vote

        tiles = find_tiles(region)
        done_bands: list[tuple[int, int]] = []
        for band_y in sorted({ty + th for tx, ty, tw, th in tiles}):
            size = max(tw for tx, ty, tw, th in tiles if ty + th == band_y)
            by0, by1 = band_y, min(region.shape[0], band_y + int(0.5 * size))
            if by1 - by0 < 6 or any(abs(band_y - b) < size // 3 for b, _ in done_bands):
                continue
            done_bands.append((by0, by1))
            band_into(by0, by1)
        # Tile frames can be too faint to find (then a band may cut through the text): also read a
        # band on every row where the passes above found counts, unless one already covers it well.
        for r in sorted(reads, key=lambda r: r.y):
            ty0, ty1 = int(r.y - y0), int(r.y - y0 + r.h)
            pad = max(3, int(r.h))
            if any(b0 <= ty0 - pad // 3 and b1 >= ty1 + pad // 3 for b0, b1 in done_bands):
                continue
            by0, by1 = max(0, ty0 - pad), min(region.shape[0], ty1 + pad)
            done_bands.append((by0, by1))
            band_into(by0, by1)
        reads = _vote(reads, {q.count for q in reqs})
        self._assign(img, reqs, reads, res)

    def _read_band(self, band: np.ndarray) -> list[CountRead]:
        """band: a strip holding a row of "have/need ✓" texts. Returns reads in band coordinates."""
        groups = count_groups(band)
        if not groups:
            return []
        out = []
        # Windows OCR is picky about small text and skips different counts depending on size and
        # stroke weight, so read a few renderings and let the vote settle it.
        for th, bold in ((30, False), (40, False), (30, True), (40, True)):
            line, spans = _as_line(groups, th, int(th * 1.7), bold)
            words = [w for ln in self.ocr.read(line) for w in ln.words]
            for a, b, g in spans:
                text = " ".join(w.text for w in words if a - 5 <= w.cx <= b + 5)
                m = COUNT_RE.search(text)
                if not m:
                    continue
                have, need = to_int(m.group(1)), to_int(m.group(2))
                if have is None or not need:
                    continue
                out.append(CountRead(have, need, g.x, g.y, g.w, g.h))
        return out

    def _assign(self, img, reqs: list[ItemReq], reads: list[CountRead], res: ScanResult) -> None:
        """Pair each read count with a requirement: by "need" number, then by icon."""
        pending = list(reqs)
        by_need: dict[int, list[CountRead]] = {}
        for r in reads:
            by_need.setdefault(r.need, []).append(r)
        for need, rs in by_need.items():
            cands = [q for q in pending if q.count == need]
            if not cands:
                continue
            if len(cands) == 1 and len(rs) == 1:
                pairs = [(rs[0], cands[0])]
            else:
                scored = []
                for r in rs:
                    tile = self._tile_above(img, r)
                    for q in cands:
                        ic = self.icon(q.item_id)
                        s = _icon_score(tile, ic) if tile is not None and ic is not None else 0.0
                        scored.append((s, id(r), r, q))
                scored.sort(key=lambda t: -t[0])
                used_r, used_q, pairs = set(), set(), []
                for s, rid, r, q in scored:
                    if rid in used_r or id(q) in used_q:
                        continue
                    used_r.add(rid)
                    used_q.add(id(q))
                    pairs.append((r, q))
            for r, q in pairs:
                res.have.append((q, r.have))
                pending.remove(q)
        res.missing_reads = pending

    @staticmethod
    def _tile_above(img, r: CountRead) -> np.ndarray | None:
        """The icon tile sitting on top of a count: found by its light-cyan frame, else estimated."""
        h = r.h
        # "1/8 ✗": the number plus its tick/cross is what's centred under the tile
        cx = int(r.cx + 0.8 * h)
        wx0, wx1 = max(0, int(cx - 4 * h)), min(img.shape[1], int(cx + 4 * h))
        wy0, wy1 = max(0, int(r.y - 7 * h)), int(r.y)
        win = img[wy0:wy1, wx0:wx1]
        if win.size:
            # find_tiles joins the frame's two glowing "L" pieces: one piece alone is a corner of the icon
            best = None
            for x, y, w, hh in find_tiles(win, min_side=int(2.2 * h)):
                if not (w < 7 * h and 0.8 < w / max(hh, 1) < 1.25):
                    continue
                if not (x < cx - wx0 < x + w):
                    continue
                gap = (wy1 - wy0) - (y + hh)
                if best is None or gap < best[0]:
                    best = (gap, x, y, w, hh)
            if best is not None:
                _, x, y, w, hh = best
                m = max(2, w // 20)  # just inside the frame
                return win[y + m:y + hh - m, x + m:x + w - m]
        side = int(round(h * 3.8))
        y1 = int(r.y - 0.35 * h)
        y0, x0 = y1 - side, cx - side // 2
        if y0 < 0 or x0 < 0 or x0 + side > img.shape[1]:
            return None
        return img[y0:y1, x0:x0 + side]
