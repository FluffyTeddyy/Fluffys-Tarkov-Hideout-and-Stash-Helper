"""Text recognition with the OCR engine built into Windows 10/11 (nothing extra to install).

Returns words with their positions, because the scanner needs to know *where* each count sits
(which icon it belongs to, whether it is in the upgrade window or the station bar)."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h


@dataclass
class Line:
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x(self) -> float:
        return min(w.x for w in self.words)

    @property
    def y(self) -> float:
        return min(w.y for w in self.words)

    @property
    def right(self) -> float:
        return max(w.right for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def cx(self) -> float:
        return (self.x + self.right) / 2

    @property
    def cy(self) -> float:
        return (self.y + self.bottom) / 2


class WindowsOcr:
    """Use from a single thread; each instance owns its own event loop."""

    def __init__(self, language: str = "en-US"):
        from winrt.windows.media.ocr import OcrEngine

        self._loop = asyncio.new_event_loop()
        engine = None
        if language:
            from winrt.windows.globalization import Language

            engine = OcrEngine.try_create_from_language(Language(language))
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError(
                "Windows OCR is not available. Install the English language pack under "
                "Settings > Time & language > Language & region."
            )
        self.engine = engine
        self.max_dim = int(OcrEngine.max_image_dimension)

    def read(self, bgr: np.ndarray, scale: float = 1.0) -> list[Line]:
        """OCR an image; positions come back in the coordinates of the image you passed in."""
        img = bgr
        if scale != 1.0:
            img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        h, w = img.shape[:2]
        shrink = 1.0
        if max(h, w) > self.max_dim:
            shrink = self.max_dim / max(h, w)
            img = cv2.resize(img, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
        f = 1.0 / (scale * shrink)
        lines = self._loop.run_until_complete(self._recognize(img))
        return [Line([Word(t, x * f, y * f, ww * f, hh * f) for t, x, y, ww, hh in ln]) for ln in lines]

    async def _recognize(self, bgr: np.ndarray):
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter

        if bgr.ndim == 2:
            bgr = cv2.cvtColor(bgr, cv2.COLOR_GRAY2BGR)
        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        h, w = bgra.shape[:2]
        writer = DataWriter()
        writer.write_bytes(bgra.tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h, BitmapAlphaMode.PREMULTIPLIED
        )
        result = await self.engine.recognize_async(bmp)
        out = []
        for line in result.lines:
            words = []
            for wd in line.words:
                r = wd.bounding_rect
                if wd.text.strip():
                    words.append((wd.text, r.x, r.y, r.width, r.height))
            if words:
                out.append(words)
        return out

    def close(self) -> None:
        self._loop.close()
