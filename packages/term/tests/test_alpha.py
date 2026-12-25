"""Per-pixel alpha: source-over compositing, fades, flattening and layers."""

from __future__ import annotations

import pytest
from ctx.term.graphics import alpha


def pixel(buf: alpha.RGBA, x: int, y: int) -> tuple[int, int, int, int]:
    width, _height, data = buf
    i = (y * width + x) * 4
    return data[i], data[i + 1], data[i + 2], data[i + 3]


def solid(width: int, height: int, color: tuple[int, int, int, int]) -> alpha.RGBA:
    return alpha.blank(width, height, color)


def test_blank_and_zero_sizes():
    buf = alpha.blank(2, 2, (10, 20, 30, 40))
    assert buf[:2] == (2, 2)
    assert pixel(buf, 1, 1) == (10, 20, 30, 40)
    assert alpha.blank(0, 0) == (0, 0, b"")
    with pytest.raises(ValueError):
        alpha.blank(-1, 2)


def test_over_does_not_mutate_inputs_and_ignores_transparent_pixels():
    dst = solid(2, 2, (10, 10, 10, 255))
    src = solid(2, 2, (255, 0, 0, 0))
    before = dst
    out = alpha.over(dst, src)
    assert dst == before
    assert out == dst


def test_over_half_transparent_red_on_opaque_blue():
    dst = solid(1, 1, (0, 0, 255, 255))
    src = solid(1, 1, (255, 0, 0, 128))
    out = alpha.over(dst, src)
    r, g, b, a = pixel(out, 0, 0)
    assert (r, g, b, a) == (128, 0, 127, 255)

    scaled = alpha.over(dst, src, opacity=0.5)
    assert pixel(scaled, 0, 0) == (64, 0, 191, 255)


def test_over_combines_two_translucent_pixels():
    dst = solid(1, 1, (0, 0, 255, 128))
    src = solid(1, 1, (255, 0, 0, 128))
    r, g, b, a = pixel(alpha.over(dst, src), 0, 0)
    assert (r, g, b) == (170, 0, 84)
    assert a == 192


def test_over_clips_negative_and_overflow_offsets():
    dst = solid(4, 4, (0, 0, 0, 255))
    src = solid(2, 2, (255, 255, 255, 255))
    out = alpha.over(dst, src, x=-1, y=-1)
    assert pixel(out, 0, 0) == (255, 255, 255, 255)
    assert pixel(out, 1, 0) == (0, 0, 0, 255)
    assert pixel(out, 0, 1) == (0, 0, 0, 255)

    out = alpha.over(dst, src, x=3, y=3)
    assert pixel(out, 3, 3) == (255, 255, 255, 255)
    assert pixel(out, 2, 2) == (0, 0, 0, 255)


def test_over_fully_offscreen_is_a_noop():
    dst = solid(2, 2, (1, 2, 3, 255))
    src = solid(2, 2, (9, 9, 9, 255))
    assert alpha.over(dst, src, x=10, y=0) == dst
    assert alpha.over(dst, src, opacity=0.0) == dst


def test_fade_scales_alpha_only():
    src = solid(2, 1, (10, 20, 30, 200))
    half = alpha.fade(src, 0.5)
    assert pixel(half, 0, 0) == (10, 20, 30, 100)
    assert pixel(half, 1, 0) == (10, 20, 30, 100)
    assert pixel(alpha.fade(src, 1.0), 0, 0) == (10, 20, 30, 200)
    assert pixel(alpha.fade(src, 0.0), 0, 0) == (10, 20, 30, 0)


def test_flatten_blends_to_an_opaque_background():
    src = alpha.blank(3, 1)
    data = bytearray(src[2])
    data[0:4] = bytes((0, 0, 0, 0))
    data[4:8] = bytes((255, 0, 0, 128))
    data[8:12] = bytes((0, 255, 0, 255))
    flat = alpha.flatten((3, 1, bytes(data)), background=(0, 0, 200))
    assert pixel(flat, 0, 0) == (0, 0, 200, 255)
    assert pixel(flat, 1, 0) == (128, 0, 99, 255)
    assert pixel(flat, 2, 0) == (0, 255, 0, 255)


def test_tint_blends_rgb_and_preserves_alpha():
    src = solid(1, 1, (255, 0, 0, 77))
    assert pixel(alpha.tint(src, (0, 255, 0), 0.5), 0, 0) == (128, 128, 0, 77)
    assert pixel(alpha.tint(src, (0, 255, 0), 1.0), 0, 0) == (0, 255, 0, 77)
    assert pixel(alpha.tint(src, (0, 255, 0), 0.0), 0, 0) == (255, 0, 0, 77)


def test_layer_draw_fill_and_clear():
    layer = alpha.Layer(4, 4)
    layer.draw(solid(2, 2, (255, 0, 0, 255)), x=1, y=1)
    snap = layer.pixels
    assert pixel(snap, 1, 1) == (255, 0, 0, 255)
    assert pixel(snap, 0, 0) == (0, 0, 0, 0)

    layer.fill((0, 0, 255, 255), x=0, y=0, width=2, height=2)
    assert pixel(layer.pixels, 0, 0) == (0, 0, 255, 255)
    assert pixel(layer.pixels, 1, 1) == (0, 0, 255, 255)
    assert pixel(layer.pixels, 2, 2) == (255, 0, 0, 255)
    assert pixel(layer.pixels, 3, 3) == (0, 0, 0, 0)
    assert pixel(snap, 0, 0) == (0, 0, 0, 0)

    layer.clear()
    assert pixel(layer.pixels, 0, 0) == (0, 0, 0, 0)
    assert pixel(layer.pixels, 1, 1) == (0, 0, 0, 0)


def test_layer_draws_sprite_at_its_own_pose():
    layer = alpha.Layer(3, 3)
    sprite = alpha.Sprite(solid(1, 1, (255, 255, 255, 255)), x=2, y=1, opacity=0.5)
    layer.draw(sprite)
    assert pixel(layer.pixels, 2, 1) == (255, 255, 255, 128)
    assert pixel(layer.pixels, 1, 1) == (0, 0, 0, 0)


def test_layer_fill_clips_to_bounds():
    layer = alpha.Layer(2, 2)
    layer.fill((1, 2, 3, 255), x=-1, y=-1, width=10, height=10)
    assert pixel(layer.pixels, 0, 0) == (1, 2, 3, 255)
    assert pixel(layer.pixels, 1, 1) == (1, 2, 3, 255)
