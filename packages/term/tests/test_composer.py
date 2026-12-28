"""The neutral composer: wrapping, caret placement, paging and editing."""

from __future__ import annotations

from ctx.term import ansi
from ctx.term.composer import Composer, caret, clamp, render, window, wrap


class TestWrapInput:
    def test_short_text_one_row(self):
        assert wrap("hello", 20) == [(0, 5)]

    def test_newline_splits(self):
        assert wrap("ab\ncd", 20) == [(0, 2), (3, 5)]

    def test_wraps_at_width(self):
        # usable = cols - indent = 4
        assert wrap("aaaabbbb", 6) == [(0, 4), (4, 8)]

    def test_custom_indent_widens_the_usable_area(self):
        assert wrap("aaaabbbb", 10, indent=0) == [(0, 8)]

    def test_zwj_family_stays_on_one_row(self):
        family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
        assert ansi.width(family) == 2
        # usable = 4: the cluster takes two cells, not five code points.
        assert wrap(family, 6) == [(0, 5)]

    def test_vs16_heart_is_two_cells(self):
        assert wrap("\u2764\ufe0f", 6) == [(0, 2)]
        assert wrap("abc\u2764\ufe0f", 6) == [(0, 3), (3, 5)]

    def test_skin_tone_modifier_rides_the_base(self):
        assert wrap("\U0001f44d\U0001f3fd", 6) == [(0, 2)]
        assert wrap("ab\U0001f44d\U0001f3fdcd", 6) == [(0, 4), (4, 6)]

    def test_flag_grapheme_is_one_cluster(self):
        assert wrap("\U0001f1ef\U0001f1f5", 6) == [(0, 2)]

    def test_caret_agrees_with_render_rows_for_graphemes(self):
        for text, cols in (
            ("\U0001f468\u200d\U0001f469\u200d\U0001f467", 6),
            ("abc\u2764\ufe0f", 6),
            ("ab\U0001f44d\U0001f3fdcd", 6),
            ("\U0001f1ef\U0001f1f5x", 5),
        ):
            for cursor in range(len(text) + 1):
                row, col = caret(text, cursor, cols)
                rows, caret_row, caret_col = render(text, cursor, cols, 3)
                assert (row, col) == (caret_row, caret_col)
                assert ansi.width(ansi.strip_ansi(rows[row])) <= cols


class TestCursorVisual:
    def test_start_of_text(self):
        assert caret("hi", 0, 20) == (0, 2)

    def test_after_chars(self):
        assert caret("hi", 2, 20) == (0, 4)

    def test_second_row(self):
        row, _col = caret("ab\ncd", 4, 20)
        assert row == 1


class TestComposerWindow:
    def test_fits_returns_zero_scroll(self):
        total, _caret, first = window("hi", 1, 20, 3)
        assert (total, _caret, first) == (1, 0, 0)

    def test_overflow_scrolls_to_caret(self):
        text = "\n".join("x" for _ in range(10))
        total, _caret, first = window(text, len(text) - 1, 20, 3)
        assert total == 10
        assert first > 0


class TestComposerRows:
    def test_single_row(self):
        rows, caret_row, caret_col = render("hi", 2, 20, 1)
        assert rows == ["❯ hi"]
        assert (caret_row, caret_col) == (0, 4)

    def test_custom_prompt(self):
        rows, caret_row, caret_col = render("hi", 2, 20, 1, prompt="⌕ ")
        assert rows[0].startswith("⌕ ")
        assert (caret_row, caret_col) == (0, 4)

    def test_secret_masks_but_keeps_the_caret(self):
        rows, _caret_row, caret_col = render("hunter2", 7, 20, 1, secret=True)
        assert "•" * 7 in rows[0]
        assert "hunter2" not in rows[0]
        assert caret_col == 9

    def test_scroll_pins_the_window_and_hides_a_far_caret(self):
        text = "\n".join("x" for _ in range(10))
        rows, caret_row, _caret_col = render(text, 0, 20, 3, scroll=7)
        assert len(rows) == 3
        assert caret_row < 0  # the caret is above the pinned window

    def test_fills_the_row_budget(self):
        rows, _row, _col = render("hi", 2, 20, 3)
        assert len(rows) == 3
        assert rows[1] == "" and rows[2] == ""


class TestComposerEditing:
    def test_insert_moves_the_caret(self):
        c = Composer()
        c.insert("abc")
        assert (c.text, c.cursor) == ("abc", 3)
        c.move(-3)
        c.insert("X")
        assert (c.text, c.cursor) == ("Xabc", 1)

    def test_split_at_cursor(self):
        c = Composer("hello world", 5)
        assert c.split_at_cursor() == ("hello", " world")

    def test_backspace_and_delete(self):
        c = Composer("abc", 1)
        assert c.backspace() is True
        assert (c.text, c.cursor) == ("bc", 0)
        assert c.backspace() is False
        assert c.delete() is True
        assert c.text == "c"

    def test_line_movement(self):
        c = Composer("ab\ncd", 4)
        assert c.line_start() is True
        assert c.cursor == 3
        assert c.line_end() is True
        assert c.cursor == 5

    def test_word_movement(self):
        c = Composer("hello world", 11)
        assert c.word_left() is True
        assert c.cursor == 6
        assert c.word_right() is True
        assert c.cursor == 11

    def test_submit_records_history_and_clears(self):
        c = Composer()
        c.insert("first")
        assert c.submit() == "first"
        assert (c.text, c.cursor) == ("", 0)
        assert c.history == ["first"]

    def test_blank_submit_is_not_history(self):
        c = Composer("   ")
        c.submit()
        assert c.history == []

    def test_no_duplicate_consecutive_history(self):
        c = Composer()
        for _ in range(2):
            c.set("same")
            c.submit()
        assert c.history == ["same"]

    def test_history_walk_restores_the_draft(self):
        c = Composer()
        for prompt in ("one", "two"):
            c.set(prompt)
            c.submit()
        c.insert("draft")
        assert c.history_prev() is True
        assert c.text == "two"
        assert c.history_prev() is True
        assert c.text == "one"
        assert c.history_prev() is False
        assert c.history_next() is True
        assert c.text == "two"
        assert c.history_next() is True
        assert c.text == "draft"


def _ten_lines() -> Composer:
    composer = Composer()
    composer.set("\n".join(f"line{i}" for i in range(10)))
    return composer


class TestComposerScrolling:
    def test_rows_follow_the_caret_by_default(self):
        c = _ten_lines()
        rows, caret_row, _col = c.rows(20, 3)
        assert rows == ["  line7", "  line8", "  line9"]
        assert caret_row == 2
        assert c.scroll == 7
        assert c.scroll.pinned is False

    def test_scroll_up_pins_the_window(self):
        c = _ten_lines()
        c.rows(20, 3)
        assert c.scroll.up(2) == 5  # dims remembered from rows()
        rows, caret_row, _col = c.rows(20, 3)
        assert rows[0] == "  line5"
        assert caret_row >= 3  # caret is below the pinned window
        assert c.scroll.pinned is True

    def test_edit_unpins_and_refollows(self):
        c = _ten_lines()
        c.rows(20, 3)
        c.scroll.top()
        assert c.scroll.pinned is True
        c.move(-1)
        assert c.scroll.pinned is False
        rows, _caret, _col = c.rows(20, 3)
        assert rows[-1] == "  line9"

    def test_assigning_scroll_pins(self):
        c = _ten_lines()
        c.scroll = 2
        assert c.scroll.pinned is True
        assert c.scroll == 2
        c.scroll = 0
        assert c.scroll == 0
        rows, caret_row, _col = c.rows(20, 3)
        assert rows[0] == "❯ line0"
        assert caret_row > 2

    def test_page_and_bounds(self):
        c = _ten_lines()
        c.rows(20, 3)
        assert c.scroll.page.up() == 4
        assert c.scroll.page.down() == 7
        assert c.scroll.down(99) == 7  # clamped to the last window
        assert c.scroll.up(99) == 0
        assert c.scroll.bottom() == 7

    def test_scroll_methods_take_explicit_dimensions(self):
        c = _ten_lines()
        assert c.scroll.down(3, 20, 3) == 3
        assert c.scroll.follow(20, 3) == 7
        assert c.scroll.pinned is False

    def test_reveal_respects_pin(self):
        c = _ten_lines()
        c.scroll.top()
        assert c.scroll.reveal(20, 3) == 0
        c.scroll.follow(20, 3)
        assert c.scroll.reveal(20, 3) == 7

    def test_clamp_scroll_function(self):
        text = "\n".join("x" for _ in range(4))
        assert clamp(text, 20, 2, 99) == 2
        assert clamp(text, 20, 2, -1) == 0

    def test_scrollbar_marks_hidden_rows(self):
        c = _ten_lines()
        c.cursor = 0
        rows, _caret, _col = c.rows(10, 2, scrollbar=True)
        assert rows[0].startswith("❯ line0")
        assert rows[-1].endswith("▼")
        c.scroll.bottom(10, 2)
        rows, _caret, _col = c.rows(10, 2, scrollbar=True)
        assert rows[0].endswith("▲")

    def test_move_visual_row_keeps_column(self):
        c = Composer("ab\ncdef\ngh", 1)
        assert c.move_row(1, 20) is True
        assert c.cursor == 4  # one cell into "cdef"
        assert c.move_row(1, 20) is True
        assert c.cursor == 9  # after the first cell of "gh"
        assert c.move_row(1, 20) is False
        assert c.move_row(-2, 20) is True
        assert c.cursor == 1

    def test_render_and_rows_wrap_the_buffer_once_per_frame(self, monkeypatch):
        from ctx.term import composer as composer_mod

        calls: list[str] = []
        real = composer_mod.wrap

        def counting(text, *args, **kwargs):
            calls.append(text)
            return real(text, *args, **kwargs)

        monkeypatch.setattr(composer_mod, "wrap", counting)
        text = "word " * 120
        composer_mod.render(text, len(text), 60, 6)
        assert len(calls) == 1
        calls.clear()
        c = Composer(text)
        c.cursor = len(text)
        c.rows(60, 6)
        assert len(calls) == 1
        c.scroll.up(60, 6)
        calls.clear()
        c.rows(60, 6)
        assert len(calls) == 1

    def test_clear_resets_scroll(self):
        c = _ten_lines()
        c.scroll.bottom(20, 3)
        c.clear()
        assert (c.scroll, c.scroll.pinned) == (0, False)
