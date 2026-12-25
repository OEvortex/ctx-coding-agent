"""Arbitrary fonts as pixel buffers.

A terminal cell grid cannot change its font, so text in a non-cell font is
turned into an ordinary :data:`~ctx.term.graphics.png.RGBA` image: Pillow
rasterises TrueType/OpenType text (or its bundled fallback) with an 8-bit
coverage mask, which becomes true per-pixel alpha.

That buffer is then drawn like any other image:

* through ``graphics.protocols`` (kitty, iTerm2) where the terminal blends
  per-pixel alpha itself;
* through ``graphics.render`` (blocks, quadrants, braille) after flattening
  onto a background — cell backends only carry one foreground and background
  colour per cell.

Pillow is the ``graphics`` extra; importing this module works without it and
the first rasterisation raises the usual ``ImportError``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from ctx.term.graphics.png import RGBA, _require_pillow


def _pillow():
    _require_pillow()
    from PIL import Image, ImageDraw, ImageFont

    return Image, ImageDraw, ImageFont


__all__ = ["Font", "FontError", "find_font", "load", "raster"]

#: Families tried in order when the caller does not name one.
DEFAULT_FAMILIES: tuple[str, ...] = (
    "DejaVu Sans",
    "Liberation Sans",
    "Noto Sans",
    "Noto Sans Mono",
    "Helvetica",
    "Arial",
    "Segoe UI",
    "Menlo",
)

_FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")


class FontError(ValueError):
    pass


def _font_dirs(env: Mapping[str, str] | None = None) -> list[str]:
    environ = os.environ if env is None else env
    home = Path(environ.get("HOME") or Path.home())
    if sys.platform == "darwin":
        dirs = ["/System/Library/Fonts", "/Library/Fonts", home / "Library/Fonts"]
    elif sys.platform == "win32":
        windir = environ.get("WINDIR", "C:\\Windows")
        dirs = [Path(windir) / "Fonts", home / "AppData/Local/Microsoft/Windows/Fonts"]
    else:
        dirs = [
            "/usr/share/fonts",
            "/usr/local/share/fonts",
            home / ".fonts",
            home / ".local/share/fonts",
        ]
    return [str(path) for path in dirs]


@lru_cache(maxsize=4)
def _installed_fonts(dirs: tuple[str, ...]) -> tuple[str, ...]:
    found: list[str] = []
    for root in dirs:
        if not os.path.isdir(root):
            continue
        for dirpath, _subdirs, files in os.walk(root):
            for name in sorted(files):
                if name.lower().endswith(_FONT_SUFFIXES):
                    found.append(os.path.join(dirpath, name))
    return tuple(found)


def _normalise(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def find_font(family: str | None = None, *, env: Mapping[str, str] | None = None) -> str | None:
    """Resolve a font family or path to an installed font file, or ``None``."""
    environ = os.environ if env is None else env
    if family:
        candidate = Path(family).expanduser()
        if candidate.is_file():
            return str(candidate)
    override = environ.get("CTX_FONT")
    if override and Path(override).expanduser().is_file():
        return str(Path(override).expanduser())

    fonts = _installed_fonts(tuple(_font_dirs(environ)))
    if not fonts:
        return None
    wanted = (family,) if family else DEFAULT_FAMILIES
    for name in wanted:
        key = _normalise(name)
        if not key:
            continue
        for path in fonts:
            stem = _normalise(Path(path).stem)
            if stem == key or stem.startswith(key) or key in stem:
                return path
    return fonts[0] if family is None else None


class Font:
    """A loaded font face at one pixel size.

    Instances are cached by :func:`load`; hold one in the animation and
    rasterise text repeatedly instead of reopening the file each frame.
    """

    __slots__ = ("_index", "_pil", "path", "size")

    def __init__(self, pil, path: str | None, size: int, index: int = 0) -> None:
        self._pil = pil
        self.path = path
        self.size = size
        self._index = index

    def _layout(
        self, text: str, stroke_width: int, tracking: float
    ) -> tuple[int, int, list[float]]:
        pil_image, pil_draw, _ = _pillow()
        draw = pil_draw.Draw(pil_image.new("RGBA", (1, 1)))
        if tracking == 0:
            left, top, right, bottom = draw.textbbox(
                (0, 0), text, font=self._pil, stroke_width=stroke_width, anchor="la"
            )
            return (
                max(1, round(right - left)),
                max(1, round(bottom - top)),
                [float(-left), float(-top)],
            )
        positions: list[float] = []
        cursor = 0.0
        left = top = float("inf")
        right = bottom = float("-inf")
        for index, char in enumerate(text):
            box = draw.textbbox(
                (0, 0), char, font=self._pil, stroke_width=stroke_width, anchor="la"
            )
            left = min(left, cursor + box[0])
            right = max(right, cursor + box[2])
            top = min(top, box[1])
            bottom = max(bottom, box[3])
            positions.append(cursor)
            cursor += draw.textlength(char, font=self._pil) + (
                tracking if index < len(text) - 1 else 0
            )
        if left == float("inf"):
            return 0, 0, []
        return (
            max(1, round(right - left)),
            max(1, round(bottom - top)),
            [float(-left), float(-top), *positions],
        )

    def measure(self, text: str, *, tracking: float = 0.0) -> tuple[int, int]:
        if not text:
            return 0, 0
        width, height, _layout = self._layout(text, 0, tracking)
        return width, height

    def rasterize(
        self,
        text: str,
        *,
        color: tuple[int, int, int] = (255, 255, 255),
        alpha: float = 1.0,
        stroke_width: int = 0,
        stroke_color: tuple[int, int, int] = (0, 0, 0),
        tracking: float = 0.0,
    ) -> RGBA:
        """Render ``text`` to a tightly laid out RGBA buffer (antialiased alpha)."""
        if not text:
            return 0, 0, b""
        pil_image, pil_draw, _ = _pillow()
        width, height, layout = self._layout(text, stroke_width, tracking)
        if width <= 0 or height <= 0:
            return 0, 0, b""
        image = pil_image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = pil_draw.Draw(image)
        fill = (*(max(0, min(255, channel)) for channel in color), 255)
        stroke_fill = (*(max(0, min(255, channel)) for channel in stroke_color), 255)
        if tracking == 0:
            draw.text(
                (layout[0], layout[1]),
                text,
                font=self._pil,
                fill=fill,
                stroke_width=stroke_width,
                stroke_fill=stroke_fill,
                anchor="la",
            )
        else:
            x0, y0 = layout[0], layout[1]
            for char, position in zip(text, layout[2:], strict=True):
                draw.text(
                    (x0 + position, y0),
                    char,
                    font=self._pil,
                    fill=fill,
                    stroke_width=stroke_width,
                    stroke_fill=stroke_fill,
                    anchor="la",
                )
        if alpha != 1.0:
            factor = max(0.0, min(1.0, alpha))
            r, g, b, a = image.split()
            a = a.point([round(value * factor) for value in range(256)])
            image = pil_image.merge("RGBA", (r, g, b, a))
        return width, height, image.tobytes()


@lru_cache(maxsize=32)
def _load_cached(path: str | None, size: int, index: int) -> Font:
    _, _, pil_font = _pillow()
    if path is None:
        try:
            face = pil_font.load_default(size=size)
        except TypeError:
            face = pil_font.load_default()
        return Font(face, None, size, index)
    try:
        face = pil_font.truetype(path, size=size, index=index)
    except (OSError, ValueError) as exc:
        raise FontError(f"cannot load font {path!r}: {exc}") from exc
    return Font(face, path, size, index)


def load(path: str | Path | None = None, size: int = 24, *, index: int = 0) -> Font:
    """Open a font face; auto-discover a system font, else use Pillow's default."""
    if size <= 0:
        raise FontError(f"font size must be positive, got {size}")
    if path is not None:
        resolved = Path(path).expanduser()
        if not resolved.is_file():
            raise FontError(f"font file not found: {path}")
        return _load_cached(str(resolved), size, index)
    found = find_font()
    return _load_cached(found, size, index)


def raster(text: str, *, font: Font | None = None, size: int = 24, **kwargs) -> RGBA:
    """Rasterise ``text`` with ``font`` (or a fresh default font at ``size``)."""
    return (font or load(size=size)).rasterize(text, **kwargs)
