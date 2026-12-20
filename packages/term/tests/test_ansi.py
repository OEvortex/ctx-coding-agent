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
