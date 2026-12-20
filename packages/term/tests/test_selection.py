"""Viewport selection: the drag corners, the copied text, and the overlay."""

from __future__ import annotations

import timeit

from ctx.term import ansi
from ctx.term.viewport import Selection, Viewport


class RowBlock:
    kind = "row"

    def __init__(self, lines: list[str]) -> None:
        self.lines = list(lines)

    def rows(self, width: int) -> list[str]:
        return list(self.lines)

    def parts(self) -> tuple:
        return ()

    def cacheable(self) -> bool:
        return True

    def signature(self) -> tuple:
        return (tuple(self.lines),)


def view(lines: list[str], *, width: int = 40, height: int = 20) -> Viewport:
    vp = Viewport()
    vp.add(RowBlock(lines))
    vp.visible(width, height)
    return vp


class TestSelectedText:
    def test_single_row(self):
        vp = view(["Hello world"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 5)
        assert vp.selection.selected_text() == "Hello"

    def test_single_row_from_the_middle(self):
        vp = view(["Hello world"])
        vp.selection.begin(0, 6)
        vp.selection.extend_to(0, 11)
        assert vp.selection.selected_text() == "world"

    def test_multi_row(self):
        vp = view(["one", "two", "three"])
        vp.selection.begin(0, 1)
        vp.selection.extend_to(1, 2)
        assert vp.selection.selected_text() == "ne\ntw"

    def test_multi_row_through_the_end(self):
        vp = view(["one", "two"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(1, 3)
        assert vp.selection.selected_text() == "one\ntwo"

    def test_backwards_drag(self):
        vp = view(["abc", "defgh"])
        vp.selection.begin(1, 3)
        vp.selection.extend_to(0, 2)
        assert vp.selection.anchor == (1, 3)
        assert vp.selection.cursor == (0, 2)
        assert vp.selection.span == ((0, 2), (1, 3))
        assert vp.selection.selected_text() == "c\ndef"

    def test_across_blocks(self):
        vp = Viewport()
        vp.add(RowBlock(["alpha"]))
        vp.add(RowBlock(["beta"]))
        vp.visible(40, 10)
        vp.selection.begin(0, 2)
        vp.selection.extend_to(1, 2)
        assert vp.selection.selected_text() == "pha\nbe"

    def test_wrapped_line_joins_without_a_newline(self):
        prose = "The quick brown fox jumps over the lazy dog"
        vp = view(ansi.wrap(prose, 10), width=10)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(3, 9)
        assert vp.selection.selected_text() == "The quick brown fox jumps over the lazy"

    def test_wrapped_url_copies_flush(self):
        url = "https://example.com/a/very/long/path/that/keeps/going?with=query"
        rows = ansi.hard_wrap(url, 20)
        vp = view(rows, width=20)
        last = rows[-1]
        vp.selection.begin(0, 0)
        vp.selection.extend_to(len(rows) - 1, ansi.width(last))
        assert vp.selection.selected_text() == url

    def test_a_short_row_keeps_its_newline(self):
        vp = view(["short", "next line"], width=40)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(1, 9)
        assert vp.selection.selected_text() == "short\nnext line"

    def test_wrapped_list_item_stays_one_line(self):
        rows = ["\x1b[38;5;245m• \x1b[0mone two three", "  four"]
        vp = view(rows, width=15)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(1, 6)
        assert vp.selection.selected_text() == "• one two three four"

    def test_a_drawn_frame_is_not_a_wrap(self):
        rows = ["─ py ─────────", "def f(x):", "──────────────"]
        vp = view(rows, width=14)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(2, 14)
        assert vp.selection.selected_text() == "─ py ─────────\ndef f(x):\n──────────────"

    def test_markdown_list_copies_one_item_per_line(self):
        from ctx.term import markdown

        rows = markdown.render("- one two three four\n- five six seven eight", 15)
        vp = view(rows, width=15)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(len(rows) - 1, ansi.width(rows[-1]))
        assert vp.selection.selected_text() == "• one two three four\n• five six seven eight"

    def test_cjk_across_a_wrap(self):
        text = "你好世界，这是一个测试。"
        vp = view(ansi.wrap(text, 12), width=12)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(len(vp.lines(12)) - 1, 11)
        assert vp.selection.selected_text() == text

    def test_wide_glyph_on_an_edge_comes_whole(self):
        vp = view(["你好世界"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 4)
        assert vp.selection.selected_text() == "你好"

    def test_wide_glyph_straddling_the_left_edge_is_outside(self):
        vp = view(["你好世界"])
        vp.selection.begin(0, 1)
        vp.selection.extend_to(0, 3)
        assert vp.selection.selected_text() == "好"

    def test_emoji_with_its_variation_selector(self):
        vp = view(["a❤️b"])
        vp.selection.begin(0, 1)
        vp.selection.extend_to(0, 2)
        assert vp.selection.selected_text() == "❤️"

    def test_zwj_emoji_is_never_split(self):
        family = "👨\u200d👩\u200d👧"
        vp = view([f"a{family}b"])
        vp.selection.begin(0, 1)
        vp.selection.extend_to(0, 2)
        assert vp.selection.selected_text() == family

    def test_styling_is_stripped(self):
        vp = view(["\x1b[31mred\x1b[0m and \x1b[1mbold\x1b[0m"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 12)
        assert vp.selection.selected_text() == "red and bold"

    def test_trailing_blanks_are_trimmed(self):
        vp = view(["text    "])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 10)
        assert vp.selection.selected_text() == "text"

    def test_click_without_a_drag_selects_nothing(self):
        vp = view(["hello"])
        assert vp.selection.begin(0, 2) is True
        assert vp.selection.active is False
        assert vp.selection.selected_text() == ""

    def test_clearing(self):
        vp = view(["hello"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 3)
        assert vp.selection.active is True
        vp.selection.clear()
        assert vp.selection.active is False
        assert vp.selection.anchor is None and vp.selection.cursor is None
        assert vp.selection.selected_text() == ""

    def test_to_is_extend_to(self):
        vp = view(["hello"])
        vp.selection.begin(0, 0)
        vp.selection.to(0, 5)
        assert vp.selection.selected_text() == "hello"

    def test_a_long_selection_copies_cheaply(self):
        """A copy strips each row once: 190 rows must not cost a second each."""
        lines = [f"row {index}: " + "word " * 15 for index in range(190)]
        vp = view(lines, width=100, height=190)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(189, 100)
        assert vp.selection.selected_text().count("\n") == 189

        runs = 20
        elapsed = timeit.timeit(vp.selection.selected_text, number=runs)
        per_call_ms = elapsed / runs * 1000
        assert per_call_ms < 5.0, f"copying 190 rows took {per_call_ms:.2f} ms"

    def test_viewport_clear_drops_the_selection(self):
        vp = view(["hello"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 5)
        vp.clear()
        assert vp.selection.active is False


class TestCoordinates:
    def test_begin_on_blank_padding_fails(self):
        vp = view(["only"])
        assert vp.selection.begin(5, 0) is False
        assert vp.selection.active is False

    def test_extend_before_begin_fails(self):
        vp = view(["only"])
        assert vp.selection.extend_to(0, 1) is False

    def test_drag_past_the_last_row_clamps(self):
        vp = view(["one", "two"])
        vp.selection.begin(0, 0)
        assert vp.selection.extend_to(19, 0) is True
        assert vp.selection.selected_text() == "one\ntwo"

    def test_selection_holds_its_text_across_a_scroll(self):
        vp = Viewport()
        for i in range(40):
            vp.add(RowBlock([f"row{i}"]))
        vp.visible(20, 10)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(3, 4)
        picked = vp.selection.selected_text()
        vp.scroll.by(9, 20, 10)
        assert vp.selection.selected_text() == picked

    def test_click_lands_on_the_block_under_it(self):
        vp = Viewport()
        first, second = RowBlock(["a", "b"]), RowBlock(["c"])
        vp.add(first)
        vp.add(second)
        vp.visible(20, 6)
        found = vp.hit_test(2, 0)
        assert found is not None
        block, local_row, local_col = found
        assert block is second and local_row == 0 and local_col == 0


class TestHighlight:
    def test_only_selected_rows_are_reversed(self):
        vp = view(["first", "second", "third"])
        vp.selection.begin(1, 0)
        vp.selection.extend_to(1, 6)
        out = vp.selection.highlight(vp.visible(40, 10))
        assert ansi.REVERSE not in out[0]
        assert ansi.REVERSE in out[1]
        assert ansi.REVERSE not in out[2]

    def test_row_widths_are_preserved(self):
        rows = ["\x1b[32mgreen 宽字\x1b[0m a long row here", "plain 你好世界 row"]
        vp = view(rows)
        vp.selection.begin(0, 3)
        vp.selection.extend_to(1, 9)
        shown = vp.visible(40, 10)
        out = vp.selection.highlight(shown)
        assert [ansi.width(row) for row in out] == [ansi.width(row) for row in shown]
        assert all(ansi.width(row) <= 40 for row in out)

    def test_wide_glyph_is_not_split(self):
        vp = view(["你好世界"])
        vp.selection.begin(0, 1)
        vp.selection.extend_to(0, 3)
        out = vp.selection.highlight(vp.visible(40, 10))
        marked = ansi.strip_ansi(out[0])
        assert out[0] == f"你{ansi.REVERSE}好{ansi.REVERSE_OFF}世界"
        assert ansi.width(marked) == ansi.width("你好世界")

    def test_existing_colour_survives(self):
        vp = view(["\x1b[31mred and more\x1b[0m"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 3)
        out = vp.selection.highlight(vp.visible(40, 10))
        assert out[0].startswith("\x1b[31m")
        assert "\x1b[31m" in out[0] and out[0].endswith("\x1b[0m")
        assert ansi.strip_ansi(out[0]) == "red and more"

    def test_highlight_follows_the_window_after_scrolling(self):
        vp = Viewport()
        for i in range(40):
            vp.add(RowBlock([f"row{i}"]))
        vp.visible(20, 10)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(1, 4)
        picked = vp.selection.span
        assert picked is not None
        vp.scroll.by(20, 20, 10)
        shown = vp.visible(20, 10)
        out = vp.selection.highlight(shown)
        reversed_rows = [row for row in out if ansi.REVERSE in row]
        assert len(reversed_rows) == (picked[1][0] - picked[0][0] + 1)

    def test_highlight_accepts_the_whole_transcript(self):
        vp = view(["aaa", "bbb", "ccc"])
        vp.selection.begin(0, 0)
        vp.selection.extend_to(2, 3)
        out = vp.selection.highlight(vp.lines(40))
        assert all(ansi.REVERSE in row for row in out)

    def test_inactive_selection_leaves_rows_alone(self):
        vp = view(["aaa"])
        rows = vp.visible(40, 6)
        assert vp.selection.highlight(rows) == rows


class TestSelectionOverRows:
    """``Selection.for_rows``: a pane painted from its own list of rows."""

    def test_single_row(self):
        sel = Selection.for_rows(["Hello world"])
        assert sel.begin(0, 0) is True
        assert sel.extend_to(0, 5) is True
        assert sel.selected_text() == "Hello"

    def test_multi_row(self):
        sel = Selection.for_rows(["one", "two", "three"])
        sel.begin(0, 1)
        sel.extend_to(2, 3)
        assert sel.selected_text() == "ne\ntwo\nthr"

    def test_backwards_drag(self):
        sel = Selection.for_rows(["abc", "defgh"])
        sel.begin(1, 3)
        sel.extend_to(0, 2)
        assert sel.anchor == (1, 3)
        assert sel.cursor == (0, 2)
        assert sel.span == ((0, 2), (1, 3))
        assert sel.selected_text() == "c\ndef"

    def test_a_blank_row_copies_as_a_newline(self):
        sel = Selection.for_rows(["top", "", "bottom"])
        sel.begin(0, 0)
        sel.extend_to(2, 6)
        assert sel.selected_text() == "top\n\nbottom"

    def test_wide_glyph_on_an_edge_comes_whole(self):
        sel = Selection.for_rows(["你好世界"])
        sel.begin(0, 0)
        sel.extend_to(0, 4)
        assert sel.selected_text() == "你好"
        sel.begin(0, 1)
        sel.extend_to(0, 3)
        assert sel.selected_text() == "好"

    def test_emoji_edges(self):
        family = "👨\u200d👩\u200d👧"
        sel = Selection.for_rows([f"a{family}b"])
        sel.begin(0, 1)
        sel.extend_to(0, 2)
        assert sel.selected_text() == family
        other = Selection.for_rows(["a❤️b"])
        other.begin(0, 1)
        other.extend_to(0, 2)
        assert other.selected_text() == "❤️"

    def test_dragging_past_the_last_row_clamps(self):
        sel = Selection.for_rows(["one", "two"])
        sel.begin(0, 0)
        assert sel.extend_to(19, 0) is True
        assert sel.selected_text() == "one\ntwo"

    def test_begin_off_the_rows_fails(self):
        sel = Selection.for_rows(["only"])
        assert sel.begin(1, 0) is False
        assert sel.begin(0, -1) is False
        assert sel.active is False
        assert sel.extend_to(0, 1) is False

    def test_styling_is_stripped(self):
        sel = Selection.for_rows(["\x1b[31mred\x1b[0m and \x1b[1mbold\x1b[0m"])
        sel.begin(0, 0)
        sel.extend_to(0, 12)
        assert sel.selected_text() == "red and bold"

    def test_the_rows_list_is_read_live(self):
        rows = ["one"]
        sel = Selection.for_rows(rows)
        rows[:] = ["one", "two"]
        sel.begin(0, 0)
        assert sel.extend_to(1, 3) is True
        assert sel.selected_text() == "one\ntwo"

    def test_highlight_keeps_every_row_the_input_width(self):
        rows = ["\x1b[32mgreen 宽字\x1b[0m a long row here", "plain 你好世界 row"]
        sel = Selection.for_rows(rows)
        sel.begin(0, 3)
        sel.extend_to(1, 9)
        out = sel.highlight(list(rows))
        assert len(out) == len(rows)
        assert [ansi.width(row) for row in out] == [ansi.width(row) for row in rows]
        assert ansi.strip_ansi(out[0]) == ansi.strip_ansi(rows[0])

    def test_highlight_leaves_unselected_rows_alone(self):
        rows = ["first", "second", "third"]
        sel = Selection.for_rows(rows)
        sel.begin(1, 0)
        sel.extend_to(1, 6)
        out = sel.highlight(list(rows))
        assert ansi.REVERSE not in out[0]
        assert ansi.REVERSE in out[1]
        assert ansi.REVERSE not in out[2]

    def test_agrees_with_the_viewport_path(self):
        lines = ["a red apple 宽字 ok", "second line", "third 行 line", "emoji ❤️ row"]
        vp = Viewport()
        vp.add(RowBlock(lines))
        painted = vp.visible(40, len(lines) + 1)[:-1]
        by_rows = Selection.for_rows(vp.lines(40))
        drags = [((0, 0), (1, 5)), ((1, 2), (0, 4)), ((2, 0), (3, 20)), ((0, 3), (3, 1))]
        for start, end in drags:
            for sel in (vp.selection, by_rows):
                sel.clear()
                sel.begin(*start)
                sel.extend_to(*end)
            assert by_rows.span == vp.selection.span
            assert by_rows.selected_text() == vp.selection.selected_text()
            assert by_rows.highlight(list(painted)) == vp.selection.highlight(list(painted))


def searched(lines: list[str], query: str, *, width: int = 40, height: int = 10) -> Viewport:
    vp = Viewport()
    vp.add(RowBlock(lines))
    vp.visible(width, height)
    vp.set_search(query, width)
    vp.visible(width, height)
    return vp


class TestHighlightComposition:
    """Selection and search hit share a row: both must stay visible."""

    def test_selection_over_a_search_hit(self):
        vp = searched(["the quick brown fox"], "quick")
        vp.selection.begin(0, 2)
        vp.selection.extend_to(0, 12)
        out = vp.highlights(vp.visible(40, 10))
        assert out[0] == (
            "th\x1b[7me \x1b[7m\x1b[27m\x1b[1m\x1b[4mquick"
            "\x1b[27m\x1b[22m\x1b[24m\x1b[7m br\x1b[27mown fox"
        )

    def test_search_hit_inside_a_selection(self):
        vp = searched(["the quick brown fox"], "quick")
        vp.selection.begin(0, 4)
        vp.selection.extend_to(0, 9)
        out = vp.highlights(vp.visible(40, 10))
        assert ansi.REVERSE in out[0]
        assert "\x1b[1m\x1b[4m" in out[0]
        assert ansi.strip_ansi(out[0]) == "the quick brown fox"

    def test_composition_keeps_the_row_width(self):
        rows = ["\x1b[32mgreen 宽字\x1b[0m a long row here"]
        vp = searched(rows, "row")
        vp.selection.begin(0, 3)
        vp.selection.extend_to(0, 14)
        shown = vp.visible(40, 10)
        out = vp.highlights(shown)
        assert ansi.width(out[0]) == ansi.width(shown[0]) == ansi.width(rows[0])

    def test_selection_on_a_wide_glyph_edge(self):
        vp = searched(["你好世界你好"], "世界")
        vp.selection.begin(0, 1)
        vp.selection.extend_to(0, 5)
        out = vp.highlights(vp.visible(40, 10))
        assert ansi.strip_ansi(out[0]) == "你好世界你好"
        assert ansi.width(out[0]) == ansi.width("你好世界你好")
        # 好 is selected only (reverse), 世 is both (bold+underline inside the
        # reverse the hit laid down), 界 is the hit outside the selection.
        assert out[0].startswith("你" + ansi.REVERSE + "好")
        assert "\x1b[1m\x1b[4m世" in out[0]

    def test_a_row_already_in_reverse(self):
        vp = Viewport()
        vp.add(RowBlock(["\x1b[7mreversed row here\x1b[0m"]))
        vp.visible(40, 6)
        vp.selection.begin(0, 0)
        vp.selection.extend_to(0, 6)
        out = vp.selection.highlight(vp.visible(40, 6))
        assert "\x1b[1m\x1b[4m" in out[0]
        assert out[0].startswith(ansi.REVERSE)
        assert ansi.strip_ansi(out[0]) == "reversed row here"

    def test_no_colour_falls_back_to_visible_attributes(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        vp = searched(["the quick brown fox"], "quick")
        vp.selection.begin(0, 2)
        vp.selection.extend_to(0, 12)
        out = vp.highlights(vp.visible(40, 10))
        assert ansi.UNDERLINE in out[0]
        assert ansi.BOLD in out[0]
        assert ansi.strip_ansi(out[0]) == "the quick brown fox"
        assert ansi.width(out[0]) == ansi.width("the quick brown fox")

    def test_styles_can_be_overridden(self):
        vp = searched(["the quick brown fox"], "quick")
        vp.selection.styles = ((ansi.UNDERLINE, ansi.UNDERLINE_OFF),)
        vp.selection.begin(0, 2)
        vp.selection.extend_to(0, 12)
        out = vp.selection.highlight(vp.visible(40, 10))
        assert ansi.REVERSE not in out[0]
        assert ansi.UNDERLINE in out[0]

    def test_match_styles_can_be_overridden(self):
        vp = searched(["the quick brown fox"], "quick")
        vp.match_styles = ((ansi.UNDERLINE, ansi.UNDERLINE_OFF),)
        out = vp.highlight(vp.visible(40, 10))
        assert ansi.REVERSE not in out[0]
        assert out[0] == "the \x1b[4mquick\x1b[24m brown fox"

    def test_plain_text_is_unchanged_without_a_selection(self):
        vp = searched(["the quick brown fox"], "")
        rows = vp.visible(40, 10)
        assert vp.highlights(rows) == rows
