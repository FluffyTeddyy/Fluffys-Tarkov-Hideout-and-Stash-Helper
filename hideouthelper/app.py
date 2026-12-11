"""Tarkov Hideout Helper: press the hotkey in the hideout, see everything you still need."""
from __future__ import annotations

import html
import json
import logging
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import mss
import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from . import data
from .data import CURRENCIES, HideoutDb, ItemReq, Station, format_count, format_money
from .quests import QuestStatus, quest_needs, reputation_text, statuses, with_hand_ins
from .state import Need, State, sell_advice

log = logging.getLogger(__name__)
CONFIG_PATH = data.ROOT / "config.json"
DEFAULT_CONFIG = {
    "hotkey": "F9",          # press in the hideout with an upgrade window open
    "mode": "pve",           # "pve" or "regular" (PvP) requirement data
    "always_on_top": False,
    "show_later_levels": False,
    "show_hidden": False,
    "shopping_filter": "all",  # "all" or "fir" (Found in Raid items only)
    "shopping_view": "list",   # "list" or "grid"
    "shopping_stations": [],   # station ids the shopping list is narrowed to (empty = all)
    "quest_view": "items",     # Quests tab: "items" (what to find) or "quests" (the quest list)
    "quest_show_locked": False,  # also list quests you can't take yet
    "quest_traders_open": False,  # show the trader loyalty level / Scav karma boxes
    "toast": True,          # small message over the game after each scan
    "sound": True,
}

# Tarkov-ish colours
BG, PANEL, PANEL2 = "#0b0c0c", "#141615", "#1b1d1c"
TEXT, MUTED, DIM = "#d6d3c2", "#8d8b80", "#5d5c55"
CYAN, RED, GREEN, GOLD = "#9fd8e3", "#e0483e", "#7fc97f", "#d9b45a"
FONT = "Bahnschrift"
KARMA_UNSET = -8.0  # the Scav karma box's lowest value, shown as "?" (karma goes from -7 to +6)

STYLE = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-family: '{FONT}'; font-size: 13px; }}
QTabWidget::pane {{ border: 1px solid #2a2c2a; }}
QTabBar::tab {{ background: {PANEL}; color: {MUTED}; padding: 7px 18px; border: 1px solid #2a2c2a;
               border-bottom: none; font-size: 14px; letter-spacing: 1px; }}
QTabBar::tab:selected {{ background: {PANEL2}; color: {TEXT}; }}
QScrollArea {{ border: none; }}
QComboBox {{ background: {PANEL2}; border: 1px solid #333; padding: 2px 6px; min-width: 86px; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; selection-background-color: #2d4a50; }}
QPushButton {{ background: {PANEL2}; border: 1px solid #3a3c3a; padding: 5px 12px; }}
QPushButton:hover {{ border-color: {CYAN}; }}
QPushButton#filter {{ padding: 6px 16px; color: {MUTED}; }}
QPushButton#filter:checked {{ background: #22383c; border-color: {CYAN}; color: {TEXT}; }}
QPushButton#stfilter {{ padding: 2px; min-width: 0; }}
QPushButton#stfilter:checked {{ background: #22383c; border-color: {CYAN}; }}
QPushButton#stfilter[maxed="true"] {{ background: transparent; border-color: #232523; }}
QPushButton#tick {{ padding: 0; font-size: 16px; color: {GREEN}; }}
QPushButton#chip {{ padding: 2px 8px; color: {MUTED}; font-size: 12px; }}
QSpinBox, QDoubleSpinBox {{ background: {PANEL2}; border: 1px solid #333; padding: 3px 4px; }}
QCheckBox {{ color: {MUTED}; spacing: 6px; }}
QPushButton:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {GOLD}; outline: none; }}
QCheckBox:focus {{ color: {GOLD}; }}
QToolTip {{ background: #222; color: {TEXT}; border: 1px solid #555; }}
QScrollBar:vertical {{ background: {BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: #333; min-height: 30px; }}
"""


def _version() -> str:
    try:
        return (data.ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except ValueError:
            pass
    else:
        save_config(DEFAULT_CONFIG)
    return cfg


def save_config(cfg: dict) -> None:
    data.write_atomic(CONFIG_PATH, json.dumps(cfg, indent=2))


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{int(seconds / 60)} min ago"
    if seconds < 2 * 86400:
        return f"{int(seconds / 3600)} h ago"
    return f"{int(seconds / 86400)} days ago"


def fmt_time(sec: int) -> str:
    h, m = divmod(int(sec) // 60, 60)
    return f"{h} h {m} min" if m else f"{h} h"


# ---------- pixmaps ----------
_pix_cache: dict[tuple[str, int], QPixmap] = {}


def _faded(pm: QPixmap, opacity: float) -> QPixmap:
    out = QPixmap(pm.size())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setOpacity(opacity)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


def pixmap(path: Path | None, size: int) -> QPixmap | None:
    if path is None:
        return None
    key = (str(path), size)
    if key not in _pix_cache:
        if not path.exists():
            return None
        img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if img is None:
            return None
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
        elif img.shape[2] == 3:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        img = np.ascontiguousarray(img)
        q = QImage(img.data, img.shape[1], img.shape[0], img.strides[0], QImage.Format_ARGB32).copy()
        _pix_cache[key] = QPixmap.fromImage(q).scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return _pix_cache[key]


# ---------- background workers ----------
class ScanWorker(QObject):
    """Grabs the screen and reads it, off the UI thread (OCR takes a moment)."""
    done = Signal(object, object)   # ScanResult, (left, top, width, height) of the screen read
    failed = Signal(str)

    def __init__(self, mode: str):
        super().__init__()
        self.mode = mode
        self.scanner = None

    def _ensure(self):
        if self.scanner is None:
            from .scanner import Scanner
            self.scanner = Scanner(HideoutDb(self.mode))

    @Slot()
    def scan_screen(self):
        try:
            from .winutil import foreground_window
            self._ensure()
            rect = foreground_window()
            with mss.mss() as sct:
                mons = sct.monitors[1:]
                mon = mons[0]
                if rect:
                    cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
                    for m in mons:
                        if m["left"] <= cx < m["left"] + m["width"] and m["top"] <= cy < m["top"] + m["height"]:
                            mon = m
                img = np.ascontiguousarray(np.asarray(sct.grab(mon))[:, :, :3])
            cv2.imwrite(str(data.DATA_DIR / "last_scan.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
            res = self.scanner.scan(img)
            self.done.emit(res, (mon["left"], mon["top"], mon["width"], mon["height"]))
        except Exception:
            log.exception("scan failed")
            self.failed.emit(traceback.format_exc(limit=3))

    @Slot(str)
    def scan_file(self, path: str):
        try:
            self._ensure()
            img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError(f"Can't open {path}")
            self.done.emit(self.scanner.scan(img), None)
        except Exception:
            log.exception("scan failed")
            self.failed.emit(traceback.format_exc(limit=3))


class IconFetcher(QObject):
    """Background downloads at start: quest unlock rules from the wiki, then item and station icons."""
    finished = Signal()
    got_new = Signal()         # at least one icon was downloaded (worth a redraw)
    quests_updated = Signal()  # newer quest unlock rules were saved: reload the quests

    def __init__(self, db: HideoutDb):
        super().__init__()
        self.db = db

    @Slot()
    def run(self):
        quests = list(self.db.quests.values())
        try:
            if data.refresh_quest_wiki([data.quest_wiki_title(q) for q in quests]):
                self.quests_updated.emit()
        except Exception:  # the quest list then just knows less about when quests unlock
            log.exception("quest wiki refresh failed")
        ids = {q.item_id for st in self.db.stations.values() for lv in st.levels for q in lv.items}
        ids |= {i for q in quests for h in q.hand_ins for i in h.items}
        ids = [i for i in ids if not data.icon_path(i).exists()]
        sts = [s for s in self.db.stations.values() if not data.station_icon_path(s).exists()]
        with ThreadPoolExecutor(8) as ex:
            got = [*ex.map(data.ensure_item_icon, ids), *ex.map(data.ensure_station_icon, sts)]
        if any(got):
            self.got_new.emit()
        self.finished.emit()


# ---------- widgets ----------
class WrapStrip(QWidget):
    """Holds a FlowLayout and grows to as many rows as it wraps onto (box layouts don't ask)."""

    def fit(self):
        if self.layout():
            h = self.layout().heightForWidth(max(1, self.width()))
            if h != self.minimumHeight():
                self.setMinimumHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()


class FlowLayout(QLayout):
    """Lays widgets out left to right and wraps onto the next line when out of room."""

    def __init__(self, spacing: int = 6):
        super().__init__()
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do_layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do_layout(self, rect, test):
        x, y, line_h = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line_h > 0:
                x = rect.x()
                y += line_h + self._sp
                line_h = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._sp
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


# What a search result shows for its price (SearchPanel._price_for): None = not asked, a data.Price,
# or one of these.
LOADING = object()   # the download is running
NO_PRICE = object()  # the prices are here, but tarkov.dev has none for this item
PRICE_RETRY_S = 120  # after a failed price download, don't try again sooner


class PriceError(str):
    """The price download failed; the text says why."""


def _set_content(area: QScrollArea, w: QWidget) -> None:
    """Replaces a scroll area's content, keeping where it was scrolled to."""
    bar = area.verticalScrollBar().value()
    area.setWidget(w)
    area.verticalScrollBar().setValue(bar)


def _hours_since(iso: str) -> float | None:
    """Hours since an ISO time like tarkov.dev's "2026-12-05T08:38:03.000Z" (None if unreadable)."""
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - t).total_seconds() / 3600
    except (ValueError, TypeError, AttributeError):
        return None


def short_count(item_id: str, n: int) -> str:
    """Money in few characters (1.98M, 620k) for tight spots; anything else as usual."""
    if item_id not in CURRENCIES or n < 1000:
        return format_count(item_id, n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".") + "M"
    if n < 10_000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return f"{n / 1000:.0f}k"


SCROLL_HINT = "<br><i>Scroll here to correct the count</i>"
WIKI_HINT = "<br><i>Click the picture to open its wiki page (where to find it)</i>"


class WikiIcon(QLabel):
    """An item picture that opens the item's page on the Tarkov wiki when clicked."""

    def __init__(self, db: HideoutDb, item_id: str):
        super().__init__()
        self.db, self.item_id = db, item_id
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            QDesktopServices.openUrl(QUrl(self.db.wiki_url(self.item_id)))
            e.accept()  # handled: a row underneath (To scan tab) must not react to it too
            return
        super().mousePressEvent(e)


class ItemTile(QFrame):
    """One requirement like in the game: icon, have/need, tick or cross. Scroll on it to correct
    the count by hand."""
    changed = Signal()

    def __init__(self, db: HideoutDb, state: State, req: ItemReq, extra_tip: str = "", size: int = 58,
                 compact: bool = False):
        super().__init__()
        self.db, self.state, self.req = db, state, req
        need, have, bound = req.count, state.have_of(req), state.have_bound(req)
        self.setFixedWidth(size + 26)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        icon = WikiIcon(db, req.item_id)
        icon.setFixedSize(size + 4, size + 4)
        icon.setAlignment(Qt.AlignCenter)
        ok = (have is not None and have >= need) or (have is None and bound is not None
                                                     and bound[0] == "min" and bound[1] >= need)
        short = (have is not None and have < need) or (have is None and bound is not None
                                                        and bound[0] == "max" and bound[1] < need)
        border = CYAN if ok else "#4f6c72"
        icon.setStyleSheet(f"background: #1d2a2c; border: 1px solid {border};")
        pm = pixmap(data.icon_path(req.item_id), size)
        if pm:
            icon.setPixmap(pm)
        else:
            icon.setText(db.short_name(req.item_id))
            icon.setWordWrap(True)
            icon.setStyleSheet(icon.styleSheet() + "font-size: 10px;")
        if req.fir:
            badge = QLabel("FIR", icon)
            badge.setStyleSheet(f"background: rgba(0,0,0,170); color: {GOLD}; font-size: 9px; "
                                "font-weight: bold; padding: 0 2px; border: none;")
            badge.adjustSize()
            badge.move(size + 4 - badge.width() - 2, 2)
        lay.addWidget(icon, 0, Qt.AlignHCenter)
        h = "?" if have is None else format_count(req.item_id, have)
        mark = f"<span style='color:{CYAN}'>✓</span>" if ok else (
            f"<span style='color:{RED}'>✗</span>" if short else "")
        money = req.item_id in CURRENCIES and not compact
        # millions don't fit under a tile written out in full: 1.2M
        fmt = short_count if compact or (req.item_id in CURRENCIES and need >= 1_000_000) else format_count
        h_short = "?" if have is None else fmt(req.item_id, have)
        if have is None and bound is not None:
            kind, n = bound
            h_short = f"≤{fmt(req.item_id, n)}" if kind == "max" else f"{fmt(req.item_id, n)}+"
            if kind == "max":
                extra_tip = (f"You have {n} in total; how many of them are Found in Raid isn't known yet "
                             "(the game shows that on a window that needs them Found in Raid)."
                             + (f"<br>{extra_tip}" if extra_tip else ""))
            else:
                extra_tip = (f"You have at least {n} (that many Found in Raid); the full count shows on a "
                             "window that takes any." + (f"<br>{extra_tip}" if extra_tip else ""))
        cnt = QLabel(f"{h_short}/{fmt(req.item_id, need)} {mark}")
        cnt.setAlignment(Qt.AlignCenter)
        cnt.setStyleSheet(f"color: {TEXT if have is not None else MUTED}; font-size: {10 if money else 13}px;")
        lay.addWidget(cnt)
        name = db.item_name(req.item_id)
        tip = f"<b>{name}</b>"
        if req.fir:
            tip += f"<br><span style='color:{GOLD}'>Must be Found in Raid</span>"
        tip += f"<br>You have: {h} (read {ago(state.have_age(req))})"
        if extra_tip:
            tip += f"<br>{extra_tip}"
        tip += WIKI_HINT + SCROLL_HINT
        self.setToolTip(tip)

    def wheelEvent(self, e):
        step = 5000 if self.req.item_id in CURRENCIES else 1
        if e.modifiers() & Qt.ShiftModifier:
            step *= 10
        dy = e.angleDelta().y()
        if not dy:  # sideways scrolling (tilt wheel, touchpad) isn't a count change
            e.ignore()
            return
        d = 1 if dy > 0 else -1
        cur = self.state.have_of(self.req) or 0
        self.state.set_have(self.req, max(0, cur + d * step))
        self.state.save()
        self.changed.emit()
        e.accept()


def _panel(w: QFrame, name: str, edge: str = "#262826", extra: str = "") -> None:
    """The dark framed panel every row and cell sits on; its children stay see-through."""
    w.setObjectName(name)
    w.setStyleSheet(f"#{name} {{ background: {PANEL}; border: 1px solid {edge}; }}{extra}"
                    f"#{name} * {{ background: transparent; }}")


def _label(text: str, color: str = TEXT, size: int = 13, bold: bool = False) -> QLabel:
    l = QLabel(text)
    l.setStyleSheet(f"color: {color}; font-size: {size}px; {'font-weight: bold;' if bold else ''} background: transparent;")
    return l


class StationRow(QFrame):
    changed = Signal()

    def __init__(self, db: HideoutDb, state: State, st: Station, highlight: bool = False):
        super().__init__()
        self.db, self.state, self.st = db, state, st
        cur = state.level_of(st)
        hidden = st.id in state.hidden
        _panel(self, "row", CYAN if highlight else "#262826")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 12, 8)
        lay.setSpacing(12)

        # left: station icon, name, level picker
        left = QWidget()
        left.setFixedWidth(250)
        ll = QGridLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setHorizontalSpacing(10)
        ll.setVerticalSpacing(2)
        ic = QLabel()
        ic.setFixedSize(48, 48)
        pm = pixmap(data.station_icon_path(st), 46)
        if pm:
            ic.setPixmap(pm)
        ll.addWidget(ic, 0, 0, 2, 1)
        ll.addWidget(_label(st.name, MUTED if hidden else TEXT, 17), 0, 1)
        self.combo = QComboBox()
        self.combo.addItem("Level ?", None)
        self.combo.addItem("Not built", 0)
        for n in range(1, st.max_level + 1):
            self.combo.addItem(f"Level {n}", n)
        self.combo.setCurrentIndex(self.combo.findData(cur) if cur is not None else 0)
        self.combo.setToolTip("Built level now. Scanning sets this for you.")
        self.combo.currentIndexChanged.connect(self._level_changed)
        ll.addWidget(self.combo, 1, 1, Qt.AlignLeft)
        if st.id in state.upgrading:
            busy = _label(f"⬆ UPGRADING TO LEVEL {cur}", GOLD, 11, True)
            busy.setToolTip("Being built now: its items are handed in, so it counts as this level.\n"
                            "Changing the level by hand clears this.")
            ll.addWidget(busy, 2, 1)
        lay.addWidget(left)

        # middle: requirements for the next level
        mid = QVBoxLayout()
        mid.setSpacing(4)
        status = ""
        if cur is None:
            mid.addWidget(_label("Level unknown: open its upgrade window in game and press the hotkey, "
                                 "or pick the level.", DIM, 12))
        elif cur >= st.max_level:
            mid.addWidget(_label("Fully upgraded", GREEN, 14))
            status = f"<span style='color:{GREEN}'>MAX</span>"
        else:
            nxt = st.level(cur + 1)
            head = _label(f"LEVEL {cur + 1:02d} REQUIREMENTS"
                          + (f"  ·  {fmt_time(nxt.construction_time)}" if nxt.construction_time else ""),
                          MUTED, 11)
            head.setStyleSheet(head.styleSheet() + "letter-spacing: 1px;")
            mid.addWidget(head)
            tiles = FlowLayout(6)
            done = 0
            unknown = 0
            for q in nxt.items:
                have = state.have_of(q)
                if have is None:
                    unknown += 1
                elif have >= q.count:
                    done += 1
                t = ItemTile(db, state, q)
                t.changed.connect(self.changed)
                tiles.addWidget(t)
            holder = QWidget()
            holder.setLayout(tiles)
            holder.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            mid.addWidget(holder)
            pre = self._prereqs(nxt)
            if pre:
                mid.addWidget(pre)
            n = len(nxt.items)
            if unknown == n:
                status = f"<span style='color:{MUTED}'>{n} items<br>not scanned</span>"
            elif done == n:
                status = f"<span style='color:{GREEN}'>All items<br>ready ✓</span>"
            else:
                status = f"<span style='color:{TEXT}'>{done}/{n}</span><br><span style='color:{MUTED}'>items ready</span>"
        lay.addLayout(mid, 1)
        st_lbl = QLabel(status)
        st_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        st_lbl.setStyleSheet("font-size: 14px;")
        st_lbl.setFixedWidth(90)
        lay.addWidget(st_lbl)

    def _prereqs(self, lv) -> QLabel | None:
        parts = []
        for sid, n in lv.stations:
            other = self.db.stations.get(sid)
            if other is None:
                continue
            have = self.state.level_of(other)
            col = GREEN if have is not None and have >= n else (RED if have is not None else MUTED)
            parts.append(f"<span style='color:{col}'>{other.name} {n}</span>")
        for name, n in lv.traders:
            parts.append(f"<span style='color:{MUTED}'>{name} LL{n}</span>")
        for name, n in lv.skills:
            parts.append(f"<span style='color:{MUTED}'>{name} {n}</span>")
        if not parts:
            return None
        l = QLabel(f"<span style='color:{DIM}'>Also needs:</span> " + " · ".join(parts))
        l.setStyleSheet("font-size: 12px;")
        return l

    def _level_changed(self):
        self.state.set_level(self.st, self.combo.currentData())
        self.state.set_upgrading(self.st, False)
        self.state.save()
        QTimer.singleShot(0, self.changed.emit)

    def contextMenuEvent(self, e):
        m = QMenu(self)
        if self.st.id in self.state.hidden:
            a = m.addAction("Track this station again")
            a.triggered.connect(lambda: self._hide(False))
        else:
            a = m.addAction("Hide this station (leave it out of the shopping list)")
            a.triggered.connect(lambda: self._hide(True))
        m.exec(e.globalPos())

    def _hide(self, on: bool):
        (self.state.hidden.add if on else self.state.hidden.discard)(self.st.id)
        self.state.save()
        self.changed.emit()


class ShoppingRow(QFrame):
    changed = Signal()

    def __init__(self, db: HideoutDb, state: State, need: Need, uses: str | None = None):
        """uses: what needs it (HTML); by default the stations and levels in need.uses."""
        super().__init__()
        _panel(self, "srow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 14, 6)
        lay.setSpacing(12)
        tile = ItemTile(db, state, need.req, size=46)
        tile.changed.connect(self.changed)
        lay.addWidget(tile)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = db.item_name(need.item_id)
        if need.fir:
            name += f"  <span style='color:{GOLD}; font-size: 11px;'>FOUND IN RAID</span>"
        nl = QLabel(name)
        nl.setStyleSheet("font-size: 15px;")
        text.addWidget(nl)
        if uses is None:
            uses = " · ".join(f"{st.name} {lvl} <span style='color:{DIM}'>×{format_count(need.item_id, c)}</span>"
                              for st, lvl, c in need.uses)
        ul = QLabel(f"<span style='color:{MUTED}'>{uses}</span>")
        ul.setStyleSheet("font-size: 12px;")
        ul.setWordWrap(True)
        text.addWidget(ul)
        lay.addLayout(text, 1)
        fc = lambda n: format_count(need.item_id, n)  # noqa: E731
        rng = need.missing_range
        if need.missing == 0:
            big, small, col = "✓", "you have enough", GREEN
        elif need.missing is not None and need.have is not None:
            big, small, col = fc(need.missing), f"more to find ({fc(need.have)} of {fc(need.total)})", RED
        elif need.missing is not None:  # you have none of them at all
            big, small, col = fc(need.missing), "more to find (you have none)", RED
        elif rng and need.bound[0] == "max":
            big, col = (f"{fc(rng[0])}+", RED) if rng[0] else ("?", MUTED)
            small = f"more to find (you have {fc(need.bound[1])}, not sure how many are FIR)"
        elif rng:
            big, small, col = f"≤{fc(rng[1])}", f"more to find (you have {fc(need.bound[1])}+)", RED
        else:
            big, small, col = fc(need.total), "needed · stash not scanned", MUTED
        right = QVBoxLayout()
        right.setSpacing(0)
        bl = _label(big, col, 24, True)
        bl.setAlignment(Qt.AlignRight)
        right.addWidget(bl)
        sl = _label(small, MUTED, 11)
        sl.setAlignment(Qt.AlignRight)
        right.addWidget(sl)
        w = QWidget()
        w.setLayout(right)
        w.setFixedWidth(210)
        lay.addWidget(w)


class ShoppingCell(QFrame):
    """The compact (grid) version of a shopping-list row: icon, have/need, short name, how many more."""
    changed = Signal()
    WIDTH = 104

    def __init__(self, db: HideoutDb, state: State, need: Need, uses: str | None = None):
        """uses: what needs it (HTML lines); by default the stations and levels in need.uses."""
        super().__init__()
        _panel(self, "scell")
        self.setFixedWidth(self.WIDTH)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(2)
        if uses is None:
            uses = "<br>".join(f"{st.name} {lvl} ×{format_count(need.item_id, c)}" for st, lvl, c in need.uses)
        tile = ItemTile(db, state, need.req, extra_tip=f"<br>Needed for:<br>{uses}", size=50, compact=True)
        tile.changed.connect(self.changed)
        lay.addWidget(tile, 0, Qt.AlignHCenter)
        # the full name also shows over the short name and "more" text (scrolling only works on the icon)
        self.setToolTip(tile.toolTip().replace(SCROLL_HINT, ""))
        name = QLabel()
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet(f"color: {TEXT}; font-size: 12px;")
        name.setText(name.fontMetrics().elidedText(db.short_name(need.item_id), Qt.ElideRight, self.WIDTH - 10))
        lay.addWidget(name)
        rng = need.missing_range
        if need.missing == 0:
            txt, col = "✓ enough", GREEN
        elif need.missing is not None:
            txt, col = f"{short_count(need.item_id, need.missing)} more", RED
        elif rng and need.bound[0] == "max" and rng[0]:
            txt, col = f"{short_count(need.item_id, rng[0])}+ more", RED
        elif rng and need.bound[0] == "min":
            txt, col = f"≤{short_count(need.item_id, rng[1])} more", RED
        elif rng:
            txt, col = "FIR count?", MUTED
        else:
            txt, col = "not scanned", DIM
        more = _label(txt, col, 12, col == RED)
        more.setAlignment(Qt.AlignCenter)
        lay.addWidget(more)


def _link(href: str, text: str, color: str) -> str:
    return f"<a href='{html.escape(href)}' style='color:{color}; text-decoration:none'>{html.escape(text)}</a>"


class QuestRow(QFrame):
    """A quest that takes Found-in-Raid items: name (opens its wiki page), trader, level, why it's
    still locked, and the items it takes. The tick marks it done."""
    changed = Signal()
    toggled = Signal(str, bool)  # quest name, done

    def __init__(self, db: HideoutDb, state: State, s: QuestStatus):
        super().__init__()
        q = s.quest
        locked, done = s.status == "locked", s.status == "done"
        _panel(self, "qrow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 12, 6)
        lay.setSpacing(10)
        tick = QPushButton("✓" if done else "")
        tick.setObjectName("tick")
        tick.setFixedSize(28, 28)
        tick.setCursor(Qt.PointingHandCursor)
        tick.setToolTip("Done: click to count it as not done again" if done else
                        "Click once you've handed it in: its items stop counting and the quests after it unlock")
        tick.clicked.connect(lambda: self.toggled.emit(q.name, not done))
        lay.addWidget(tick, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(2)
        tags = ""
        if q.kappa:
            tags += f"  <span style='color:{GOLD}; font-size: 11px;'>KAPPA</span>"
        if q.faction != "Any":
            tags += f"  <span style='color:{CYAN}; font-size: 11px;'>{q.faction} ONLY</span>"
        if q.story:
            tags += f"  <span style='color:{CYAN}; font-size: 11px;'>STORY</span>"
        name = QLabel(_link("wiki", q.name, MUTED if locked else TEXT) + tags)
        name.setStyleSheet("font-size: 15px;")
        name.setWordWrap(True)
        if q.wiki:
            name.setToolTip("Open its page on the Tarkov wiki")
            name.linkActivated.connect(lambda _: QDesktopServices.openUrl(QUrl(q.wiki)))
        text.addWidget(name)
        info = [q.trader] if q.trader else []
        if q.level:
            info.append(f"level {q.level}+")
        if info:
            text.addWidget(_label(" · ".join(info), MUTED, 12))
        if locked:
            names: list[str] = []

            def links(ns: list[str], sep: str) -> str:
                out = []
                for n in ns:
                    names.append(n)
                    out.append(_link(str(len(names) - 1), n, CYAN))
                return sep.join(out)
            parts = []
            if s.after:
                parts.append("finish " + links(s.after, ", "))
            if s.after_any:
                parts.append("finish one of " + links(s.after_any, " / "))
            if s.trader_short:
                parts.append(f"finish {s.trader_short} more {html.escape(q.trader)} "
                             f"quest{'s' if s.trader_short > 1 else ''}")
            parts += [f"reach {html.escape(t)} loyalty level {ll}" for t, ll in s.trader_low]
            parts += [html.escape(reputation_text(*r)) for r in s.rep_short]
            if s.level_short:
                parts.append(f"reach level {s.need_level}")
            why = QLabel(f"<span style='color:{MUTED}'>🔒 Locked: " + "; ".join(parts) + "</span>")
            why.setStyleSheet("font-size: 12px;")
            why.setWordWrap(True)
            if names:
                why.setToolTip("Click a quest name once you've done it")
                why.linkActivated.connect(lambda href: self.toggled.emit(names[int(href)], True))
            text.addWidget(why)
        if not done:
            notes = []
            if q.story:
                notes.append("Unlocks in a story chapter, which the app can't see: always shown")
            if q.edition:
                notes.append(f"Only for owners of the {q.edition} edition")
            notes += [f"Needs {reputation_text(*r)}: enter yours under TRADERS to check it" for r in s.unchecked]
            if q.other_reqs:
                notes.append("Also has conditions the app can't check (see its wiki page)")
            for n in notes:
                note = _label(n, DIM, 11)
                note.setWordWrap(True)
                text.addWidget(note)
        text.addStretch(1)
        left = QWidget()
        left.setLayout(text)
        left.setFixedWidth(330)
        lay.addWidget(left)

        tiles = FlowLayout(6)
        for h in q.hand_ins:
            if len(h.items) == 1:
                t = ItemTile(db, state, ItemReq(h.items[0], h.count, True), size=40, compact=True)
                t.changed.connect(self.changed)
                tiles.addWidget(t)
                continue
            box = QFrame()
            box.setObjectName("anyof")
            box.setStyleSheet("#anyof { border: 1px dashed #3a3c3a; }")
            g = QGridLayout(box)
            g.setContentsMargins(4, 2, 4, 4)
            g.setSpacing(4)
            g.addWidget(_label(f"ANY ONE OF THESE ×{h.count}", DIM, 10), 0, 0, 1, 5)
            for i, iid in enumerate(h.items):
                t = ItemTile(db, state, ItemReq(iid, h.count, True),
                             extra_tip=f"Hand in {h.count} of any one of these {len(h.items)} items", size=40,
                             compact=True)
                t.changed.connect(self.changed)
                g.addWidget(t, 1 + i // 5, i % 5)
            tiles.addWidget(box)
        holder = QWidget()
        holder.setLayout(tiles)
        holder.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        right = QVBoxLayout()
        right.addWidget(holder)
        right.addStretch(1)
        lay.addLayout(right, 1)


class ScanStopRow(QFrame):
    """One upgrade window to open and press the hotkey on, with the unknown counts it will fill in.
    Click to see that station on the Stations tab."""
    changed = Signal()
    clicked = Signal(str)

    def __init__(self, db: HideoutDb, state: State, stop, number: int, hotkey: str, waiting: bool = False):
        super().__init__()
        self.sid = stop.station.id
        _panel(self, "stop", extra="#stop:hover { border-color: #4f6c72; }")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to see this station on the Stations tab")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 12, 8)
        lay.setSpacing(12)
        num = _label("⏳" if waiting else str(number), GOLD if waiting else CYAN, 20 if waiting else 22, True)
        num.setFixedWidth(26)
        num.setAlignment(Qt.AlignCenter)
        lay.addWidget(num)
        ic = QLabel()
        ic.setFixedSize(44, 44)
        pm = pixmap(data.station_icon_path(stop.station), 42)
        if pm:
            ic.setPixmap(pm)
        lay.addWidget(ic)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(_label(stop.station.name, TEXT, 17))
        lvl = state.level_of(stop.station) or 0
        what = "construction window" if lvl == 0 else f"level {stop.level} window"
        how = _label(f"Open the {what}, press <b style='color:{CYAN}'>{hotkey}</b>", MUTED, 12)
        if waiting:
            how = _label(f"<span style='color:{GOLD}'>When done upgrading to level {lvl}:</span> "
                         f"open the level {stop.level} window, press <b style='color:{CYAN}'>{hotkey}</b>", MUTED, 12)
        how.setWordWrap(True)
        text.addWidget(how)
        tw = QWidget()
        tw.setLayout(text)
        tw.setFixedWidth(260)
        lay.addWidget(tw)
        holder = QWidget()
        tiles = FlowLayout(6)
        holder.setLayout(tiles)
        for n in stop.items:
            t = ItemTile(db, state, n.req, size=40, compact=True,
                         extra_tip="" if n in stop.new else "Also shown by a station above")
            t.changed.connect(self.changed)
            tiles.addWidget(t)
        lay.addWidget(holder, 1)
        cnt = _label(f"{len(stop.items)} unknown", MUTED, 12)
        cnt.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        cnt.setFixedWidth(80)
        lay.addWidget(cnt)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.sid)
        super().mousePressEvent(e)


class SearchResultRow(QFrame):
    """One search hit: is it still needed for the hideout, and how many can you sell?"""

    def __init__(self, db: HideoutDb, state: State, item_id: str, on_quest_toggle=None,
                 price=None, on_price=None):
        super().__init__()
        _panel(self, "hit")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 12, 5)
        lay.setSpacing(12)
        ic = WikiIcon(db, item_id)
        ic.setToolTip("Click to open its wiki page (where to find it)")
        ic.setFixedSize(42, 42)
        ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("background: #1d2a2c; border: 1px solid #4f6c72;")
        pm = pixmap(data.icon_path(item_id), 38)
        if pm:
            ic.setPixmap(pm)
        lay.addWidget(ic)

        a = sell_advice(state, db, item_id)
        fc = lambda n: format_count(item_id, n)  # noqa: E731
        fir_note = f" ({fc(a.needed_fir)} of them Found in Raid)" if a.needed_fir else ""
        if a.needed == 0 and not a.maybe:
            verdict, col = "✓ None needed for hideout", GREEN
        elif a.needed == 0:
            names = ", ".join(sorted({u.station.name for u in a.maybe}))
            verdict, col = f"Probably none needed for hideout: only {names} might need it (level not known yet)", GOLD
        elif a.spare is None:
            known = f"you have at least {fc(a.have_fir)} (Found in Raid)" if a.have_fir is not None \
                else "your count isn't scanned yet"
            verdict, col = f"Keep: upgrades still need {fc(a.needed)}{fir_note}; {known}", TEXT
        elif a.spare > 0:
            keep = f", keep {fc(a.needed_fir)} Found in Raid ones" if a.needed_fir else ""
            verdict, col = (f"✓ You can sell {fc(a.spare)}: you have {fc(a.have)}, upgrades need "
                            f"{fc(a.needed)}{keep}"), GREEN
        else:
            verdict, col = (f"✗ Keep them all: you have {fc(a.have)}, upgrades need {fc(a.needed)}{fir_note}"), RED

        text = QVBoxLayout()
        text.setSpacing(1)
        short = db.short_name(item_id)
        name = db.item_name(item_id)
        title = name + (f"  <span style='color:{DIM}'>{short}</span>" if short and short != name else "")
        text.addWidget(_label(title, TEXT, 14))
        v = _label(verdict, col, 13, col in (GREEN, RED))
        v.setWordWrap(True)
        text.addWidget(v)
        if a.uses:
            parts = []
            for u in a.uses:
                fir = f" <span style='color:{GOLD}'>FIR</span>" if u.fir else ""
                when = {"next": "", "later": f" <span style='color:{DIM}'>(later)</span>",
                        "unknown": f" <span style='color:{DIM}'>(if not built yet)</span>"}[u.when]
                parts.append(f"{u.station.name} {u.level} ×{fc(u.count)}{fir}{when}")
            ul = _label(" · ".join(parts), MUTED, 12)
            ul.setWordWrap(True)
            text.addWidget(ul)
        ql = self._quest_line(a, fc, on_quest_toggle)
        if ql:
            text.addWidget(ql)
        pl = self._price_line(price)
        if pl:
            text.addWidget(pl)
        lay.addLayout(text, 1)
        if on_price and item_id not in CURRENCIES:
            asked = price is not None
            btn = QPushButton("↻ PRICE" if asked else "₽ FLEA PRICE")
            btn.setObjectName("filter")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip("Check the price again" if asked else
                           "Check what it sells for on the flea market and to traders (prices from tarkov.dev)")
            btn.setEnabled(price is not LOADING)
            btn.clicked.connect(lambda: on_price(item_id))
            lay.addWidget(btn, 0, Qt.AlignTop)

    @staticmethod
    def _price_line(price) -> QLabel | None:
        """The flea market and best trader price, once asked for."""
        if price is None:
            return None
        if price is LOADING:
            return _label("Checking the flea market…", MUTED, 12)
        if price is NO_PRICE:
            return _label("tarkov.dev has no flea or trader price for this item.", MUTED, 12)
        if isinstance(price, PriceError):
            return _label(f"Couldn't get prices: {html.escape(price)}", RED, 12)
        rub = lambda n: format_money(data.ROUBLES, n)  # noqa: E731
        trader = (f"<b>{html.escape(price.trader)}</b> pays {rub(price.trader_price)}" if price.trader
                  else "no trader buys it")
        if price.avg24h is None and price.lowest is None:
            body = f"Can't be sold on the flea market · {trader}"
        else:
            parts = []
            if price.avg24h:
                parts.append(f"24 h average <b>{rub(price.avg24h)}</b>")
            if price.lowest:
                parts.append(f"cheapest now {rub(price.lowest)}")
            parts.append(f"{price.offers} offers")
            per = price.avg24h or price.lowest
            if price.slots > 1 and per:
                parts.append(f"≈{short_count(data.ROUBLES, per // price.slots)}\u00a0₽ per slot")
            parts.append(trader)
            age = _hours_since(price.scanned)
            if age is not None and age >= 2:
                parts.append(f"<span style='color:{MUTED}'>last seen {age:.0f} h ago</span>")
            body = "Flea: " + " · ".join(parts)
        lbl = _label(body, GOLD, 12)
        lbl.setWordWrap(True)
        tip = []
        if price.low24h and price.high24h:
            tip.append(f"Last 24 h: {rub(price.low24h)} to {rub(price.high24h)}")
        if price.min_level:
            tip.append(f"The flea market sells this from player level {html.escape(str(price.min_level))}")
        if price.scanned:
            tip.append(f"tarkov.dev last checked the flea at {html.escape(price.scanned[:16].replace('T', ' '))} UTC")
        tip.append("Flea prices are what buyers pay; selling there costs a fee on top.")
        lbl.setToolTip("<br>".join(tip))
        return lbl

    @staticmethod
    def _quest_line(a, fc, on_toggle) -> QLabel | None:
        """Quests that take it Found in Raid. Click a quest to mark it done (or not done again)."""
        if not a.quests and not a.done_quests:
            return None
        links = []

        def link(i, body, color=RED):
            return f"<a href='{i}' style='color:{color}; text-decoration:none'>{body}</a>"

        for i, q in enumerate(a.quests):
            have = f"{fc(a.have_fir)}/" if a.have_fir is not None and q.kinds == 1 else ""
            extra = []
            if q.trader:
                extra.append(q.trader)
            if q.faction != "Any":
                extra.append(f"{q.faction} only")
            if q.kinds > 1:
                extra.append(f"any of {q.kinds} items")
            tail = f" <span style='color:{DIM}'>({', '.join(extra)})</span>" if extra else ""
            links.append(link(i, f"{have}{fc(q.count)} for <b>{html.escape(q.name)}</b>{tail}"))
        done = [link(len(a.quests) + i, f"<s>{html.escape(q.name)}</s>", DIM) for i, q in enumerate(a.done_quests)]
        parts = []
        if links:
            parts.append(f"<span style='color:{RED}'><b>✗ Needed Found in Raid for quests:</b> "
                         + " · ".join(links) + "</span>")
        if done:
            parts.append(f"<span style='color:{DIM}'>Done: " + " · ".join(done) + "</span>")
        lbl = _label("<br>".join(parts), TEXT, 12)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.RichText)
        lbl.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        lbl.setToolTip("Click a quest once you've handed it in, so it stops counting (click again to undo).")
        allq = list(a.quests) + list(a.done_quests)
        if on_toggle:
            lbl.linkActivated.connect(lambda href: on_toggle(allq[int(href)].name, int(href) < len(a.quests)))
        return lbl


class SearchPanel(QWidget):
    """A search box for any item in the game, with "can I sell it?" answers under it."""
    _icons_ready = Signal()
    _prices_ready = Signal(object)
    quests_changed = Signal()  # a quest was ticked done (or not done) here

    def __init__(self, db: HideoutDb, state: State):
        super().__init__()
        self.db, self.state = db, state
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.box = QLineEdit()
        self.box.setPlaceholderText("🔍  Search any item: do I still need it, or can I sell it?   "
                                    "(hideout upgrades and Found-in-Raid quest hand-ins)")
        self.box.setClearButtonEnabled(True)
        self.box.setStyleSheet(f"QLineEdit {{ background: {PANEL2}; border: 1px solid #3a3c3a; padding: 6px 10px; "
                               f"font-size: 14px; }} QLineEdit:focus {{ border-color: {CYAN}; }}")
        lay.addWidget(self.box)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setMaximumHeight(330)
        self.area.hide()
        lay.addWidget(self.area)
        self.timer = QTimer(self, singleShot=True, interval=150, timeout=self._new_search)
        self.box.textChanged.connect(lambda _: self.timer.start())
        self._icons_ready.connect(self.refresh)
        self._fetching: set[str] = set()
        # flea prices: downloaded on the first click (data.load_prices keeps a copy for a while)
        self._prices: dict | None = None
        self._asked: set[str] = set()  # items whose price is shown
        self._price_error: PriceError | None = None
        self._price_thread: threading.Thread | None = None
        self._failed_at = 0.0
        self._prices_ready.connect(self._got_prices)

    def _ask_price(self, item_id: str):
        self._asked.add(item_id)
        age = data.prices_age(self.db.mode)
        stale = self._prices is None or age is None or age > data.PRICE_MAX_AGE
        busy = self._price_thread is not None and self._price_thread.is_alive()
        if stale and not busy and time.time() - self._failed_at > PRICE_RETRY_S:
            self._price_error = None
            self._price_thread = threading.Thread(target=self._fetch_prices, daemon=True)
            self._price_thread.start()
        self.refresh()

    def _fetch_prices(self):  # in a thread
        try:
            self._prices_ready.emit(data.load_prices(self.db.mode, self.db.trader_names))
        except Exception as e:  # offline with no saved copy
            self._prices_ready.emit(PriceError(str(e) or type(e).__name__))

    def _got_prices(self, result):
        if isinstance(result, PriceError):
            self._price_error, self._failed_at = result, time.time()
        else:
            self._prices, self._price_error = result, None
        self.refresh()

    def _price_for(self, item_id: str):
        if item_id not in self._asked:
            return None
        if self._prices is not None:  # also while newer ones download
            return self._prices.get(item_id) or NO_PRICE
        if self._price_thread is not None and self._price_thread.is_alive():
            return LOADING
        return self._price_error or LOADING

    def _toggle_quest(self, name: str, done: bool):
        self.state.set_quest_done(name, done)
        self.state.save()
        self.refresh()
        self.quests_changed.emit()

    def _new_search(self):
        self.refresh()
        self.area.verticalScrollBar().setValue(0)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.box.clear()
        super().keyPressEvent(e)

    def refresh(self):
        ids = self.db.search(self.box.text())
        if not self.box.text().strip():
            self.area.hide()
            return
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(4)
        if not ids:
            lay.addWidget(_label("No item with that name.", MUTED, 13))
        for iid in ids:
            lay.addWidget(SearchResultRow(self.db, self.state, iid, self._toggle_quest,
                                          self._price_for(iid), self._ask_price))
        lay.addStretch(1)
        _set_content(self.area, w)
        self.area.show()
        missing = [i for i in ids if not data.icon_path(i).exists() and i not in self._fetching]
        if missing:  # icons of items the hideout never uses aren't downloaded yet
            self._fetching.update(missing)

            def fetch():
                for i in missing:
                    data.ensure_item_icon(i)
                self._icons_ready.emit()
            threading.Thread(target=fetch, daemon=True).start()


class Toast(QWidget):
    """A short message over the game (needs the game in borderless/windowed mode to show)."""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel()
        self.label.setStyleSheet(f"background: rgba(12,13,13,225); color: {TEXT}; border: 1px solid {CYAN}; "
                                 f"padding: 10px 16px; font-family: '{FONT}'; font-size: 15px;")
        lay.addWidget(self.label)
        self.timer = QTimer(self, singleShot=True, timeout=self.hide)

    def show_message(self, html: str, screen_rect, ms: int = 4500):
        self.label.setText(html)
        self.adjustSize()
        if screen_rect:
            l, t, w, _ = screen_rect
            scr = QApplication.screenAt(QPoint(l + w // 2, t + 10)) or QApplication.primaryScreen()
            g = scr.geometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + int(g.height() * 0.08))
        self.show()
        self.raise_()
        self.timer.start(ms)


# ---------- main window ----------
class MainWindow(QMainWindow):
    request_scan = Signal()
    request_file_scan = Signal(str)

    def __init__(self, cfg: dict, db: HideoutDb, state: State):
        super().__init__()
        self.cfg, self.db, self.state = cfg, db, state
        self.highlight: str | None = None
        self._scroll_to_highlight = False  # once, on the next rebuild (not every time it redraws)
        # Rows ask for a redraw through this: wheel notches that queue up during one become a single
        # redraw, and the widget that asked isn't deleted while its own event is still running.
        self._rebuild_soon = QTimer(self, singleShot=True, interval=0, timeout=self.rebuild)
        self.setWindowTitle(f"Fluffy's Tarkov Hideout & Stash Helper {_version()}".strip())
        self.resize(1120, 860)
        # Qt shows tooltips only in the active window by default; players hover this one while the game has focus
        self.setAttribute(Qt.WA_AlwaysShowToolTips)
        if cfg.get("always_on_top"):
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        top = QHBoxLayout()
        title = _label("HIDEOUT HELPER", TEXT, 22)
        title.setStyleSheet(title.styleSheet() + "letter-spacing: 2px;")
        top.addWidget(title)
        top.addSpacing(16)
        self.status = _label("", MUTED, 13)
        self.status.setWordWrap(True)
        top.addWidget(self.status, 1)
        self.show_hidden = QCheckBox("Show hidden")
        self.show_hidden.setChecked(bool(cfg.get("show_hidden")))
        self.show_hidden.toggled.connect(lambda v: self._set_cfg("show_hidden", v))
        top.addWidget(self.show_hidden)
        self.ontop = QCheckBox("Always on top")
        self.ontop.setChecked(bool(cfg.get("always_on_top")))
        self.ontop.toggled.connect(self._toggle_top)
        top.addWidget(self.ontop)
        btn = QPushButton("Scan a screenshot…")
        btn.setToolTip("Read a saved screenshot of an upgrade window instead of the live screen")
        btn.clicked.connect(self._pick_file)
        top.addWidget(btn)
        root.addLayout(top)
        self.search = SearchPanel(db, state)
        root.addWidget(self.search)

        self.tabs = QTabWidget()
        self.station_area = QScrollArea()
        self.station_area.setWidgetResizable(True)
        self.station_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.shop_area = QScrollArea()
        self.shop_area.setWidgetResizable(True)
        self.shop_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        shop_tab = QWidget()
        st_lay = QVBoxLayout(shop_tab)
        st_lay.setContentsMargins(6, 8, 0, 0)
        st_lay.setSpacing(4)
        bar = QHBoxLayout()
        bar.setSpacing(0)
        # (the texts with their counts are set in rebuild)
        self.filter_buttons = self._choice_buttons(bar, "shopping_filter", (
            ("all", "", "Every item still needed"),
            ("fir", "", "Only items that must be Found in Raid (FIR)")))
        bar.addSpacing(14)
        self.later = QPushButton("+ LATER UPGRADES")
        self.later.setObjectName("filter")
        self.later.setCheckable(True)
        self.later.setCursor(Qt.PointingHandCursor)
        self.later.setToolTip("Off: only each station's next level.\n"
                              "On: every upgrade you haven't built yet, up to max level.")
        self.later.setChecked(bool(cfg.get("show_later_levels")))
        self.later.toggled.connect(lambda v: self._set_cfg("show_later_levels", v))
        bar.addWidget(self.later)
        bar.addSpacing(14)
        # one toggle per station: narrow the list to the ones you're close to finishing
        self.st_filter = WrapStrip()
        self.st_flow = FlowLayout(3)
        self.st_filter.setLayout(self.st_flow)
        bar.addWidget(self.st_filter, 1)
        bar.addSpacing(14)
        self.view_buttons = self._choice_buttons(bar, "shopping_view", (
            ("list", "☰ LIST", "One row per item with the stations that need it"),
            ("grid", "▦ GRID", "Compact tiles, many per row")))
        bar.addSpacing(8)
        for i in range(bar.count()):  # the station strip may wrap: keep the buttons at the top
            if bar.itemAt(i).widget():
                bar.setAlignment(bar.itemAt(i).widget(), Qt.AlignTop)
        st_lay.addLayout(bar)
        st_lay.addWidget(self.shop_area, 1)
        self.scan_area = QScrollArea()
        self.scan_area.setWidgetResizable(True)
        self.scan_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tabs.addTab(self.station_area, "STATIONS")
        self.tabs.addTab(shop_tab, "SHOPPING LIST")
        self.tabs.addTab(self.scan_area, "TO SCAN")
        self.tabs.addTab(self._make_quest_tab(), "QUESTS")
        self._quests_dirty = True  # the quest tab is only built while it's showing
        self.tabs.currentChanged.connect(lambda _: self._quests_dirty and self._build_quest_tab())
        self.search.quests_changed.connect(self._rebuild_soon.start)
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self.toast = Toast()
        self.set_idle_status()
        self.rebuild()

    def _choice_buttons(self, bar: QHBoxLayout, cfg_key: str, options) -> dict[str, QPushButton]:
        """One-of-a-kind toggle buttons for a config setting; options are (value, text, tooltip)."""
        group = QButtonGroup(self)
        buttons = {}
        for key, text, tip in options:
            b = QPushButton(text)
            b.setObjectName("filter")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            group.addButton(b)
            buttons[key] = b
            bar.addWidget(b)
            b.clicked.connect(lambda _=False, k=key: self._set_cfg(cfg_key, k))
        return buttons

    def _set_cfg(self, k, v):
        self.cfg[k] = v
        save_config(self.cfg)
        self.rebuild()

    def _toggle_top(self, v):
        self.cfg["always_on_top"] = v
        save_config(self.cfg)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, v)
        self.show()

    def _pick_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Screenshot of an upgrade window", "",
                                           "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if p:
            self.status.setText("Reading screenshot…")
            self.request_file_scan.emit(p)

    def set_idle_status(self, extra: str = ""):
        hk = self.cfg.get("hotkey")
        how = f"press <b style='color:{CYAN}'>{hk}</b>" if hk else "take a screenshot and use <b>Scan a screenshot…</b>"
        msg = (f"In the hideout, open a station's upgrade window and {how}. "
               "The station bar at the bottom is read too.")
        self.status.setText(msg + (f"<br>{extra}" if extra else ""))

    # ----- shopping list station filter -----
    def _shop_stations(self) -> set[str] | None:
        """The stations the shopping list is narrowed to, or None for all of them."""
        sel = {sid for sid in self.cfg.get("shopping_stations") or [] if sid in self.db.stations}
        sel = {sid for sid in sel if not self._maxed(self.db.stations[sid]) and sid not in self.state.hidden}
        return sel or None

    def _maxed(self, st: Station) -> bool:
        cur = self.state.level_of(st)
        return cur is not None and cur >= st.max_level

    def _toggle_shop_station(self, sid: str | None):
        sel = self._shop_stations() or set()
        if sid is None:
            sel = set()
        else:
            sel ^= {sid}
        self._set_cfg("shopping_stations", sorted(sel))

    def _build_station_filter(self, sel: set[str] | None):
        flow = self.st_flow
        while (old := flow.takeAt(0)) is not None:
            if old.widget():
                old.widget().hide()
                old.widget().deleteLater()
        allb = QPushButton("ALL")
        allb.setObjectName("filter")
        allb.setCheckable(True)
        allb.setChecked(sel is None)
        allb.setFixedHeight(32)
        allb.setStyleSheet("padding: 0 10px;")
        allb.setCursor(Qt.PointingHandCursor)
        allb.setToolTip("Show what every station needs")
        allb.clicked.connect(lambda: self._toggle_shop_station(None))
        flow.addWidget(allb)
        show_hidden = self.cfg.get("show_hidden")
        for st in self.db.ordered():
            if st.id in self.state.hidden and not show_hidden:
                continue
            maxed, cur = self._maxed(st), self.state.level_of(st)
            b = QPushButton()
            b.setObjectName("stfilter")
            b.setFixedSize(32, 32)
            pm = pixmap(data.station_icon_path(st), 22)
            if pm:
                if maxed:
                    pm = _faded(pm, 0.22)
                b.setIcon(QIcon(pm))
                b.setIconSize(QSize(22, 22))
            else:
                b.setText(st.name[:2])
            if maxed:
                b.setProperty("maxed", True)
                done = ("Upgrading to its max level: nothing left to collect" if st.id in self.state.upgrading
                        else "Max upgrade reached")
                b.setToolTip(f"<b>{html.escape(st.name)}</b><br>{done}")
            else:
                b.setCheckable(True)
                b.setChecked(sel is not None and st.id in sel)
                b.setCursor(Qt.PointingHandCursor)
                if st.id in self.state.hidden:
                    lvl = "hidden"
                elif cur is None:
                    lvl = "level not known yet: scan it first"
                elif cur == 0:
                    lvl = "not built yet"
                else:
                    lvl = f"level {cur} of {st.max_level}"
                b.setToolTip(f"<b>{html.escape(st.name)}</b> ({lvl})<br>"
                             "Click to show only what this station needs; click more stations to add them.")
                b.clicked.connect(lambda _=False, sid=st.id: self._toggle_shop_station(sid))
            flow.addWidget(b)
        self.st_filter.fit()

    # ----- building the lists -----
    def rebuild(self):

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 6, 6)
        lay.setSpacing(6)
        show_hidden = self.cfg.get("show_hidden")
        sts = self.db.ordered()

        def order(st):
            cur = self.state.level_of(st)
            return (st.id in self.state.hidden, cur is None, cur is not None and cur >= st.max_level, st.name)

        target_row = None
        for st in sorted(sts, key=order):
            if st.id in self.state.hidden and not show_hidden:
                continue
            row = StationRow(self.db, self.state, st, highlight=st.id == self.highlight)
            row.changed.connect(self._rebuild_soon.start)
            lay.addWidget(row)
            if st.id == self.highlight:
                target_row = row
        lay.addStretch(1)
        _set_content(self.station_area, w)
        if target_row is not None and self._scroll_to_highlight:
            QTimer.singleShot(0, lambda r=target_row: self.station_area.ensureWidgetVisible(r, 0, 40))
        self._scroll_to_highlight = False

        sw = QWidget()
        sl = QVBoxLayout(sw)
        sl.setContentsMargins(0, 6, 6, 6)
        sl.setSpacing(5)
        later_lv = bool(self.cfg.get("show_later_levels"))
        fir_only = self.cfg.get("shopping_filter") == "fir"
        sel = self._shop_stations()
        self._build_station_filter(sel)
        every_need = self.state.needs(self.db, later_lv)
        self._hideout_fir = {n.item_id: n.total for n in every_need if n.fir}
        all_needs = self.state.needs(self.db, later_lv, sel) if sel else every_need
        needs = [n for n in all_needs if n.fir] if fir_only else all_needs
        known = [s for s in sts if self.state.level_of(s) is not None and s.id not in self.state.hidden]
        unknown = [s for s in sts if self.state.level_of(s) is None and s.id not in self.state.hidden]
        missing = [n for n in needs if n.missing is None or n.missing > 0]
        have_all = [n for n in needs if n.missing == 0]

        def n_missing(ns):
            return sum(1 for n in ns if n.missing is None or n.missing > 0)
        self.filter_buttons["all"].setText(f"ALL ITEMS ({n_missing(all_needs)})")
        self.filter_buttons["fir"].setText(f"FOUND IN RAID ONLY ({n_missing(n for n in all_needs if n.fir)})")
        self.filter_buttons["fir" if fir_only else "all"].setChecked(True)

        if sel:
            names = sorted(self.db.stations[s].name for s in sel)
            whose = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            whose = f"<b style='color:{TEXT}'>{html.escape(whose)}</b>"
        else:
            whose = f"{len(known)} stations"
        summary = (f"<b>{len(missing)}</b> different {'Found-in-Raid ' if fir_only else ''}items still needed for "
                   f"{'all remaining levels' if later_lv else 'the next level'} of {whose}.")
        if unknown:
            summary += (f"<br><span style='color:{DIM}'>Level not known yet (not counted): "
                        + ", ".join(s.name for s in unknown) + "</span>")
        hdr = QLabel(summary)
        hdr.setWordWrap(True)
        hdr.setStyleSheet(f"color: {MUTED}; font-size: 13px; padding: 4px 2px 8px 2px;")
        sl.addWidget(hdr)

        def sort_key(n: Need):
            money = n.item_id in CURRENCIES
            rng = n.missing_range
            return (not money, rng is None, -(rng[0] if rng else n.total),
                    self.db.item_name(n.item_id))

        grid = self.cfg.get("shopping_view") == "grid"
        self.view_buttons["grid" if grid else "list"].setChecked(True)

        def add_items(items):
            if grid:
                holder = QWidget()
                flow = FlowLayout(5)
                holder.setLayout(flow)
                for n in items:
                    c = ShoppingCell(self.db, self.state, n)
                    c.changed.connect(self._rebuild_soon.start)
                    flow.addWidget(c)
                sl.addWidget(holder)
            else:
                for n in items:
                    r = ShoppingRow(self.db, self.state, n)
                    r.changed.connect(self._rebuild_soon.start)
                    sl.addWidget(r)

        add_items(sorted(missing, key=sort_key))
        if have_all:
            sl.addWidget(_label(f"ALREADY HAVE ENOUGH ({len(have_all)})", DIM, 12))
            add_items(sorted(have_all, key=lambda n: self.db.item_name(n.item_id)))
        sl.addStretch(1)
        _set_content(self.shop_area, sw)
        self.tabs.setTabText(1, f"SHOPPING LIST ({len(missing)})")
        # To scan always covers every station (the station filter is for the shopping list)
        self._build_scan_tab([n for n in every_need if n.fir] if fir_only else every_need, unknown, fir_only)
        if self.tabs.currentWidget() is self.quest_tab:
            self._build_quest_tab()
        else:  # build the quest widgets when the tab is opened; keep its count up to date now
            self._quest_lists()
            self._quests_dirty = True
        if self.search.box.text().strip():  # counts may have changed
            self.search.refresh()

    def _build_scan_tab(self, needs: list[Need], unknown_level: list[Station], fir_only: bool):
        """Where to go to fill in the "?" counts of the shopping list."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 6, 6)
        lay.setSpacing(6)
        stops, later = self.state.scan_plan(needs)
        waiting = self.state.after_upgrade(needs)
        waiting_keys = {n.key for s in waiting for n in s.items}
        later = [n for n in later if n.key not in waiting_keys]
        hk = self.cfg.get("hotkey") or "F9"
        n_unknown = sum(len(s.new) for s in stops)
        scope = ("Found-in-Raid items " if fir_only else "items ") + (
            "for all remaining levels" if self.cfg.get("show_later_levels") else "for the next levels")
        if stops:
            msg = (f"Open these <b>{len(stops)}</b> upgrade windows and press <b style='color:{CYAN}'>{hk}</b> "
                   f"on each to fill in the <b>{n_unknown}</b> unknown counts on the shopping list ({scope}).")
        elif not later and not unknown_level and not waiting:
            msg = f"<span style='color:{GREEN}'>Nothing left to scan: every count on the shopping list is known.</span>"
        else:
            msg = "No upgrade window you can open right now has an unknown count."
        hdr = QLabel(msg)
        hdr.setWordWrap(True)
        hdr.setStyleSheet(f"color: {MUTED}; font-size: 13px; padding: 4px 2px 8px 2px;")
        lay.addWidget(hdr)
        for i, stop in enumerate(stops, 1):
            r = ScanStopRow(self.db, self.state, stop, i, hk)
            r.changed.connect(self._rebuild_soon.start)
            r.clicked.connect(self.show_station)
            lay.addWidget(r)
        if waiting:
            lay.addSpacing(8)
            lay.addWidget(_label(f"WHEN DONE UPGRADING ({len(waiting)})", GOLD, 12))
            for stop in waiting:
                r = ScanStopRow(self.db, self.state, stop, 0, hk, waiting=True)
                r.changed.connect(self._rebuild_soon.start)
                r.clicked.connect(self.show_station)
                lay.addWidget(r)
        if unknown_level:
            lay.addSpacing(8)
            lay.addWidget(_label(f"LEVEL NOT KNOWN ({len(unknown_level)})", DIM, 12))
            note = QLabel(", ".join(s.name for s in unknown_level)
                          + f"<br><span style='color:{DIM}'>Their items aren't on the shopping list yet. Press "
                            f"{hk} with any upgrade window open while they're in the station bar at the bottom, "
                            "or set the level on the Stations tab.</span>")
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {TEXT}; font-size: 13px; padding: 2px;")
            lay.addWidget(note)
        if later:
            lay.addSpacing(8)
            lay.addWidget(_label(f"CAN'T BE SCANNED YET ({len(later)})", DIM, 12))
            lines = []
            for n in sorted(later, key=lambda n: self.db.item_name(n.item_id)):
                where = ", ".join(f"{st.name} {lvl}" for st, lvl, _ in n.uses)
                fir = f" <span style='color:{GOLD}'>FIR</span>" if n.fir else ""
                known = ""
                if n.bound:
                    known = f" <span style='color:{DIM}'>(you have {'≤' if n.bound[0] == 'max' else ''}" \
                            f"{n.bound[1]}{'+' if n.bound[0] == 'min' else ''})</span>"
                lines.append(f"{self.db.item_name(n.item_id)}{fir}{known} "
                             f"<span style='color:{MUTED}'>— {where}</span>")
            note = QLabel("<br>".join(lines) + f"<br><span style='color:{DIM}'>Only later levels need these, and the "
                                               "game shows just the next level's window. They become scannable "
                                               "as you build.</span>")
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {TEXT}; font-size: 13px; padding: 2px;")
            lay.addWidget(note)
        lay.addStretch(1)
        _set_content(self.scan_area, w)
        self.tabs.setTabText(2, f"TO SCAN ({len(stops)})")

    # ----- quests tab -----
    def _make_quest_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(6, 8, 0, 0)
        lay.setSpacing(4)
        bar = QHBoxLayout()
        bar.setSpacing(0)
        bar.addWidget(_label("YOUR LEVEL  ", MUTED, 12))
        self.level_box = QSpinBox()
        self.level_box.setRange(0, 79)
        self.level_box.setSpecialValueText("?")
        self.level_box.setValue(self.state.player_level or 0)
        self.level_box.setToolTip("Your PMC level: quests that need a higher level go to the locked ones.\n"
                                  "? = don't check levels.")
        self._level_timer = QTimer(self, singleShot=True, interval=400, timeout=self._player_level_changed)
        self.level_box.valueChanged.connect(lambda _: self._level_timer.start())
        bar.addWidget(self.level_box)
        bar.addSpacing(8)
        self.faction_box = QComboBox()
        for value, text in (("Any", "Both sides"), ("USEC", "USEC"), ("BEAR", "BEAR")):
            self.faction_box.addItem(text, value)
        self.faction_box.setCurrentIndex(max(0, self.faction_box.findData(self.state.faction)))
        self.faction_box.setToolTip("Your side: quests only the other side gets are left out")
        self.faction_box.currentIndexChanged.connect(self._faction_changed)
        bar.addWidget(self.faction_box)
        bar.addSpacing(8)
        self.traders_button = QPushButton("TRADERS")
        self.traders_button.setObjectName("filter")
        self.traders_button.setCheckable(True)
        self.traders_button.setCursor(Qt.PointingHandCursor)
        self.traders_button.setToolTip("Enter your trader loyalty levels and Scav karma, so quests that need\n"
                                       "more go to the locked ones")
        self.traders_button.setChecked(bool(self.cfg.get("quest_traders_open")))
        bar.addWidget(self.traders_button)
        bar.addSpacing(14)
        # (the texts with their counts are set in rebuild)
        self.quest_view_buttons = self._choice_buttons(bar, "quest_view", (
            ("items", "", "The Found-in-Raid items your quests still take, added up"),
            ("quests", "", "The quests that take Found-in-Raid items: tick the ones you've done")))
        bar.addSpacing(14)
        self.quest_locked = QPushButton("+ LOCKED QUESTS")
        self.quest_locked.setObjectName("filter")
        self.quest_locked.setCheckable(True)
        self.quest_locked.setCursor(Qt.PointingHandCursor)
        self.quest_locked.setToolTip("Off: only quests you can take now.\n"
                                     "On: also the ones that unlock later (earlier quests, a higher level or\n"
                                     "trader loyalty level first).")
        self.quest_locked.setChecked(bool(self.cfg.get("quest_show_locked")))
        self.quest_locked.toggled.connect(lambda v: self._set_cfg("quest_show_locked", v))
        bar.addWidget(self.quest_locked)
        bar.addSpacing(14)
        self.quest_filter = QLineEdit()
        self.quest_filter.setPlaceholderText("Filter by quest or item name")
        self.quest_filter.setClearButtonEnabled(True)
        self.quest_filter.setStyleSheet(f"QLineEdit {{ background: {PANEL2}; border: 1px solid #3a3c3a; "
                                        f"padding: 5px 8px; }} QLineEdit:focus {{ border-color: {CYAN}; }}")
        self._quest_filter_timer = QTimer(self, singleShot=True, interval=200, timeout=self._build_quest_tab)
        self.quest_filter.textChanged.connect(lambda _: self._quest_filter_timer.start())
        bar.addWidget(self.quest_filter, 1)
        bar.addSpacing(8)
        lay.addLayout(bar)
        strip = self._make_trader_strip()
        strip.setVisible(self.traders_button.isChecked())
        self.traders_button.toggled.connect(lambda v: (strip.setVisible(v), self.cfg.update(quest_traders_open=v),
                                                       save_config(self.cfg)))
        lay.addWidget(strip)
        self.quest_area = QScrollArea()
        self.quest_area.setWidgetResizable(True)
        self.quest_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.quest_area, 1)
        self.quest_tab = tab
        return tab

    def _make_trader_strip(self) -> QWidget:
        """Your loyalty level with each trader whose level a quest needs, and your Scav karma (? = not entered)."""
        strip = QWidget()
        row = QHBoxLayout(strip)
        row.setContentsMargins(0, 2, 8, 2)
        row.setSpacing(0)
        used = {t for q in self.db.quests.values() for t, _ in q.trader_levels}
        traders = [t for t in dict.fromkeys(self.db.trader_names.values()) if t in used]
        self.trader_boxes: dict[str, QSpinBox] = {}
        timer = QTimer(self, singleShot=True, interval=400, timeout=self._traders_changed)
        for t in traders:
            box = QSpinBox()
            box.setRange(0, max((ll for (n, ll) in self.db.trader_ll if n == t), default=4))
            box.setSpecialValueText("?")
            box.setValue(self.state.trader_ll.get(t, 0))
            box.setToolTip(f"Your loyalty level with {t}. ? = not entered: the quest list then goes by\n"
                           "the player level that loyalty level needs.")
            box.valueChanged.connect(lambda _: timer.start())
            row.addWidget(_label(f"{t.upper()} ", MUTED, 11))
            row.addWidget(box)
            row.addSpacing(10)
            self.trader_boxes[t] = box
        row.addSpacing(6)
        row.addWidget(_label("SCAV KARMA ", MUTED, 11))
        self.karma_box = QDoubleSpinBox()
        self.karma_box.setRange(KARMA_UNSET, 6.0)
        self.karma_box.setDecimals(2)
        self.karma_box.setSingleStep(0.1)
        self.karma_box.setSpecialValueText("?")
        self.karma_box.setValue(self.state.reputation.get(data.FENCE, KARMA_UNSET))
        self.karma_box.setToolTip("Your Scav karma (Fence reputation), for Fence's quests.\n? = not entered.")
        self.karma_box.valueChanged.connect(lambda _: timer.start())
        row.addWidget(self.karma_box)
        row.addStretch(1)
        return strip

    def _traders_changed(self):
        self.state.trader_ll = {t: b.value() for t, b in self.trader_boxes.items() if b.value()}
        karma = self.karma_box.value()
        if karma <= KARMA_UNSET:
            self.state.reputation.pop(data.FENCE, None)
        else:
            self.state.reputation[data.FENCE] = round(karma, 2)
        self.state.save()
        self.rebuild()

    def _player_level_changed(self):
        self.state.player_level = self.level_box.value() or None
        self.state.save()
        self.rebuild()

    def _faction_changed(self):
        self.state.faction = self.faction_box.currentData()
        self.state.save()
        self.rebuild()

    def _toggle_quest(self, name: str, done: bool):
        self.state.set_quest_done(name, done)
        self.state.save()
        self._rebuild_soon.start()

    @Slot()
    def on_quest_info(self):
        """Newer unlock rules came from the wiki: read the quests again."""
        self.db.load_quests()
        self.rebuild()

    def _quest_lists(self):
        """(every quest with hand-ins, the ones counted, their items added up, "any of" hand-ins);
        also puts the counts on the tab and buttons."""
        sts = with_hand_ins(statuses(self.db, self.state))
        show_locked = bool(self.cfg.get("quest_show_locked"))
        todo = [s for s in sts if s.status != "done" and (show_locked or self._shown_always(s))]
        needs, groups = quest_needs(self.state, todo, self._hideout_fir)
        n = sum(1 for x in needs if x.missing is None or x.missing > 0)
        self.tabs.setTabText(3, f"QUESTS ({n})")
        self.quest_view_buttons["items"].setText(f"ITEMS TO FIND ({n})")
        self.quest_view_buttons["quests"].setText(f"QUEST LIST ({len(todo)})")
        self.quest_view_buttons["quests" if self.cfg.get("quest_view") == "quests" else "items"].setChecked(True)
        return sts, todo, needs, groups

    @staticmethod
    def _shown_always(s: QuestStatus) -> bool:
        """Quests you can take now, and story quests (the app can't see how far your story is)."""
        return s.status == "available" or (s.status == "locked" and s.quest.story)

    def _quest_row(self, s: QuestStatus) -> QuestRow:
        r = QuestRow(self.db, self.state, s)
        r.changed.connect(self._rebuild_soon.start)
        r.toggled.connect(self._toggle_quest)
        return r

    def _build_quest_tab(self):
        self._quests_dirty = False
        sts, todo, needs, groups = self._quest_lists()
        flt = self.quest_filter.text().strip().casefold()

        def match(s: QuestStatus) -> bool:
            q = s.quest
            return not flt or flt in q.name.casefold() or any(
                flt in self.db.item_name(i).casefold() for h in q.hand_ins for i in h.items)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 6, 6)
        lay.setSpacing(5)
        n_avail = sum(1 for s in sts if s.status == "available")
        locked = [s for s in sts if s.status == "locked" and not self._shown_always(s)]
        show_locked = bool(self.cfg.get("quest_show_locked"))
        notes = []
        if self.state.player_level is None:
            notes.append("Set YOUR LEVEL above: quests you're too low for then wait with the locked ones.")
        if not self.state.done_quests:
            notes.append("Tick the quests you've already handed in on the QUEST LIST: the quests after them unlock.")
        notes.append(f"<span style='color:{DIM}'>Unlock rules come from tarkov.dev and the Tarkov wiki. "
                     "Trader loyalty levels and Scav karma count once you enter them under TRADERS; "
                     "story quests are always shown.</span>")
        which = f"the <b>{n_avail}</b> quests you can take now" + (
            f" and the <b>{len(locked)}</b> locked ones" if show_locked else "")

        if self.cfg.get("quest_view") == "quests":
            head = f"Quests that take Found-in-Raid items: <b>{n_avail}</b> you can take now"
            head += f", <b>{len(locked)}</b> locked, <b>{sum(1 for s in sts if s.status == 'done')}</b> done."
            self._quest_header(lay, head, notes)
            avail = [s for s in sts if self._shown_always(s) and match(s)]
            for s in avail:
                lay.addWidget(self._quest_row(s))
            if not avail:
                lay.addWidget(_label("No quest matches the filter." if flt else
                                     "No quest you can take now takes Found-in-Raid items.", MUTED, 13))
            if show_locked:
                shown = [s for s in locked if match(s)]
                if shown:
                    lay.addWidget(_label(f"LOCKED ({len(shown)})", DIM, 12))
                for s in shown:
                    lay.addWidget(self._quest_row(s))
            elif locked:
                lay.addWidget(_label(f"{len(locked)} locked quests not shown: turn on + LOCKED QUESTS to see "
                                     "them.", DIM, 12))
            self._done_chips(lay, [s for s in sts if s.status == "done" and match(s)])
        else:
            missing = [n for n in needs if n.missing is None or n.missing > 0]
            self._quest_header(lay, f"<b>{len(missing)}</b> different Found-in-Raid items still needed for {which}.",
                               notes)
            self._quest_items(lay, needs, flt)
            group_quests = list({id(s): s for s, _ in groups if match(s)}.values())
            if group_quests:
                lay.addWidget(_label("QUESTS THAT TAKE ANY ONE OF SEVERAL ITEMS", DIM, 12))
                for s in group_quests:
                    lay.addWidget(self._quest_row(s))
        lay.addStretch(1)
        _set_content(self.quest_area, w)

    def _quest_header(self, lay: QVBoxLayout, head: str, notes: list[str]):
        hdr = QLabel(head + "".join(f"<br>{n}" for n in notes))
        hdr.setWordWrap(True)
        hdr.setStyleSheet(f"color: {MUTED}; font-size: 13px; padding: 4px 2px 8px 2px;")
        lay.addWidget(hdr)

    def _quest_items(self, lay: QVBoxLayout, needs: list[Need], flt: str):
        """The single-item hand-ins added up, as shopping-list rows or cells."""
        if flt:
            needs = [n for n in needs if flt in self.db.item_name(n.item_id).casefold()
                     or any(flt in s.quest.name.casefold() for s, _ in n.quests)]
        grid = self.cfg.get("shopping_view") == "grid"

        def uses(n: Need, sep: str) -> str:
            parts = [f"{html.escape(s.quest.name)}{' (locked)' if s.status == 'locked' else ''} "
                     f"<span style='color:{DIM}'>×{c}</span>" for s, c in n.quests]
            if n.hideout:
                parts.append(f"<span style='color:{GOLD}'>your hideout also needs {n.hideout} Found in Raid</span>")
            return sep.join(parts)

        def add(items: list[Need]):
            holder = flow = None
            if grid:
                holder, flow = QWidget(), FlowLayout(5)
                holder.setLayout(flow)
                lay.addWidget(holder)
            for n in items:
                w = ShoppingCell(self.db, self.state, n, uses(n, "<br>")) if grid else \
                    ShoppingRow(self.db, self.state, n, uses(n, " · "))
                w.changed.connect(self._rebuild_soon.start)
                (flow.addWidget if grid else lay.addWidget)(w)

        def sort_key(n: Need):
            rng = n.missing_range
            return (rng is None, -(rng[0] if rng else n.total), self.db.item_name(n.item_id))
        add(sorted((n for n in needs if n.missing is None or n.missing > 0), key=sort_key))
        have_all = [n for n in needs if n.missing == 0]
        if have_all:
            lay.addWidget(_label(f"ALREADY HAVE ENOUGH ({len(have_all)})", DIM, 12))
            add(sorted(have_all, key=lambda n: self.db.item_name(n.item_id)))

    def _done_chips(self, lay: QVBoxLayout, done: list[QuestStatus]):
        if not done:
            return
        lay.addWidget(_label(f"DONE ({len(done)})", DIM, 12))
        holder, flow = QWidget(), FlowLayout(4)
        holder.setLayout(flow)
        holder.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        for s in sorted(done, key=lambda s: s.quest.name):
            b = QPushButton(f"✓ {s.quest.name}")
            b.setObjectName("chip")
            if s.implied:
                b.setEnabled(False)
                b.setToolTip("Counted as done because a quest after it is marked done")
            else:
                b.setCursor(Qt.PointingHandCursor)
                b.setToolTip("Click to count it as not done again")
                b.clicked.connect(lambda _=False, n=s.quest.name: self._toggle_quest(n, False))
            flow.addWidget(b)
        lay.addWidget(holder)

    def _focus(self, sid: str):
        """Highlight a station and bring it into view on the next rebuild."""
        self.highlight = sid
        self._scroll_to_highlight = True

    def show_station(self, sid: str):
        self._focus(sid)
        self.rebuild()
        self.tabs.setCurrentIndex(0)

    # ----- scan results -----
    @Slot(object, object)
    def on_scan(self, res, screen_rect):
        lines = []
        bar_changes = 0
        for sid, lvl in res.bar_levels.items():
            if self.state.apply_bar(self.db.stations[sid], lvl, sid in res.bar_upgrading):
                bar_changes += 1
        # "Upgrading" seen but its level number wasn't readable: one up from what we knew
        for sid in res.bar_upgrading - set(res.bar_levels):
            st = self.db.stations[sid]
            cur = self.state.level_of(st)
            if sid not in self.state.upgrading and cur is not None and cur < st.max_level:
                self.state.set_level(st, cur + 1)
                self.state.set_upgrading(st, True)
                bar_changes += 1
        st = res.station
        if st is not None and (res.maxed or res.target_level is not None):
            if res.target_level is not None and res.upgrading:
                # being built right now: its items are handed in, so count it as the new level and
                # don't take the window's numbers (they're what was handed in) as stash counts
                self.state.set_level(st, res.target_level)
                self.state.set_upgrading(st, True)
                lines.append(f"<b>{st.name}</b> is being upgraded to level {res.target_level}: "
                             f"<span style='color:{GREEN}'>counted as level {res.target_level}</span>")
                if st.level(res.target_level + 1) is not None:
                    lines.append(f"<span style='color:{MUTED}'>Scan it again when it's done to read the level "
                                 f"{res.target_level + 1} items.</span>")
            elif res.maxed:
                self.state.apply_maxed(st)
                lines.append(f"<b>{st.name}</b> is at its max level ({st.max_level}): "
                             f"<span style='color:{GREEN}'>nothing left to collect</span>")
            else:
                self.state.set_level(st, res.target_level - 1)
                self.state.set_upgrading(st, False)
                for q, h in res.have:
                    self.state.set_have(q, h)
                ok = sum(1 for q, h in res.have if h >= q.count)
                n = len(st.level(res.target_level).items)
                short = [f"{self.db.short_name(q.item_id)} ×{format_count(q.item_id, q.count - h)}"
                         for q, h in res.have if h < q.count]
                lines.append(f"<b>{st.name}</b> → level {res.target_level}: "
                             f"<span style='color:{GREEN if ok == n else TEXT}'>{ok}/{n} items ready</span>")
                if short:
                    lines.append(f"<span style='color:{MUTED}'>Still need: " + ", ".join(short) + "</span>")
                if res.missing_reads:
                    lines.append(f"<span style='color:{GOLD}'>Couldn't read: "
                                 + ", ".join(self.db.short_name(q.item_id) for q in res.missing_reads) + "</span>")
            self._focus(st.id)
            self.tabs.setCurrentIndex(0)
        if res.bar_levels:
            busy = [self.db.stations[s].name for s in res.bar_upgrading]
            lines.append(f"<span style='color:{MUTED}'>Station bar: read {len(res.bar_levels)} levels"
                         + (f" ({bar_changes} changed)" if bar_changes else "")
                         + (f" · upgrading: {', '.join(sorted(busy))}" if busy else "") + "</span>")
        if not lines:
            lines.append(f"<span style='color:{GOLD}'>Nothing found. Open a station's upgrade window "
                         "in the hideout and try again.</span>")
        self.state.save()
        self.rebuild()
        self.set_idle_status("Last scan: " + " · ".join(lines[:1]))
        if self.cfg.get("toast", True):
            self.toast.show_message("<br>".join(lines), screen_rect)
        if self.cfg.get("sound", True):
            import winsound
            winsound.MessageBeep(winsound.MB_OK if res.found_anything else winsound.MB_ICONHAND)

    @Slot(str)
    def on_scan_failed(self, err: str):
        self.set_idle_status(f"<span style='color:{RED}'>Scan failed: {html.escape(err.strip().splitlines()[-1])}</span>")


class TabFocusOnly(QObject):
    """Buttons, switches and pickers take keyboard focus from Tab only, not from clicks: the gold
    outline (STYLE) shows where the keyboard is, and a click doesn't leave one behind."""

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Polish and isinstance(obj, (QAbstractButton, QComboBox)):
            obj.setFocusPolicy(Qt.TabFocus)
        return False


def main() -> int:
    handlers: list[logging.Handler] = [logging.FileHandler(data.ROOT / "hideouthelper.log", encoding="utf-8")]
    if sys.stderr is not None:  # the exe edition has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)
    cfg = load_config()
    if sys.platform == "win32":  # own taskbar entry and icon, instead of Python's
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FluffyTeddyy.TarkovHideoutHelper")
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "assets" / "icon.ico")))
    app.setStyleSheet(STYLE)
    focus_filter = TabFocusOnly(app)
    app.installEventFilter(focus_filter)
    app.setFont(QFont(FONT, 10))

    if data.FROZEN:  # exe edition: update itself (the Python edition's run.bat does that before starting)
        from appkit import exe_update  # shared with other apps (appkit/)

        from .appinfo import APP
        # (--skip-update: restarted after an update couldn't be installed; update_on_start sees it)
        if exe_update.update_on_start(APP, cfg, _version(), sys.argv[1:]):
            return 0

    problems = data.refresh_data(cfg.get("mode", "pve"))
    if problems:
        QMessageBox.critical(None, "Hideout Helper",
                             "Couldn't download the hideout data from tarkov.dev, and there's no saved copy yet.\n\n"
                             + "\n".join(problems) + "\n\nCheck your internet connection and start it again.")
        return 1
    db = HideoutDb(cfg.get("mode", "pve"))
    state = State()
    win = MainWindow(cfg, db, state)

    # scanning thread
    scan_thread = QThread()
    worker = ScanWorker(cfg.get("mode", "pve"))
    worker.moveToThread(scan_thread)
    win.request_scan.connect(worker.scan_screen)
    win.request_file_scan.connect(worker.scan_file)
    worker.done.connect(win.on_scan)
    worker.failed.connect(win.on_scan_failed)
    scan_thread.start()

    # icons in the background; redraw once they're here
    icon_thread = QThread()
    fetcher = IconFetcher(db)
    fetcher.moveToThread(icon_thread)
    icon_thread.started.connect(fetcher.run)
    fetcher.got_new.connect(win.rebuild)
    fetcher.quests_updated.connect(win.on_quest_info)
    fetcher.finished.connect(icon_thread.quit)
    icon_thread.start()

    # wiki links for clicking item pictures (weekly; until then links are built from the item name)
    threading.Thread(target=data.refresh_wiki_links, args=(cfg.get("mode", "pve"),), daemon=True).start()

    hotkey = None
    if cfg.get("hotkey"):
        from .winutil import GlobalHotkey
        try:
            hotkey = GlobalHotkey(cfg["hotkey"])
            hotkey.triggered.connect(win.request_scan)
            hotkey.failed.wait(0.3)
            if hotkey.failed.is_set():
                win.set_idle_status(f"<span style='color:{RED}'>The hotkey {cfg['hotkey']} is taken by another app. "
                                    "Change \"hotkey\" in config.json and restart.</span>")
        except ValueError as e:
            win.set_idle_status(f"<span style='color:{RED}'>{e}</span>")

    win.show()
    rc = app.exec()
    if hotkey:
        hotkey.stop()
    scan_thread.quit()
    scan_thread.wait(2000)
    icon_thread.wait(2000)
    return rc
