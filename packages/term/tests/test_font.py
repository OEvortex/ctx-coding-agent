"""Arbitrary font rasterisation: anti-aliased RGBA text buffers."""

from __future__ import annotations

from unittest import mock

import pytest
from ctx.term.graphics import font as fontmod
from ctx.term.graphics.font import FontError, raster


@pytest.fixture()
def default_font():
    with mock.patch.object(fontmod, "find_font", return_value=None):
        return fontmod.load(size=32)


def alphas(pixels: tuple[int, int, bytes]) -> list[int]:
    return list(pixels[2][3::4])


def test_raster_has_antialiased_alpha(default_font):
    width, height, _data = default_font.rasterize("Hello")
    assert width > 0 and height > 0
    values = alphas(default_font.rasterize("Hello"))
    assert max(values) == 255
    assert any(0 < value < 255 for value in values)


def test_color_is_applied(default_font):
    _w, _h, data = default_font.rasterize("Hi", color=(255, 0, 0))
    opaque = [data[i : i + 4] for i in range(0, len(data), 4) if data[i + 3] > 0]
    assert opaque
    assert all(pixel[:3] == b"\xff\x00\x00" for pixel in opaque)


def test_alpha_scales_coverage(default_font):
    full = alphas(default_font.rasterize("Hello"))
    half = alphas(default_font.rasterize("Hello", alpha=0.5))
    assert max(half) == 128
    assert all(h <= f for h, f in zip(half, full, strict=True))


def test_measure_matches_rasterize(default_font):
    for text in ("Hello", "World", "gyp"):
        assert default_font.measure(text) == default_font.rasterize(text)[:2]


def test_empty_text_is_empty(default_font):
    assert default_font.rasterize("") == (0, 0, b"")
    assert default_font.measure("") == (0, 0)


def test_tracking_widens_text(default_font):
    normal = default_font.rasterize("Hello", tracking=0)[:2]
    spaced = default_font.rasterize("Hello", tracking=6)[:2]
    assert spaced[0] > normal[0]
    assert spaced[1] == normal[1]
    assert default_font.measure("Hello", tracking=6) == spaced


def test_stroke_enlarges_layout(default_font):
    plain = default_font.rasterize("Hi")[:2]
    stroked = default_font.rasterize("Hi", stroke_width=2)[:2]
    assert stroked[0] > plain[0]
    assert stroked[1] > plain[1]


def test_missing_font_path_raises():
    with pytest.raises(FontError):
        fontmod.load("/definitely/not/a/font.ttf")


def test_nonpositive_size_raises():
    with pytest.raises(FontError):
        fontmod.load(size=0)


def test_find_font_accepts_explicit_path(tmp_path):
    face = tmp_path / "custom.ttf"
    face.write_bytes(b"")
    assert fontmod.find_font(str(face)) == str(face)


def test_find_font_honours_env_override(tmp_path):
    face = tmp_path / "override.ttf"
    face.write_bytes(b"")
    found = fontmod.find_font(env={"CTX_FONT": str(face), "HOME": str(tmp_path)})
    assert found == str(face)


def test_find_font_unknown_family(tmp_path):
    assert fontmod.find_font("no-such-family-xyz", env={"HOME": str(tmp_path)}) is None


def test_raster_convenience_uses_default():
    with mock.patch.object(fontmod, "find_font", return_value=None):
        pixels = raster("A", size=24)
    assert pixels[0] > 0 and pixels[1] > 0
