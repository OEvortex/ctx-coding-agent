"""ANSI width, clipping, wrapping and ctx-markup rendering."""

import re

import pytest
from ctx.term import ansi, theme

_STRIP = re.compile(r"\x1b\[[0-9;]*m")

#: What the vx-dark palette gives ``[red]``: its named colours are monochrome.
ANSI_RED = theme.VX_DARK.dim_style


def plain(text: str) -> str:
    return _STRIP.sub("", ansi.strip_ansi(text))


@pytest.fixture
def colour():
    """A colour-enabled terminal with the dark palette active."""
    before = theme.current()
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("NO_COLOR", raising=False)
        patch.setenv("TERM", "xterm-256color")
        theme.apply_theme(theme.VX_DARK)
        yield
    theme.apply_theme(before)


class TestStripAndWidth:
    def test_strip_removes_sgr(self):
        assert ansi.strip_ansi("\x1b[31mred\x1b[0m") == "red"

    def test_width_ignores_escapes(self):
        assert ansi.width("\x1b[1;31mhi\x1b[0m") == 2

    def test_wide_chars_count_two(self):
        assert ansi.width("ab") == 2
        assert ansi.width("\u4e16\u754c") == 4
        assert ansi.width("a") == 1

    def test_combining_char_zero_width(self):
        assert ansi.char_width("́") == 0

    def test_skin_tone_and_keycap_share_the_glyph_cell(self):
        assert ansi.width("👍🏽") == 2
        assert ansi.width("1️⃣") == 2

    def test_control_chars_take_no_cell(self):
        for ch in ("\x00", "\x07", "\r", "\x1b", "\x7f", "\x9b"):
            assert ansi.char_width(ch) == 0, repr(ch)
        assert ansi.width("a\x07b") == 2
        assert ansi.width("a\rb") == 2
        assert ansi.width("a\x00b") == 2

    def test_a_control_char_does_not_drift_a_padded_row(self):
        assert ansi.pad("a\x07b", 4) == "a\x07b  "


class TestSanitizeText:
    """Untrusted text loses its control bytes before it reaches a terminal."""

    def test_clear_screen_escape_is_dropped(self):
        assert ansi.sanitize_text("x\x1b[2Jy") == "xy"

    def test_osc_title_is_dropped(self):
        assert ansi.sanitize_text("\x1b]0;pwn\x07plain") == "plain"
        assert ansi.sanitize_text("\x1b]0;pwn\x1b\\plain") == "plain"

    def test_bare_controls_are_dropped(self):
        assert ansi.sanitize_text("a\x07b") == "ab"
        assert ansi.sanitize_text("a\rb") == "ab"
        assert ansi.sanitize_text("a\x00b") == "ab"
        assert ansi.sanitize_text("a\x9bb") == "ab"

    def test_tab_survives(self):
        assert ansi.sanitize_text("a\tb") == "a\tb"

    def test_deliberate_styling_survives(self):
        styled = "\x1b[31mred\x1b[0m"
        assert ansi.sanitize_text(styled) == styled
        link = ansi.osc8("https://example.com", "docs")
        assert ansi.sanitize_text(link) == link

    def test_line_breaks_survive(self):
        assert ansi.sanitize_text("a\nb") == "a\nb"
        assert ansi.sanitize_text("a\nb\x1b[2J\r\tc") == "a\nb\tc"

    def test_a_styled_document_survives(self):
        doc = "\x1b[31mfirst\x1b[0m\nsecond\n\x1b[1mthird\x1b[0m"
        assert ansi.sanitize_text(doc) == doc

    def test_sanitize_line_flattens_newlines(self):
        assert ansi.sanitize_line("a\nb\r\tc") == "ab\tc"
        assert ansi.sanitize_line("one\ntwo\n") == "onetwo"
        assert ansi.sanitize_line("x\x1b[2Jy") == "xy"
        assert ansi.sanitize_line("\x1b[31mred\x1b[0m") == "\x1b[31mred\x1b[0m"
        assert ansi.sanitize_line("") == ""

    def test_truncated_escape_loses_its_esc(self):
        # A dangling ESC is not a sequence: the byte goes, the rest is text.
        assert ansi.sanitize_text("a\x1b[31") == "a[31"

    def test_plain_text_is_unchanged(self):
        assert ansi.sanitize_text("hello world") == "hello world"
        assert ansi.sanitize_text("") == ""


class TestClip:
    def test_clip_plain(self):
        assert ansi.clip("hello", 3) == "hel"

    def test_clip_keeps_ansi(self):
        out = ansi.clip("\x1b[31mhello\x1b[0m", 3)
        assert "\x1b[31m" in out
        assert plain(out) == "hel"

    def test_clip_zero(self):
        assert ansi.clip("hello", 0) == ""

    def test_clip_ellipsis(self):
        assert ansi.clip_ellipsis("hello", 4) == "hel…"
        assert ansi.clip_ellipsis("hi", 10) == "hi"
        assert ansi.clip_ellipsis("hello", 1) == "…"

    def test_clip_closes_sgr_at_the_cut(self):
        out = ansi.clip_ellipsis("\x1b[31mhello\x1b[0m", 4)
        assert out.endswith(ansi.RESET) or out[:-1].endswith(ansi.RESET)
        assert plain(out) == "hel…"

    def test_clip_closes_hyperlink_at_the_cut(self):
        out = ansi.clip_ellipsis(ansi.osc8("https://example.com", "long link text"), 5)
        assert "\x1b]8;;\x1b\\" in out
        assert out.index("\x1b]8;;\x1b\\") < out.index("…")
        assert plain(out) == "long…"

    def test_clip_ellipsis_tab_within_limit(self):
        out = ansi.clip_ellipsis("a\tb", 3)
        assert ansi.width(out) <= 3
        assert plain(out).endswith("…")

    def test_clip_ellipsis_measures_the_mark_in_ambiguous_wide_mode(self):
        # ``…`` is East-Asian-Ambiguous: two cells in a terminal set to
        # ambiguous=double. Budgeting it as one returned limit + 1 cells there.
        ansi.set_ambiguous(True)
        try:
            assert ansi.width("…") == 2
            for text in ("hello", "héllo wörld", "日本語のテキスト", "a\tb", "· · · · ·"):
                for limit in range(0, 14):
                    out = ansi.clip_ellipsis(text, limit)
                    assert ansi.width(out) <= limit, (text, limit, out)
            # Still a truncation, not the whole string: content plus a mark.
            out = ansi.clip_ellipsis("hello", 4)
            assert ansi.width(out) == 4 and plain(out) == "he…"
            # One cell cannot hold a two-cell mark: nothing overflows.
            assert ansi.clip_ellipsis("hello", 1) == ""
        finally:
            ansi.set_ambiguous(None)

    def test_clip_zwj_sequence_is_one_glyph(self):
        family = "👨‍👩‍👧‍👦"
        out = ansi.clip(family * 3, 2)
        assert ansi.width(out) == 2
        assert out.count("👨") == 1


class TestTruncateStart:
    def test_keeps_the_tail_with_a_leading_mark(self):
        assert ansi.truncate_start("abcdef", 4) == "…def"

    def test_a_string_that_fits_is_unchanged(self):
        assert ansi.truncate_start("abc", 3) == "abc"
        assert ansi.truncate_start("hi", 10) == "hi"

    def test_limit_zero_is_empty(self):
        assert ansi.truncate_start("hello", 0) == ""
        assert ansi.truncate_start("hello", -3) == ""

    def test_one_cell_holds_only_the_mark(self):
        assert ansi.truncate_start("hello", 1) == "…"

    def test_cjk_never_splits_a_glyph(self):
        out = ansi.truncate_start("世界abc", 4)
        assert ansi.width(out) <= 4
        assert plain(out).endswith("abc")

    def test_a_wide_glyph_straddling_the_cut_is_dropped_whole(self):
        out = ansi.truncate_start("abc世界", 4)
        assert ansi.width(out) <= 4
        assert plain(out) == "…界"

    def test_a_zwj_sequence_stays_one_glyph(self):
        family = "👨‍👩‍👧‍👦"
        out = ansi.truncate_start(family * 3, 3)
        assert ansi.width(out) <= 3
        assert out.count("👨") == 1

    def test_styling_that_spans_the_cut_is_reopened(self):
        out = ansi.truncate_start("\x1b[31mhello\x1b[0m", 4)
        assert "\x1b[31m" in out
        assert plain(out) == "…llo"
        assert out.endswith(ansi.RESET)

    def test_a_hyperlink_open_at_the_cut_is_reopened(self):
        out = ansi.truncate_start(ansi.osc8("https://x.test", "longlink"), 5)
        assert "\x1b]8;;https://x.test\x1b\\" in out
        assert "\x1b]8;;\x1b\\" in out
        assert plain(out) == "…link"

    def test_never_exceeds_the_limit_in_ambiguous_wide_mode(self):
        ansi.set_ambiguous(True)
        try:
            for text in ("hello", "日本語のテキスト", "héllo wörld", "👍🏽 emoji"):
                for limit in range(0, 14):
                    out = ansi.truncate_start(text, limit)
                    assert ansi.width(out) <= limit, (text, limit, out)
            assert ansi.width(ansi.truncate_start("hello", 1)) == 0
        finally:
            ansi.set_ambiguous(None)


class TestCenter:
    def test_leading_spaces_centre_the_line(self):
        assert ansi.center("abc", 10) == "   abc"

    def test_a_line_at_the_width_is_unchanged(self):
        assert ansi.center("abcde", 5) == "abcde"
        assert ansi.center("abc", 2) == "ab"

    def test_wider_text_is_trimmed_not_overflowed(self):
        out = ansi.center("abcdef", 3)
        assert out == "abc"
        assert ansi.width(out) <= 3

    def test_width_zero_is_empty(self):
        assert ansi.center("abc", 0) == ""

    def test_cjk_is_measured_in_cells(self):
        out = ansi.center("世界", 10)
        assert out.startswith("   ")
        assert ansi.width(out) <= 10

    def test_a_wide_glyph_is_never_halved_by_the_trim(self):
        out = ansi.center("世界", 3)
        assert ansi.width(out) <= 3
        assert out == "世"

    def test_styled_text_keeps_its_escape(self):
        out = ansi.center("\x1b[31mx\x1b[0m", 5)
        assert out.startswith("  ")
        assert "\x1b[31m" in out
        assert plain(out) == "  x"


class TestColours:
    def test_truecolor_needs_a_promise(self, monkeypatch):
        monkeypatch.delenv("COLORTERM", raising=False)
        monkeypatch.setenv("TERM", "xterm-256color")
        assert ansi.truecolor() is False
        monkeypatch.setenv("COLORTERM", "truecolor")
        assert ansi.truecolor() is True
        monkeypatch.delenv("COLORTERM")
        monkeypatch.setenv("TERM", "xterm-direct")
        assert ansi.truecolor() is True

    def test_fg_truecolor(self, monkeypatch):
        monkeypatch.setenv("COLORTERM", "24bit")
        assert ansi.fg("#ff0000") == "\x1b[38;2;255;0;0m"
        assert ansi.fg("00ff00", bold=True) == "\x1b[1;38;2;0;255;0m"
        assert ansi.fg("#f00") == "\x1b[38;2;255;0;0m"

    def test_fg_falls_back_to_the_nearest_xterm_256(self, monkeypatch):
        monkeypatch.delenv("COLORTERM", raising=False)
        monkeypatch.setenv("TERM", "xterm-256color")
        assert ansi.fg("#ff0000") == "\x1b[38;5;196m"
        assert ansi.fg("#000000") == "\x1b[38;5;16m"
        assert ansi.fg("#808080").startswith("\x1b[38;5;2")

    def test_bg_truecolor_and_fallback(self, monkeypatch):
        monkeypatch.setenv("COLORTERM", "truecolor")
        assert ansi.bg("#0000ff") == "\x1b[48;2;0;0;255m"
        monkeypatch.delenv("COLORTERM")
        monkeypatch.setenv("TERM", "xterm-256color")
        assert ansi.bg("#0000ff") == "\x1b[48;5;21m"

    def test_an_unparseable_colour_is_empty(self, monkeypatch):
        monkeypatch.setenv("COLORTERM", "truecolor")
        assert ansi.fg("not-a-colour") == ""
        assert ansi.bg("#12345") == ""
        assert ansi.fg("#12345", bold=True) == ansi.BOLD


class TestFitWidths:
    def test_fits_without_shrinking(self):
        assert ansi.fit_widths([4, 6], 20) == [4, 6]

    def test_empty_column_counts_as_one(self):
        assert ansi.fit_widths([0, 4], 10) == [1, 4]

    def test_shrinks_widest_first_to_available(self):
        out = ansi.fit_widths([25, 35], 27, minimum=3)
        assert out is not None
        assert sum(out) == 27
        assert all(3 <= w <= n for w, n in zip(out, [25, 35], strict=True))
        # Matches one-cell-at-a-time widest-first shrinking (first on ties).
        assert ansi.fit_widths([12, 15, 130], 94, minimum=3) == [12, 15, 67]

    def test_infeasible_floors_return_none(self):
        assert ansi.fit_widths([10, 10, 10], 8, minimum=3) is None
        assert ansi.fit_widths([10, 10], 5, minimum=1) == [2, 3]


class TestPad:
    def test_pad_to_width(self):
        assert ansi.pad("ab", 5) == "ab   "

    def test_pad_noop_when_wide(self):
        assert ansi.pad("hello", 3) == "hello"


class TestWrap:
    def test_wrap_words(self):
        rows = ansi.wrap("one two three four", 9)
        assert [plain(r) for r in rows] == ["one two", "three", "four"]

    def test_wrap_hard_splits_overlong_first_word(self):
        rows = ansi.wrap("abcdefghij", 3)
        assert [plain(r) for r in rows] == ["abc", "def", "ghi", "j"]
        styled = ansi.wrap("\x1b[31mabcdefghij\x1b[0m", 3)
        assert [plain(r) for r in styled] == ["abc", "def", "ghi", "j"]
        assert all(ansi.width(r) <= 3 for r in styled)

    def test_wrap_keeps_newlines(self):
        rows = ansi.wrap("a\nb", 10)
        assert [plain(r) for r in rows] == ["a", "b"]

    def test_wrap_empty_paragraph(self):
        assert ansi.wrap("a\n\nb", 10) == ["a", "", "b"]

    def test_wrap_preserves_sgr_across_rows(self):
        rows = ansi.wrap("\x1b[31mone two three\x1b[0m", 8)
        assert all("\x1b[31m" in r for r in rows[:-1])
        assert "\x1b[0m" in rows[-1]

    def test_hard_wrap_splits_long_word(self):
        rows = ansi.hard_wrap("abcdefghij", 4)
        assert [plain(r) for r in rows] == ["abcd", "efgh", "ij"]

    def test_hard_wrap_respects_newlines(self):
        rows = ansi.hard_wrap("ab\ncd", 10)
        assert [plain(r) for r in rows] == ["ab", "cd"]

    def test_hard_wrap_keeps_styles_intact(self):
        rows = ansi.hard_wrap("\x1b[31mabcdef\x1b[0m", 3)
        assert [plain(r) for r in rows] == ["abc", "def"]
        assert all(ansi.width(r) == 3 for r in rows)
        # No sequence is cut in half, and every row re-opens the style itself.
        assert all(r.count("\x1b") == r.count("\x1b[") for r in rows)
        assert all(r.startswith("\x1b[31m") for r in rows)
        assert rows[-1].endswith("\x1b[0m")

    def test_hard_wrap_reopens_a_style_across_a_newline(self):
        rows = ansi.hard_wrap("\x1b[31ma\nb\x1b[0m", 10)
        assert rows == ["\x1b[31ma", "\x1b[31mb\x1b[0m"]

    def test_hard_wrap_does_not_split_a_hyperlink(self):
        link = ansi.osc8("https://example.com", "abcdef")
        rows = ansi.hard_wrap(link, 3)
        assert [plain(r) for r in rows] == ["abc", "def"]
        assert rows[0].startswith("\x1b]8;;https://example.com\x1b\\")

    def test_hard_wrap_counts_a_tab_from_a_zero_column(self):
        assert [plain(r) for r in ansi.hard_wrap("a\tb", 9)] == ["a\tb"]
        assert [plain(r) for r in ansi.hard_wrap("a\tb", 8)] == ["a\t", "b"]

    def test_a_grown_paragraph_wraps_like_a_full_one(self):
        # A streamed reply hands the same paragraph back a few characters
        # longer on every frame. Resuming the layout must give exactly the
        # rows a full wrap gives, for every kind of row content.
        import random

        pieces = [
            "alpha",
            "beta",
            "supercalifragilistic",
            "漢字",
            "テキスト",
            "\x1b[1mbold\x1b[0m",
            "\x1b[31mred",
            "e\u0301cole",
            "🚀",
            "👨\u200d👩\u200d👧",
            "a\tb",
            "",
        ]
        rng = random.Random(5)
        for _ in range(120):
            parts = [rng.choice(pieces) for _ in range(rng.randint(1, 12))]
            text = rng.choice([" ", "", "  "]).join(parts)
            for limit in (1, 3, 8, 13, 40):
                ansi._lane = None
                for cut in range(len(text) + 1):
                    assert ansi.wrap_cached(text[:cut], limit) == tuple(
                        ansi.wrap(text[:cut], limit)
                    ), (text[:cut], limit)

    def test_a_grown_paragraph_resumes_instead_of_relaying_it(self):
        # The layout of the settled part is kept: growing a paragraph by one
        # word must not be a full re-wrap, which is what a live reply's frame
        # would otherwise pay on every token.
        ansi._lane = None
        paragraph = " ".join(["word"] * 400)
        ansi.wrap_cached(paragraph, 40)
        grown = ansi.wrap_cached(paragraph + " more", 40)
        assert grown == tuple(ansi.wrap(paragraph + " more", 40))
        assert ansi._lane is not None and ansi._lane[1] == paragraph + " more"

    def test_a_glyph_wider_than_the_row_gets_no_blank_row_before_it(self):
        # Neither wrap can fit a two-cell glyph in one cell. It rides its own
        # row instead of being pushed behind an empty one, which would paint a
        # blank line nobody asked for.
        assert ansi.wrap("漢字", 1) == ["漢", "字"]
        assert ansi.hard_wrap("漢字", 1) == ["漢", "字"]
        assert [plain(r) for r in ansi.hard_wrap("\x1b[31m漢字\x1b[0m", 1)] == ["漢", "字"]
        assert all(r.startswith("\x1b[31m") for r in ansi.hard_wrap("\x1b[31m漢字\x1b[0m", 1))


class TestMarkupToAnsi:
    def test_plain_passthrough(self):
        assert ansi.markup_to_ansi("hello") == "hello"

    def test_dim_tag(self):
        out = ansi.markup_to_ansi("[dim]x[/dim]")
        assert "\x1b[" in out and "x" in out

    def test_unmatched_close_is_literal(self):
        out = ansi.markup_to_ansi("a[/nope]b")
        assert "[/nope]" in out

    def test_closing_an_outer_tag_drops_its_style(self, colour):
        out = ansi.markup_to_ansi("[red]a[bold]b[/red]c[/bold]")
        assert plain(out) == "abc"
        # ``c`` must be bold only: the code emitted before it resets, then
        # re-applies bold. A bare ``\x1b[1m`` would leave red switched on.
        tail = out[out.index("b") + 1 :]
        assert tail.startswith(ansi.RESET + ansi.BOLD)

    def test_sibling_close_keeps_the_style_that_is_still_open(self, colour):
        out = ansi.markup_to_ansi("[red]a[bold]b[/bold]c[/red]")
        assert plain(out) == "abc"
        # Bold has to be turned off somehow, so red is reset and re-applied.
        assert out[out.index("b") + 1 :].startswith(ansi.RESET + ANSI_RED)

    def test_hex_tag_is_a_256_colour_by_default(self, colour):
        out = ansi.markup_to_ansi("[#ff0000]red[/#ff0000]")
        assert out == "\x1b[38;5;196mred\x1b[0m"

    def test_hex_tag_is_truecolor_when_the_terminal_takes_it(self, colour, monkeypatch):
        monkeypatch.setenv("COLORTERM", "truecolor")
        out = ansi.markup_to_ansi("[#ff0000]red[/#ff0000]")
        assert out == "\x1b[38;2;255;0;0mred\x1b[0m"


class TestHighlightMatches:
    def test_wraps_a_plain_span(self):
        out = ansi.mark_matches("hello world", [(6, 11)])
        assert out == "hello \x1b[7mworld\x1b[27m"

    def test_keeps_existing_sgr(self):
        out = ansi.mark_matches("\x1b[31mhello\x1b[0m", [(0, 5)])
        assert out.startswith("\x1b[7m")
        assert "\x1b[31m" in out and "\x1b[0m" in out
        assert plain(out) == "hello"

    def test_two_spans(self):
        out = ansi.mark_matches("ab cd", [(0, 2), (3, 5)])
        assert out == "\x1b[7mab\x1b[27m \x1b[7mcd\x1b[27m"

    def test_overlapping_spans_are_one_highlight(self):
        out = ansi.mark_matches("abcde", [(0, 3), (2, 5)])
        assert out == "\x1b[7mabcde\x1b[27m"

    def test_adjacent_spans_are_one_highlight(self):
        out = ansi.mark_matches("abc", [(0, 1), (1, 2)])
        assert out == "\x1b[7mab\x1b[27mc"

    def test_a_span_inside_another_is_absorbed(self):
        out = ansi.mark_matches("abcdef", [(0, 6), (2, 3)])
        assert out == "\x1b[7mabcdef\x1b[27m"


class TestOsc8:
    def test_link_is_zero_width(self):
        out = ansi.osc8("https://example.com", "docs")
        assert ansi.width(out) == 4
        assert ansi.strip_ansi(out) == "docs"

    def test_link_at_finds_uri(self):
        out = ansi.osc8("https://example.com", "docs")
        for col in range(4):
            assert ansi.link_at(out, col) == "https://example.com"
        assert ansi.link_at(out, 4) is None

    def test_link_at_ignores_plain_text(self):
        assert ansi.link_at("plain", 2) is None

    def test_empty_url_falls_back_to_text(self):
        assert ansi.osc8("\x1b", "text") == "text"


class TestAmbiguousWidth:
    """Terminals that draw East-Asian-Ambiguous glyphs in two cells.

    Every rule, separator and box glyph vx prints is ambiguous-width, so a wrong
    answer doubles each of them and tears the frame apart.
    """

    @staticmethod
    def _policy(monkeypatch, value: str | None, locale: str = ""):
        if value is None:
            monkeypatch.delenv("VX_AMBIGUOUS_WIDTH", raising=False)
        else:
            monkeypatch.setenv("VX_AMBIGUOUS_WIDTH", value)
        for name in ("LC_ALL", "LC_CTYPE", "LANG"):
            monkeypatch.delenv(name, raising=False)
        if locale:
            monkeypatch.setenv("LANG", locale)
        ansi.char_width.cache_clear()
        return ansi

    def test_narrow_by_default(self, monkeypatch):
        self._policy(monkeypatch, None)
        for ch in ("·", "—", "─", "│", "→", "←", "↑", "●", "█", "β"):
            assert ansi.char_width(ch) == 1, ch

    def test_wide_when_the_terminal_says_so(self, monkeypatch):
        self._policy(monkeypatch, "wide")
        for ch in ("·", "—", "─", "│", "→", "←", "↑", "●", "█", "β"):
            assert ansi.char_width(ch) == 2, ch
        # Narrow glyphs stay narrow however the terminal is configured.
        assert ansi.char_width("a") == 1
        assert ansi.char_width("✓") == 1
        assert ansi.char_width("░") == 1

    def test_a_cjk_locale_is_the_signal(self, monkeypatch):
        self._policy(monkeypatch, None, locale="ja_JP.UTF-8")
        assert ansi.char_width("─") == 2
        self._policy(monkeypatch, None, locale="en_US.UTF-8")
        assert ansi.char_width("─") == 1

    def test_the_env_override_beats_the_locale(self, monkeypatch):
        self._policy(monkeypatch, "narrow", locale="zh_CN.UTF-8")
        assert ansi.char_width("─") == 1

    def test_wide_glyphs_are_wide_in_both(self, monkeypatch):
        for policy in (None, "wide"):
            self._policy(monkeypatch, policy)
            assert ansi.char_width("井") == 2
            assert ansi.char_width("🌐") == 2

    def test_joiners_and_variation_selectors_take_no_cell(self, monkeypatch):
        self._policy(monkeypatch, None)
        assert ansi.char_width("\u200d") == 0
        assert ansi.char_width("\ufe0f") == 0
        assert ansi.char_width("\u0301") == 0  # combining acute

    def test_repeat_fills_cells_not_characters(self, monkeypatch):
        self._policy(monkeypatch, None)
        assert ansi.width(ansi.repeat("─", 20)) == 20
        self._policy(monkeypatch, "wide")
        rule = ansi.repeat("─", 20)
        assert len(rule) == 10
        assert ansi.width(rule) == 20


class TestWidthOfRealContent:
    def test_a_tab_is_a_tab_stop(self, monkeypatch):
        monkeypatch.delenv("VX_AMBIGUOUS_WIDTH", raising=False)
        ansi.char_width.cache_clear()
        assert ansi.width("a\tb") == 9  # 1, then jump to 8, then 1
        assert ansi.width("\tb") == 9

    def test_emoji_presentation_widens_its_base(self, monkeypatch):
        monkeypatch.delenv("VX_AMBIGUOUS_WIDTH", raising=False)
        ansi.char_width.cache_clear()
        assert ansi.width("\u2600") == 1  # ☀ alone is narrow text
        assert ansi.width("\u2600\ufe0f") == 2  # ☀️ with VS16 renders as emoji

    def test_a_zwj_sequence_is_one_glyph(self, monkeypatch):
        monkeypatch.delenv("VX_AMBIGUOUS_WIDTH", raising=False)
        ansi.char_width.cache_clear()
        assert ansi.width("👨\u200d👩\u200d👧") == 2


# -- frozen output -----------------------------------------------------------
#
# Inputs chosen to exercise every branch of the width, wrap, clip and sanitize
# code: ASCII prose, a word longer than the row, tabs, CJK, emoji with ZWJ and
# VS16, combining marks, zero-width characters, East-Asian-ambiguous glyphs,
# SGR (closed and left open), an OSC 8 link, C0/C1 controls, newlines and an
# empty string. The outputs below were recorded from the implementation as it
# stood at 58afb25c and must not change: a performance change that alters a
# single byte of any of these is a regression, not an optimisation.

GOLDEN_INPUTS = {
    "empty": "",
    "space": " ",
    "prose": ("the quick brown fox jumps over the lazy dog and keeps running past the gate"),
    "long_word": ("supercalifragilisticexpialidocioussupercalifragilisticexpialidocious"),
    "tabs": "a\tb\tc\td",
    "wide": "世界你好 世界你好 世界你好",
    "emoji": "👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦",
    "vs16": "❤️ keycap 1️⃣",
    "combining": "café naïve",
    "zero_width": "a\u200bb\u200dc",
    "ambiguous": "─│┼·×→●",
    "sgr": "\x1b[1;31mbold red\x1b[0m plain",
    "sgr_open": "\x1b[1;31mnever reset",
    "osc8": "\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then",
    "controls": "bell\x07 screen\x1b[2J cr\r lf\n tab\t ok\x7f c1\x9b",
    "multi": "line one\nline two\n\nline four",
    "crlf": "a\r\nb\r\nc",
    "mix": "ab─cd世ef😀gh",
    "edge_wrap": "  leading and trailing spaces  ",
    "box": "┌─┬─┐\n│ │ │\n└─┴─┘",
}

GOLDEN_OUTPUTS = {
    "empty": {
        "width": 0,
        "wrap10": [""],
        "wrap40": [""],
        "hard_wrap10": [""],
        "clip5": "",
        "clip40": "",
        "clip_ellipsis5": "",
        "clip_ellipsis40": "",
        "truncate_start5": "",
        "sanitize_text": "",
        "sanitize_line": "",
        "pad20": "                    ",
        "center30": "               ",
        "mark_matches": "\x1b[7m",
    },
    "space": {
        "width": 1,
        "wrap10": [""],
        "wrap40": [""],
        "hard_wrap10": [" "],
        "clip5": " ",
        "clip40": " ",
        "clip_ellipsis5": " ",
        "clip_ellipsis40": " ",
        "truncate_start5": " ",
        "sanitize_text": " ",
        "sanitize_line": " ",
        "pad20": "                    ",
        "center30": "               ",
        "mark_matches": "\x1b[7m ",
    },
    "prose": {
        "width": 75,
        "wrap10": [
            "the quick",
            "brown fox",
            "jumps over",
            "the lazy",
            "dog and",
            "keeps",
            "running",
            "past the",
            "gate",
        ],
        "wrap40": [
            "the quick brown fox jumps over the lazy",
            "dog and keeps running past the gate",
        ],
        "hard_wrap10": [
            "the quick ",
            "brown fox ",
            "jumps over",
            " the lazy ",
            "dog and ke",
            "eps runnin",
            "g past the",
            " gate",
        ],
        "clip5": "the q",
        "clip40": "the quick brown fox jumps over the lazy ",
        "clip_ellipsis5": "the …",
        "clip_ellipsis40": "the quick brown fox jumps over the lazy…",
        "truncate_start5": "…gate",
        "sanitize_text": (
            "the quick brown fox jumps over the lazy dog and keeps running past the gate"
        ),
        "sanitize_line": (
            "the quick brown fox jumps over the lazy dog and keeps running past the gate"
        ),
        "pad20": ("the quick brown fox jumps over the lazy dog and keeps running past the gate"),
        "center30": "the quick brown fox jumps over",
        "mark_matches": (
            "\x1b[7mthe\x1b[27m \x1b[7mquic\x1b[27mk brown fox"
            " jumps over the lazy dog and keeps running past t"
            "he gate"
        ),
    },
    "long_word": {
        "width": 68,
        "wrap10": [
            "supercalif",
            "ragilistic",
            "expialidoc",
            "ioussuperc",
            "alifragili",
            "sticexpial",
            "idocious",
        ],
        "wrap40": ["supercalifragilisticexpialidocioussuperc", "alifragilisticexpialidocious"],
        "hard_wrap10": [
            "supercalif",
            "ragilistic",
            "expialidoc",
            "ioussuperc",
            "alifragili",
            "sticexpial",
            "idocious",
        ],
        "clip5": "super",
        "clip40": "supercalifragilisticexpialidocioussuperc",
        "clip_ellipsis5": "supe…",
        "clip_ellipsis40": "supercalifragilisticexpialidocioussuper…",
        "truncate_start5": "…ious",
        "sanitize_text": ("supercalifragilisticexpialidocioussupercalifragilisticexpialidocious"),
        "sanitize_line": ("supercalifragilisticexpialidocioussupercalifragilisticexpialidocious"),
        "pad20": ("supercalifragilisticexpialidocioussupercalifragilisticexpialidocious"),
        "center30": "supercalifragilisticexpialidoc",
        "mark_matches": (
            "\x1b[7msup\x1b[27me\x1b[7mrcal\x1b[27mifragil"
            "isticexpialidocioussupercalifragilisticexpial"
            "idocious"
        ),
    },
    "tabs": {
        "width": 25,
        "wrap10": ["a\tb\tc\td"],
        "wrap40": ["a\tb\tc\td"],
        "hard_wrap10": ["a\tb", "\tc", "\td"],
        "clip5": "a",
        "clip40": "a\tb\tc\td",
        "clip_ellipsis5": "a…",
        "clip_ellipsis40": "a\tb\tc\td",
        "truncate_start5": "…d",
        "sanitize_text": "a\tb\tc\td",
        "sanitize_line": "a\tb\tc\td",
        "pad20": "a\tb\tc\td",
        "center30": "  a\tb\tc\td",
        "mark_matches": "\x1b[7ma\tb\x1b[27m\t\x1b[7mc\td",
    },
    "wide": {
        "width": 26,
        "wrap10": ["世界你好", "世界你好", "世界你好"],
        "wrap40": ["世界你好 世界你好 世界你好"],
        "hard_wrap10": ["世界你好 ", "世界你好 ", "世界你好"],
        "clip5": "世界",
        "clip40": "世界你好 世界你好 世界你好",
        "clip_ellipsis5": "世界…",
        "clip_ellipsis40": "世界你好 世界你好 世界你好",
        "truncate_start5": "…你好",
        "sanitize_text": "世界你好 世界你好 世界你好",
        "sanitize_line": "世界你好 世界你好 世界你好",
        "pad20": "世界你好 世界你好 世界你好",
        "center30": "  世界你好 世界你好 世界你好",
        "mark_matches": "\x1b[7m世界你\x1b[27m好\x1b[7m 世界你\x1b[27m好 世界你好",
    },
    "emoji": {
        "width": 12,
        "wrap10": ["👨\u200d👩\u200d👧\u200d👦 family", "👨\u200d👩\u200d👧\u200d👦"],
        "wrap40": [("👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦")],
        "hard_wrap10": ["👨\u200d👩\u200d👧\u200d👦 family ", "👨\u200d👩\u200d👧\u200d👦"],
        "clip5": "👨\u200d👩\u200d👧\u200d👦 fa",
        "clip40": "👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦",
        "clip_ellipsis5": "👨\u200d👩\u200d👧\u200d👦 f…",
        "clip_ellipsis40": ("👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦"),
        "truncate_start5": "…y 👨\u200d👩\u200d👧\u200d👦",
        "sanitize_text": ("👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦"),
        "sanitize_line": ("👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦"),
        "pad20": ("👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦        "),
        "center30": ("         👨\u200d👩\u200d👧\u200d👦 family 👨\u200d👩\u200d👧\u200d👦"),
        "mark_matches": (
            "\x1b[7m👨\u200d👩\x1b[27m\u200d\x1b[7m👧\u200d👦 \x1b"
            "[27mfamily 👨\u200d👩\u200d👧\u200d👦"
        ),
    },
    "vs16": {
        "width": 12,
        "wrap10": ["❤️ keycap", "1️⃣"],
        "wrap40": ["❤️ keycap 1️⃣"],
        "hard_wrap10": ["❤️ keycap ", "1️⃣"],
        "clip5": "❤️ ke",
        "clip40": "❤️ keycap 1️⃣",
        "clip_ellipsis5": "❤️ k…",
        "clip_ellipsis40": "❤️ keycap 1️⃣",
        "truncate_start5": "…p 1️⃣",
        "sanitize_text": "❤️ keycap 1️⃣",
        "sanitize_line": "❤️ keycap 1️⃣",
        "pad20": "❤️ keycap 1️⃣        ",
        "center30": "         ❤️ keycap 1️⃣",
        "mark_matches": "\x1b[7m❤️ \x1b[27mk\x1b[7meyca\x1b[27mp 1️⃣",
    },
    "combining": {
        "width": 10,
        "wrap10": ["café naïve"],
        "wrap40": ["café naïve"],
        "hard_wrap10": ["café naïve"],
        "clip5": "café ",
        "clip40": "café naïve",
        "clip_ellipsis5": "café…",
        "clip_ellipsis40": "café naïve",
        "truncate_start5": "…aïve",
        "sanitize_text": "café naïve",
        "sanitize_line": "café naïve",
        "pad20": "café naïve          ",
        "center30": "          café naïve",
        "mark_matches": "\x1b[7mcaf\x1b[27me\x1b[7ḿ na\x1b[27mïve",
    },
    "zero_width": {
        "width": 2,
        "wrap10": ["a\u200bb\u200dc"],
        "wrap40": ["a\u200bb\u200dc"],
        "hard_wrap10": ["a\u200bb\u200dc"],
        "clip5": "a\u200bb\u200dc",
        "clip40": "a\u200bb\u200dc",
        "clip_ellipsis5": "a\u200bb\u200dc",
        "clip_ellipsis40": "a\u200bb\u200dc",
        "truncate_start5": "a\u200bb\u200dc",
        "sanitize_text": "a\u200bb\u200dc",
        "sanitize_line": "a\u200bb\u200dc",
        "pad20": "a\u200bb\u200dc                  ",
        "center30": "              a\u200bb\u200dc",
        "mark_matches": "\x1b[7ma\u200bb\x1b[27m\u200d\x1b[7mc",
    },
    "ambiguous": {
        "width": 7,
        "wrap10": ["─│┼·×→●"],
        "wrap40": ["─│┼·×→●"],
        "hard_wrap10": ["─│┼·×→●"],
        "clip5": "─│┼·×",
        "clip40": "─│┼·×→●",
        "clip_ellipsis5": "─│┼·…",
        "clip_ellipsis40": "─│┼·×→●",
        "truncate_start5": "…·×→●",
        "sanitize_text": "─│┼·×→●",
        "sanitize_line": "─│┼·×→●",
        "pad20": "─│┼·×→●             ",
        "center30": "           ─│┼·×→●",
        "mark_matches": "\x1b[7m─│┼\x1b[27m·\x1b[7m×→●",
    },
    "sgr": {
        "width": 14,
        "wrap10": ["\x1b[1;31mbold red\x1b[0m", "plain"],
        "wrap40": ["\x1b[1;31mbold red\x1b[0m plain"],
        "hard_wrap10": ["\x1b[1;31mbold red\x1b[0m p", "lain"],
        "clip5": "\x1b[1;31mbold \x1b[0m",
        "clip40": "\x1b[1;31mbold red\x1b[0m plain",
        "clip_ellipsis5": "\x1b[1;31mbold\x1b[0m…",
        "clip_ellipsis40": "\x1b[1;31mbold red\x1b[0m plain",
        "truncate_start5": "…lain",
        "sanitize_text": "\x1b[1;31mbold red\x1b[0m plain",
        "sanitize_line": "\x1b[1;31mbold red\x1b[0m plain",
        "pad20": "\x1b[1;31mbold red\x1b[0m plain      ",
        "center30": "        \x1b[1;31mbold red\x1b[0m plain",
        "mark_matches": ("\x1b[7m\x1b[1;31mbol\x1b[27md\x1b[7m red\x1b[27m\x1b[0m plain"),
    },
    "sgr_open": {
        "width": 11,
        "wrap10": ["\x1b[1;31mnever", "\x1b[1;31mreset"],
        "wrap40": ["\x1b[1;31mnever reset"],
        "hard_wrap10": ["\x1b[1;31mnever rese", "\x1b[1;31mt"],
        "clip5": "\x1b[1;31mnever\x1b[0m",
        "clip40": "\x1b[1;31mnever reset",
        "clip_ellipsis5": "\x1b[1;31mneve\x1b[0m…",
        "clip_ellipsis40": "\x1b[1;31mnever reset",
        "truncate_start5": "…\x1b[1;31meset\x1b[0m",
        "sanitize_text": "\x1b[1;31mnever reset",
        "sanitize_line": "\x1b[1;31mnever reset",
        "pad20": "\x1b[1;31mnever reset         ",
        "center30": "         \x1b[1;31mnever reset",
        "mark_matches": ("\x1b[7m\x1b[1;31mnev\x1b[27me\x1b[7mr re\x1b[27mset"),
    },
    "osc8": {
        "width": 14,
        "wrap10": [("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\"), "then"],
        "wrap40": [("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then")],
        "hard_wrap10": [("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ "), "then"],
        "clip5": "\x1b]8;;https://example.test\x1b\\link \x1b]8;;\x1b\\",
        "clip40": ("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then"),
        "clip_ellipsis5": ("\x1b]8;;https://example.test\x1b\\link\x1b]8;;\x1b\\…"),
        "clip_ellipsis40": ("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then"),
        "truncate_start5": "…then",
        "sanitize_text": ("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then"),
        "sanitize_line": ("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then"),
        "pad20": ("\x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then      "),
        "center30": ("        \x1b]8;;https://example.test\x1b\\link text\x1b]8;;\x1b\\ then"),
        "mark_matches": (
            "\x1b[7m\x1b]8;;https://example.test\x1b\\lin\x1b[2"
            "7mk\x1b[7m tex\x1b[27mt\x1b]8;;\x1b\\ then"
        ),
    },
    "controls": {
        "width": 30,
        "wrap10": ["bell\x07", "screen\x1b[2J cr\r", "lf", "tab\t", "ok\x7f c1\x9b"],
        "wrap40": ["bell\x07 screen\x1b[2J cr\r lf", "tab\t ok\x7f c1\x9b"],
        "hard_wrap10": ["bell\x07 scree", "n\x1b[2J cr\r lf", " tab\t o", "k\x7f c1\x9b"],
        "clip5": "bell\x07 ",
        "clip40": "bell\x07 screen\x1b[2J cr\r lf\n tab\t ok\x7f c1\x9b",
        "clip_ellipsis5": "bell\x07…",
        "clip_ellipsis40": ("bell\x07 screen\x1b[2J cr\r lf\n tab\t ok\x7f c1\x9b"),
        "truncate_start5": "…k\x7f c1\x9b",
        "sanitize_text": "bell screen cr lf\n tab\t ok c1",
        "sanitize_line": "bell screen cr lf tab\t ok c1",
        "pad20": "bell\x07 screen\x1b[2J cr\r lf\n tab\t ok\x7f c1\x9b",
        "center30": ("bell\x07 screen\x1b[2J cr\r lf\n tab\t ok\x7f c1\x9b"),
        "mark_matches": (
            "\x1b[7mbel\x1b[27ml\x1b[7m\x07 sc\x1b[27mreen\x1b[2J cr\r lf\n tab\t ok\x7f c1\x9b"
        ),
    },
    "multi": {
        "width": 25,
        "wrap10": ["line one", "line two", "", "line four"],
        "wrap40": ["line one", "line two", "", "line four"],
        "hard_wrap10": ["line one", "line two", "", "line four"],
        "clip5": "line ",
        "clip40": "line one\nline two\n\nline four",
        "clip_ellipsis5": "line…",
        "clip_ellipsis40": "line one\nline two\n\nline four",
        "truncate_start5": "…four",
        "sanitize_text": "line one\nline two\n\nline four",
        "sanitize_line": "line oneline twoline four",
        "pad20": "line one\nline two\n\nline four",
        "center30": "  line one\nline two\n\nline four",
        "mark_matches": ("\x1b[7mlin\x1b[27me\x1b[7m one\x1b[27m\nline two\n\nline four"),
    },
    "crlf": {
        "width": 3,
        "wrap10": ["a\r", "b\r", "c"],
        "wrap40": ["a\r", "b\r", "c"],
        "hard_wrap10": ["a\r", "b\r", "c"],
        "clip5": "a\r\nb\r\nc",
        "clip40": "a\r\nb\r\nc",
        "clip_ellipsis5": "a\r\nb\r\nc",
        "clip_ellipsis40": "a\r\nb\r\nc",
        "truncate_start5": "a\r\nb\r\nc",
        "sanitize_text": "a\nb\nc",
        "sanitize_line": "abc",
        "pad20": "a\r\nb\r\nc                 ",
        "center30": "             a\r\nb\r\nc",
        "mark_matches": "\x1b[7ma\r\n\x1b[27mb\x1b[7m\r\nc",
    },
    "mix": {
        "width": 13,
        "wrap10": ["ab─cd世ef", "😀gh"],
        "wrap40": ["ab─cd世ef😀gh"],
        "hard_wrap10": ["ab─cd世ef", "😀gh"],
        "clip5": "ab─cd",
        "clip40": "ab─cd世ef😀gh",
        "clip_ellipsis5": "ab─c…",
        "clip_ellipsis40": "ab─cd世ef😀gh",
        "truncate_start5": "…😀gh",
        "sanitize_text": "ab─cd世ef😀gh",
        "sanitize_line": "ab─cd世ef😀gh",
        "pad20": "ab─cd世ef😀gh       ",
        "center30": "        ab─cd世ef😀gh",
        "mark_matches": "\x1b[7mab─\x1b[27mc\x1b[7md世ef\x1b[27m😀gh",
    },
    "edge_wrap": {
        "width": 31,
        "wrap10": ["leading", "and", "trailing", "spaces"],
        "wrap40": ["leading and trailing spaces"],
        "hard_wrap10": ["  leading ", "and traili", "ng spaces ", " "],
        "clip5": "  lea",
        "clip40": "  leading and trailing spaces  ",
        "clip_ellipsis5": "  le…",
        "clip_ellipsis40": "  leading and trailing spaces  ",
        "truncate_start5": "…es  ",
        "sanitize_text": "  leading and trailing spaces  ",
        "sanitize_line": "  leading and trailing spaces  ",
        "pad20": "  leading and trailing spaces  ",
        "center30": "  leading and trailing spaces ",
        "mark_matches": ("\x1b[7m  l\x1b[27me\x1b[7madin\x1b[27mg and trailing spaces  "),
    },
    "box": {
        "width": 15,
        "wrap10": ["┌─┬─┐", "│ │ │", "└─┴─┘"],
        "wrap40": ["┌─┬─┐", "│ │ │", "└─┴─┘"],
        "hard_wrap10": ["┌─┬─┐", "│ │ │", "└─┴─┘"],
        "clip5": "┌─┬─┐\n",
        "clip40": "┌─┬─┐\n│ │ │\n└─┴─┘",
        "clip_ellipsis5": "┌─┬─…",
        "clip_ellipsis40": "┌─┬─┐\n│ │ │\n└─┴─┘",
        "truncate_start5": "…─┴─┘",
        "sanitize_text": "┌─┬─┐\n│ │ │\n└─┴─┘",
        "sanitize_line": "┌─┬─┐│ │ │└─┴─┘",
        "pad20": "┌─┬─┐\n│ │ │\n└─┴─┘     ",
        "center30": "       ┌─┬─┐\n│ │ │\n└─┴─┘",
        "mark_matches": "\x1b[7m┌─┬\x1b[27m─\x1b[7m┐\n│ \x1b[27m│ │\n└─┴─┘",
    },
}

_GOLDEN_OPS = {
    "width": lambda text: ansi.width(text),
    "wrap10": lambda text: ansi.wrap(text, 10),
    "wrap40": lambda text: ansi.wrap(text, 40),
    "hard_wrap10": lambda text: ansi.hard_wrap(text, 10),
    "clip5": lambda text: ansi.clip(text, 5),
    "clip40": lambda text: ansi.clip(text, 40),
    "clip_ellipsis5": lambda text: ansi.clip_ellipsis(text, 5),
    "clip_ellipsis40": lambda text: ansi.clip_ellipsis(text, 40),
    "truncate_start5": lambda text: ansi.truncate_start(text, 5),
    "sanitize_text": lambda text: ansi.sanitize_text(text),
    "sanitize_line": lambda text: ansi.sanitize_line(text),
    "pad20": lambda text: ansi.pad(text, 20),
    "center30": lambda text: ansi.center(text, 30),
    "mark_matches": lambda text: ansi.mark_matches(text, [(0, 2), (1, 3), (4, 8)]),
}


class TestFrozenOutput:
    """Every measurement and transformation is byte-identical to the baseline."""

    @pytest.mark.parametrize("name", sorted(GOLDEN_INPUTS))
    def test_output_matches_baseline(self, name):
        text = GOLDEN_INPUTS[name]
        expected = GOLDEN_OUTPUTS[name]
        for op, fn in _GOLDEN_OPS.items():
            assert fn(text) == expected[op], f"{op} changed for {name!r}"


class TestWidthMemo:
    """``width`` memoizes, so the policy reset points have to reach its cache."""

    def test_both_names_are_one_cache(self):
        # The conftest and the ambiguous-width tests clear the width memo
        # through the private name; if that were a second cache, they would
        # leave the measured one warm. Two names, one measurement.
        assert ansi.width("memo-probe-row") == ansi._width_cached("memo-probe-row")
        assert ansi._width_cached.cache_info().hits >= 1

    def test_the_policy_reset_clears_the_measurement(self, monkeypatch):
        monkeypatch.delenv("VX_AMBIGUOUS_WIDTH", raising=False)
        ansi.set_ambiguous(None)
        assert ansi.width("─") == 1
        monkeypatch.setenv("VX_AMBIGUOUS_WIDTH", "wide")
        ansi.set_ambiguous(None)
        assert ansi.width("─") == 2
        ansi.set_ambiguous(None)


class TestWrapWideGlyphs:
    def test_vs16_emoji_counts_two_cells_when_wrapping(self):
        lines = ansi.wrap("Text with emoji ❤️ and", 17)
        assert all(ansi.width(line) <= 17 for line in lines)

    def test_zwj_family_is_one_two_cell_glyph(self):
        assert ansi.wrap("👨\u200d👩\u200d👧 family", 9) == ["👨\u200d👩\u200d👧 family"]

    def test_switching_ambiguous_policy_clears_canvas_caches(self):
        from ctx.term import canvas

        try:
            ansi.set_ambiguous(False)
            canvas.compose([canvas.Layer(["abcé"], x=-2, y=2)], cols=4, rows=3)
            ansi.set_ambiguous(True)
            out = canvas.compose([canvas.Layer(["abcé"], x=-2, y=2)], cols=4, rows=3)
            assert all(ansi.width(row) == 4 for row in out)
        finally:
            ansi.set_ambiguous(None)
