"""Per-pixel alpha compositing for terminal graphics.

Pixel buffers are straight-alpha RGBA, so a drawing can carry soft edges,
shadows and fades instead of one opaque colour per pixel. What happens to that
alpha depends on the output path:

* **kitty and iTerm2** send a PNG, so every per-pixel alpha value survives and
  the terminal blends the picture against whatever is behind it.
* **sixel** has no alpha channel — only a transparent-or-not mask — so soft
  edges must be flattened onto a background first.
* **cell backends** (half blocks, quadrants, braille) carry one foreground and
  one background colour per cell, so a transparent or half-transparent pixel
  has to be flattened onto the theme background via :func:`flatten` before it
  becomes styled rows.

Compositing is Porter-Duff source-over in straight alpha: ``over`` returns a
new buffer, while :class:`Layer` composes in place for a frame with many
sprites.
"""

from __future__ import annotations

from dataclasses import dataclass

from ctx.term.graphics.png import RGBA

__all__ = ["Layer", "Sprite", "blank", "fade", "flatten", "over", "tint"]


def _check(width: int, height: int) -> None:
    if width < 0 or height < 0:
        raise ValueError("image dimensions must be non-negative")


def blank(width: int, height: int, color: tuple[int, int, int, int] = (0, 0, 0, 0)) -> RGBA:
    """A ``width`` x ``height`` buffer filled with one RGBA colour."""
    _check(width, height)
    return width, height, bytes(color) * (width * height)


def _clamp_unit(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def _over_into(
    data: bytearray, dw: int, dh: int, src: RGBA, x: int, y: int, opacity: float
) -> None:
    sw, sh, sp = src
    opacity = _clamp_unit(opacity)
    if opacity <= 0.0 or sw == 0 or sh == 0:
        return
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(dw, x + sw)
    y1 = min(dh, y + sh)
    if x0 >= x1 or y0 >= y1:
        return

    opaque = opacity >= 1.0
    for sy in range(y0 - y, y1 - y):
        srow = sy * sw * 4
        drow = ((y + sy) * dw + x0) * 4
        sstart = srow + (x0 - x) * 4
        for sx in range(x1 - x0):
            si = sstart + sx * 4
            sa = sp[si + 3]
            if sa == 0:
                continue
            if not opaque:
                sa = round(sa * opacity)
                if sa == 0:
                    continue
            di = drow + sx * 4
            if sa == 255:
                data[di : di + 4] = sp[si : si + 4]
                continue
            da = data[di + 3]
            if da == 0:
                data[di : di + 3] = sp[si : si + 3]
                data[di + 3] = sa
                continue
            w_src = sa * 255
            w_dst = da * (255 - sa)
            total = w_src + w_dst
            data[di] = (sp[si] * w_src + data[di] * w_dst) // total
            data[di + 1] = (sp[si + 1] * w_src + data[di + 1] * w_dst) // total
            data[di + 2] = (sp[si + 2] * w_src + data[di + 2] * w_dst) // total
            data[di + 3] = (total + 127) // 255


def over(dst: RGBA, src: RGBA, x: int = 0, y: int = 0, opacity: float = 1.0) -> RGBA:
    """Composite ``src`` over ``dst`` at ``(x, y)``, clipping to ``dst``.

    Returns a new buffer; neither input is modified. ``opacity`` scales the
    source's per-pixel alpha (1.0 keeps it as-is).
    """
    dw, dh, data = dst
    out = bytearray(data)
    _over_into(out, dw, dh, src, x, y, opacity)
    return dw, dh, bytes(out)


def fade(src: RGBA, opacity: float) -> RGBA:
    """Scale every pixel's alpha by ``opacity``, keeping the RGB values."""
    width, height, pixels = src
    opacity = _clamp_unit(opacity)
    out = bytearray(pixels)
    if opacity <= 0.0:
        for i in range(3, len(out), 4):
            out[i] = 0
    elif opacity < 1.0:
        for i in range(3, len(out), 4):
            out[i] = round(out[i] * opacity)
    return width, height, bytes(out)


def flatten(src: RGBA, background: tuple[int, int, int] = (24, 24, 30)) -> RGBA:
    """Composite ``src`` over an opaque background, returning alpha 255.

    Cell backends cannot paint a translucent pixel: one cell only carries a
    foreground and a background colour. Flattening first makes the sprite's
    soft edges blend into the terminal theme instead of speckling.
    """
    width, height, pixels = src
    out = bytearray(width * height * 4)
    br, bg, bb = background
    for i in range(0, len(pixels), 4):
        a = pixels[i + 3]
        if a == 255:
            out[i : i + 4] = pixels[i : i + 4]
            continue
        if a == 0:
            out[i] = br
            out[i + 1] = bg
            out[i + 2] = bb
            out[i + 3] = 255
            continue
        inv = 255 - a
        out[i] = (pixels[i] * a + br * inv) // 255
        out[i + 1] = (pixels[i + 1] * a + bg * inv) // 255
        out[i + 2] = (pixels[i + 2] * a + bb * inv) // 255
        out[i + 3] = 255
    return width, height, bytes(out)


def tint(src: RGBA, color: tuple[int, int, int], strength: float = 1.0) -> RGBA:
    """Blend every pixel's RGB toward ``color``; alpha is untouched."""
    width, height, pixels = src
    strength = _clamp_unit(strength)
    out = bytearray(pixels)
    tr, tg, tb = color
    if strength > 0.0:
        for i in range(0, len(out), 4):
            out[i] = round(out[i] + (tr - out[i]) * strength)
            out[i + 1] = round(out[i + 1] + (tg - out[i + 1]) * strength)
            out[i + 2] = round(out[i + 2] + (tb - out[i + 2]) * strength)
    return width, height, bytes(out)


@dataclass(frozen=True)
class Sprite:
    """An RGBA image plus its position and opacity on a :class:`Layer`."""

    pixels: RGBA
    x: int = 0
    y: int = 0
    opacity: float = 1.0


class Layer:
    """A mutable RGBA canvas that sprites are composited onto in place."""

    def __init__(
        self, width: int, height: int, background: tuple[int, int, int, int] = (0, 0, 0, 0)
    ) -> None:
        _check(width, height)
        self.width = width
        self.height = height
        self._data = bytearray(bytes(background) * (width * height))

    @property
    def pixels(self) -> RGBA:
        return self.width, self.height, bytes(self._data)

    def draw(
        self,
        src: RGBA | Sprite,
        x: int | None = None,
        y: int | None = None,
        opacity: float | None = None,
    ) -> None:
        """Source-over ``src`` onto the layer; a :class:`Sprite` carries its own pose."""
        if isinstance(src, Sprite):
            if x is None:
                x = src.x
            if y is None:
                y = src.y
            if opacity is None:
                opacity = src.opacity
            pixels = src.pixels
        else:
            pixels = src
        _over_into(
            self._data,
            self.width,
            self.height,
            pixels,
            0 if x is None else x,
            0 if y is None else y,
            1.0 if opacity is None else opacity,
        )

    def fill(
        self,
        color: tuple[int, int, int, int],
        x: int = 0,
        y: int = 0,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        """Overwrite a rectangle with one colour (transparent included)."""
        w = self.width - x if width is None else width
        h = self.height - y if height is None else height
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x0 >= x1 or y0 >= y1:
            return
        row = bytes(color) * (x1 - x0)
        span = (x1 - x0) * 4
        for py in range(y0, y1):
            start = (py * self.width + x0) * 4
            self._data[start : start + span] = row

    def clear(self) -> None:
        self._data[:] = bytes(len(self._data))
