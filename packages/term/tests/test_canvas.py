"""Canvas painter: absolute row writes and changed-row diffing."""

import pytest
from ctx.term import ansi
from ctx.term.canvas import Layer, Painter, compose


class TestPainter:
    def test_first_paint_writes_all_rows(self):
        p = Painter()
        out = p.paint(["a", "b", "c"], 10)
        # Three absolute-position writes; the caret is already hidden by
        # Terminal.enter(), so hiding it again would be a second mode change.
        assert out.count("\x1b[1;1H") == 1
        assert out.count(";1H") == 3
        assert "\x1b[?25l" not in out

    def test_second_identical_paint_writes_nothing(self):
        p = Painter()
        p.paint(["a", "b"], 10)
        # A frame that changed nothing is not a frame: an idle screen must cost
        # the terminal zero bytes, or every tick is a composite on a GPU one.
        assert p.paint(["a", "b"], 10) == ""

    def test_an_idle_caret_is_not_re_sent(self):
        p = Painter()
        p.paint(["a"], 10, cursor=(0, 2))
        assert p.paint(["a"], 10, cursor=(0, 2)) == ""
        moved = p.paint(["a"], 10, cursor=(0, 5))
        assert "\x1b[1;6H" in moved
        assert moved.count("\x1b[") == 3  # sync on, move, sync off

    def test_repaint_re_places_an_unmoved_caret(self):
        # Rows are written padded to the full width, so the last row write
        # leaves the cursor on its final cell. A frame that repainted a row has
        # to put the caret back even when it did not move, or the block viewer
        # cursor is dragged onto the footer's last character.
        p = Painter()
        p.paint(["a", "b"], 10, cursor=(0, 2))
        out = p.paint(["a", "B"], 10, cursor=(0, 2))
        assert "\x1b[2;1H" in out
        assert out.index("\x1b[1;3H") > out.index("\x1b[2;1H")

    def test_caret_is_clamped_inside_the_frame(self):
        p = Painter()
        out = p.paint(["a", "b"], 10, cursor=(5, 40))
        assert "\x1b[2;10H" in out
        assert "\x1b[6;41H" not in out

    def test_changed_row_rewritten(self):
        p = Painter()
        p.paint(["a", "b"], 10)
        out = p.paint(["a", "CHANGED"], 10)
        assert "\x1b[2;1H" in out
        assert "CHANGED" in out

    def test_resize_forces_full_repaint(self):
        p = Painter()
        p.paint(["a", "b"], 10)
        out = p.paint(["a", "b"], 20)
        assert "\x1b[1;1H" in out

    def test_cursor_position_emitted(self):
        p = Painter()
        out = p.paint(["row"], 10, cursor=(0, 2))
        assert "\x1b[1;3H" in out
        assert "\x1b[?25h" in out

    def test_rows_clipped_to_cols(self):
        p = Painter()
        out = p.paint(["x" * 50], 10)
        # Row content clipped to 10 cells then padded.
        assert "x" * 50 not in out

    def test_a_frame_is_an_atomic_repaint(self):
        p = Painter()
        out = p.paint(["a"], 10)
        # DEC 2026 around the whole frame: a GPU terminal presents the finished
        # rows instead of every cursor move as it arrives.
        assert out.startswith("\x1b[?2026h")
        assert out.endswith("\x1b[?2026l")

    def test_a_row_that_leaves_a_style_open_is_closed(self):
        # Rows are written at absolute positions, so a row that ends mid-style
        # lights the row written after it. The painter seals the row instead.
        out = Painter().paint(["\x1b[1mbold", "next"], 5)
        first = out.split("\x1b[2;1H")[0]
        assert first.endswith("\x1b[1mbold\x1b[0m ")

    def test_a_row_that_leaves_a_link_open_is_closed(self):
        out = Painter().paint(["\x1b]8;;https://a.test\x1b\\link", "next"], 6)
        first = out.split("\x1b[2;1H")[0]
        # The hyperlink is closed at the end of the row, or the row below would
        # be clickable.
        assert "link\x1b]8;;\x1b\\\x1b[0m" in first

    def test_a_row_that_closes_what_it_opened_is_not_touched(self):
        for row in ("\x1b[1mbold\x1b[0m", "\x1b[31mred\x1b[39m", "plain", ""):
            out = Painter().paint([row], 12)
            assert "\x1b[0m\x1b[0m" not in out
            assert out.count("\x1b[0m") <= 1
        assert out.count("\x1b[?2026h") == 1

    def test_cursor_visibility_is_a_transition(self):
        # Shown once when a caret appears, hidden once when it goes away, and
        # never re-asserted in between: a DECSET nobody acted on is still a
        # repaint on a GPU terminal.
        p = Painter()
        assert "\x1b[?25h" in p.paint(["a"], 10, cursor=(0, 0))
        assert "\x1b[?25h" not in p.paint(["b"], 10, cursor=(0, 1))
        assert "\x1b[?25l" in p.paint(["b"], 10)
        assert "\x1b[?25l" not in p.paint(["c"], 10)


class TestRowGuard:
    """The last-resort guard: a row can never carry a live terminal command."""

    def test_control_characters_never_reach_the_frame(self):
        p = Painter()
        out = p.paint(["a\x1b[2Jb\x07c\x00d\re\x1b]0;pwn\x07"], 40)
        assert "\x1b[2J" not in out
        assert "\x07" not in out and "\x00" not in out and "\r" not in out
        assert "abcde" in out

    def test_a_row_cannot_smuggle_a_newline(self):
        # One row paint is one row: an embedded line break would scroll the
        # frame out from under the composer.
        p = Painter()
        out = p.paint(["one\ntwo"], 10)
        assert "\n" not in out
        assert out.count(";1H") == 1
        assert "onetwo" in out

    def test_deliberate_styling_survives(self):
        p = Painter()
        out = p.paint(["\x1b[31mred\x1b[0m"], 20)
        assert "\x1b[31mred\x1b[0m" in out

    def test_deliberate_link_survives(self):
        p = Painter()
        row = "\x1b]8;;https://x.com\x1b\\link\x1b]8;;\x1b\\"
        assert "\x1b]8;;https://x.com\x1b\\link\x1b]8;;\x1b\\" in p.paint([row], 20)


class TestGhostRows:
    """A shorter frame clears the rows it no longer owns."""

    def test_shrink_clears_the_dropped_rows(self):
        p = Painter()
        p.paint(["a", "b", "c"], 5)
        out = p.paint(["a"], 5)
        assert "\x1b[2;1H\x1b[K" in out
        assert "\x1b[3;1H\x1b[K" in out

    def test_the_frame_after_a_shrink_is_quiet(self):
        p = Painter()
        p.paint(["a", "b", "c"], 5)
        p.paint(["a"], 5)
        assert p.paint(["a"], 5) == ""

    def test_grow_then_shrink_again(self):
        p = Painter()
        p.paint(["a"], 5)
        out = p.paint(["a", "b"], 5)
        assert "b" in out
        out = p.paint(["a"], 5)
        assert "\x1b[2;1H\x1b[K" in out
        assert p.paint(["a"], 5) == ""

    def test_shrink_to_zero_height(self):
        p = Painter()
        p.paint(["a", "b"], 5)
        out = p.paint([], 5)
        assert "\x1b[1;1H\x1b[K" in out and "\x1b[2;1H\x1b[K" in out
        assert p.paint([], 5) == ""


# -- frozen output -----------------------------------------------------------
#
# Whole painter lifetimes, not single calls: a frame's bytes depend on the one
# before it (quiet frames, the caret it left behind, rows the previous frame
# owned), so a sequence is the only honest fixture. Recorded at 58afb25c; the
# escapes are compared byte for byte, which is what a terminal sees.

CANVAS_SCRIPTS = {
    "first_frame": [(["alpha", "beta", "gamma"], 12, None)],
    "quiet_frame": [(["alpha", "beta"], 10, None), (["alpha", "beta"], 10, None)],
    "one_dirty_row": [
        (["alpha", "beta", "gamma"], 10, None),
        (["alpha", "BETA", "gamma"], 10, None),
        (["alpha", "BETA", "gamma"], 10, None),
        (["alpha", "BETA!", "gamma"], 10, None),
    ],
    "identical_fit": [(["alpha     ", "beta"], 10, None), (["alpha", "beta"], 10, None)],
    "shorter_frame": [(["a", "b", "c", "d"], 8, None), (["a", "b"], 8, None)],
    "longer_frame": [(["a", "b"], 8, None), (["a", "b", "c"], 8, None)],
    "resize": [
        (["abcdefghij", "klm"], 10, None),
        (["abcdefghij", "klm"], 6, None),
        (["abcdefghij", "klm"], 14, None),
    ],
    "caret": [
        (["alpha", "beta"], 10, (0, 2)),
        (["alpha", "beta"], 10, (0, 2)),
        (["alpha", "beta"], 10, (1, 7)),
        (["alpha", "beta"], 10, None),
        (["alpha", "beta"], 10, (9, 99)),
    ],
    "wide_and_styled": [(["\x1b[1m世界\x1b[0m hello", "─│┼ · ×", "tab\there"], 14, (1, 3))],
    "guarded_rows": [
        (
            [
                "ok",
                "bad\x07row",
                "esc\x1b[2Jhere",
                "link\x1b]8;;https://a.test\x1b\\x\x1b]8;;\x1b\\",
            ],
            30,
            None,
        )
    ],
    "empty_and_padding": [(["", "x", ""], 5, (2, 0))],
}

CANVAS_OUTPUTS = {
    "first_frame": [
        ("\x1b[?2026h\x1b[1;1Halpha       \x1b[2;1Hbeta        \x1b[3;1Hgamma       \x1b[?2026l")
    ],
    "quiet_frame": [("\x1b[?2026h\x1b[1;1Halpha     \x1b[2;1Hbeta      \x1b[?2026l"), ""],
    "one_dirty_row": [
        ("\x1b[?2026h\x1b[1;1Halpha     \x1b[2;1Hbeta      \x1b[3;1Hgamma     \x1b[?2026l"),
        "\x1b[?2026h\x1b[2;1HBETA      \x1b[?2026l",
        "",
        "\x1b[?2026h\x1b[2;1HBETA!     \x1b[?2026l",
    ],
    "identical_fit": [("\x1b[?2026h\x1b[1;1Halpha     \x1b[2;1Hbeta      \x1b[?2026l"), ""],
    "shorter_frame": [
        (
            "\x1b[?2026h\x1b[1;1Ha       \x1b[2;1Hb       \x1b[3;1Hc  "
            "     \x1b[4;1Hd       \x1b[?2026l"
        ),
        ("\x1b[?2026h\x1b[1;1Ha       \x1b[2;1Hb       \x1b[3;1H\x1b[K\x1b[4;1H\x1b[K\x1b[?2026l"),
    ],
    "longer_frame": [
        "\x1b[?2026h\x1b[1;1Ha       \x1b[2;1Hb       \x1b[?2026l",
        ("\x1b[?2026h\x1b[1;1Ha       \x1b[2;1Hb       \x1b[3;1Hc       \x1b[?2026l"),
    ],
    "resize": [
        "\x1b[?2026h\x1b[1;1Habcdefghij\x1b[2;1Hklm       \x1b[?2026l",
        "\x1b[?2026h\x1b[1;1Habcdef\x1b[2;1Hklm   \x1b[?2026l",
        ("\x1b[?2026h\x1b[1;1Habcdefghij    \x1b[2;1Hklm           \x1b[?2026l"),
    ],
    "caret": [
        ("\x1b[?2026h\x1b[1;1Halpha     \x1b[2;1Hbeta      \x1b[?25h\x1b[1;3H\x1b[?2026l"),
        "",
        "\x1b[?2026h\x1b[2;8H\x1b[?2026l",
        "\x1b[?2026h\x1b[?25l\x1b[?2026l",
        "\x1b[?2026h\x1b[?25h\x1b[2;10H\x1b[?2026l",
    ],
    "wide_and_styled": [
        (
            "\x1b[?2026h\x1b[1;1H\x1b[1m世界\x1b[0m hello    \x1b[2;1H"
            "─│┼ · ×       \x1b[3;1Htab\there  \x1b[?25h\x1b[2;4H"
            "\x1b[?2026l"
        )
    ],
    "guarded_rows": [
        (
            "\x1b[?2026h\x1b[1;1Hok                            \x1b[2;1"
            "Hbadrow                        \x1b[3;1Heschere           "
            "            \x1b[4;1Hlink\x1b]8;;https://a.test\x1b\\x\x1b"
            "]8;;\x1b\\                         \x1b[?2026l"
        )
    ],
    "empty_and_padding": [
        ("\x1b[?2026h\x1b[1;1H     \x1b[2;1Hx    \x1b[3;1H     \x1b[?25h\x1b[3;1H\x1b[?2026l")
    ],
}


class TestFrozenFrames:
    """Every frame sequence produces exactly the bytes the baseline produced."""

    @pytest.mark.parametrize("name", sorted(CANVAS_SCRIPTS))
    def test_sequence_matches_baseline(self, name):
        painter = Painter()
        produced = [
            painter.paint(rows, cols, cursor) for rows, cols, cursor in CANVAS_SCRIPTS[name]
        ]
        assert produced == CANVAS_OUTPUTS[name]


class TestComposeClippingWidths:
    """A composed row is always exactly the frame width, whatever glyphs the
    layers carry and however they are cut at the frame edges."""

    @pytest.mark.parametrize(
        "source",
        [
            "👩️本\u200d",
            "❤\x1b[0m💻éé\x1b[31m\u200d",
            "\u200d\u200d👩b️️❤本",
            "\t本本  ",
            "a\u200d本",
        ],
    )
    def test_cut_windows_keep_the_frame_width(self, source):
        for cols in (1, 2, 3, 5, 9, 13):
            for x in (-3, -1, 0, 2, 5):
                for opaque in (True, False):
                    frame = compose(
                        [Layer([" " * cols]), Layer([source], x=x, y=0, opaque=opaque)], cols, 1
                    )
                    assert ansi.width(frame[0]) == cols, (source, cols, x, opaque, frame[0])

    def test_a_windowed_layer_closes_its_open_style(self):
        frame = compose([Layer(["plain text"]), Layer(["\x1b[31mAB"], x=2, y=0)], 12)
        assert frame[0] == "pl\x1b[31mAB\x1b[0mn text  "

    def test_style_is_reopened_after_a_straddled_wide_glyph(self):
        frame = compose([Layer(["\x1b[31m日本"], x=-1, y=0)], 3, 1)
        assert "\x1b[31m本" in frame[0]
        assert ansi.width(frame[0]) == 3


def test_zero_height_frame_never_places_a_cursor():
    out = Painter().paint([], 5, cursor=(0, 0))
    assert "\x1b[0;" not in out
    assert "\x1b[?25h" not in out
