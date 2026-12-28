"""Unicode, locale and wide-glyph compatibility regressions for ctx.term.

Cell widths are pinned to what a real terminal advances over (measured with a
cursor-position report through tmux): non-spacing marks and invisible format
controls take no cell, decomposed Hangul clusters into one syllable, tag
sequences inside a subdivision flag take no extra cell, and ambiguous glyphs
follow the locale only when the locale actually selected a CJK language.
"""

from __future__ import annotations

import pytest
from ctx.term import ansi, canvas, formatting, layout
from ctx.term.style import Style, apply_style


@pytest.fixture
def wide_ambiguous(monkeypatch):
    monkeypatch.setenv("VX_AMBIGUOUS_WIDTH", "wide")
    ansi.set_ambiguous(None)
    yield
    monkeypatch.delenv("VX_AMBIGUOUS_WIDTH", raising=False)
    ansi.set_ambiguous(None)


def _clear_width_caches() -> None:
    ansi.char_width.cache_clear()
    ansi.width.cache_clear()
    ansi._clip_cached.cache_clear()
    ansi._clip_ellipsis_cached.cache_clear()
    ansi._pad_cached.cache_clear()
    ansi._wrap_cached.cache_clear()
    ansi._hard_wrap_cached.cache_clear()
    ansi._lane = None


class TestMeasuredWidths:
    @pytest.mark.parametrize(
        ("text", "cells"),
        [
            ("क\u0902", 1),  # Devanagari anusvara: Mn with combining class 0
            ("क\u0941", 1),
            ("a\u034fb", 2),  # combining grapheme joiner
            ("a\u20dd", 1),  # enclosing circle: Me
            ("a\u07a6b", 2),  # Thaana vowel sign: Mn, combining class 0
            ("\u1112\u1161\u11ab", 2),  # NFD Hangul syllable: jamo cluster
            ("\u1100\ud7b0", 2),  # extended final jamo joins the syllable
            ("a\u200eb", 2),  # LRM
            ("a\u202eb", 2),  # right-to-left override
            ("a\u2067b", 2),  # right-to-left isolate
            ("a\u180eb", 2),  # Mongolian vowel separator
            ("a\ufff9b", 2),  # interlinear annotation anchor
            ("\u0600", 1),  # Arabic number sign advances a cell
            ("a\u070fb", 3),  # Syriac abbreviation mark advances a cell
            ("a\u00adb", 3),  # soft hyphen advances a cell (narrow locale)
        ],
    )
    def test_zero_and_visible_format_characters(self, text, cells):
        assert ansi.width(text) == cells

    def test_a_tag_flag_is_one_glyph(self):
        england = "🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"
        assert ansi.width(england) == 2

    @pytest.mark.parametrize(
        ("text", "cells"),
        [
            ("🇮🇳", 2),
            ("🇺🇸", 2),
            ("👨‍👩‍👧‍👦", 2),
            ("👩‍💻", 2),
            ("1️⃣", 2),
            ("❤️", 2),
            ("❤︎", 1),
            ("👍🏽", 2),
            ("☺️", 2),
            ("😀", 2),
        ],
    )
    def test_emoji_clusters_share_their_glyph_cells(self, text, cells):
        assert ansi.width(text) == cells


class TestLocalePolicy:
    @staticmethod
    def _locales(monkeypatch, **env):
        for name in ("LC_ALL", "LC_CTYPE", "LANG"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        _clear_width_caches()

    def test_an_injected_ctype_does_not_hide_a_cjk_lang(self, monkeypatch):
        # Python's C-locale coercion (and uv) sets LC_CTYPE=C.UTF-8 when the
        # requested CJK locale is not installed; the user's LANG still says CJK.
        self._locales(monkeypatch, LC_CTYPE="C.UTF-8", LANG="ja_JP.UTF-8")
        assert ansi.ambiguous() is True
        assert ansi.width("─") == 2

    def test_an_explicit_c_locale_all_still_wins(self, monkeypatch):
        self._locales(monkeypatch, LC_ALL="C", LANG="ja_JP.UTF-8")
        assert ansi.ambiguous() is False
        assert ansi.width("─") == 1

    def test_c_utf8_ctype_alone_is_narrow(self, monkeypatch):
        self._locales(monkeypatch, LC_CTYPE="C.UTF-8")
        assert ansi.ambiguous() is False


class TestStyledWrapContinuation:
    def test_a_hard_split_word_reopens_its_colour_on_every_row(self):
        rows = ansi.wrap("\x1b[31m中文abcdef\x1b[0m", 6)
        assert [ansi.strip_ansi(row) for row in rows] == ["中文ab", "cdef"]
        assert all(row.startswith("\x1b[31m") for row in rows)
        assert rows[-1].endswith("\x1b[0m")

    def test_every_continuation_row_carries_the_active_style(self):
        rows = ansi.wrap("\x1b[1mhello 中world\x1b[0m", 6)
        assert [ansi.strip_ansi(row) for row in rows] == ["hello", "中worl", "d"]
        assert all(row.startswith("\x1b[1m") for row in rows)

    def test_resuming_a_grown_styled_paragraph_matches_a_full_wrap(self):
        full_text = "\x1b[31mhello 中world\x1b[0m"
        for length in range(1, len(full_text) + 1):
            part = full_text[:length]
            assert list(ansi.wrap_cached(part, 6)) == ansi.wrap(part, 6)


class TestTruncationClusters:
    def test_trim_start_drops_a_dangling_joiner(self):
        trimmed = ansi.trim_start("a/👨‍👩‍👧‍👦", 3)
        assert trimmed == "…👨‍👩‍👧‍👦"
        assert ansi.width(trimmed) == 3
        assert "\u200d" not in trimmed[1:2]

    def test_trim_start_drops_a_dangling_combining_mark(self):
        trimmed = ansi.trim_start("a/\u0301bc", 2)
        assert trimmed == "…c"

    def test_shorten_path_keeps_a_zwj_emoji_whole(self):
        short = formatting.shorten_path("a/👨‍👩‍👧‍👦", 3)
        assert short == "…👨‍👩‍👧‍👦"
        assert ansi.width(short) == 3

    def test_shorten_path_never_returns_a_bare_joiner_tail(self):
        for width in range(1, 8):
            short = formatting.shorten_path("x/👨‍👩‍👧‍👦", width)
            assert ansi.width(short) <= width
            assert "\u200d" not in (short[1:2] if short.startswith("…") else short[:1])

    def test_ambiguous_wide_ellipsis_is_measured_by_the_formatters(self, wide_ambiguous):
        assert ansi.width("…") == 2
        assert formatting.shorten_path("abcdef/ghij", 1) == ""
        assert formatting.shorten_path("abcdef/ghij", 2) == "…"
        assert formatting.truncate_words("hello world", 1) == ""
        assert formatting.truncate_words("hello world", 2) == "…"
        for width in range(0, 10):
            assert ansi.width(formatting.shorten_path("abcdef/ghij", width)) <= width
            assert ansi.width(formatting.truncate_words("hello world", width)) <= width


class TestLayoutEdgeWidths:
    def test_negative_and_zero_widths_produce_empty_not_negative_rects(self):
        for width in (-5, 0):
            for rect in layout.row([10, 3], width, gap=1):
                assert rect.width >= 0 and rect.height >= 0
            for rect in layout.column([1, 1], width, height=-1, gap=1):
                assert rect.width >= 0 and rect.height >= 0
            for rect in layout.grid([10, 20], width, columns="1fr 2fr", gap=1):
                assert rect.width >= 0 and rect.height >= 0
            assert all(width_ >= 0 for width_ in layout.grid_tracks("10ch 1fr 2fr", width))
            assert all(
                size >= 0
                for _, rect in layout.split(width, ["50%", None])
                for size in (rect.width,)
            )

    def test_zero_column_layout_is_still_full_height(self):
        rects = layout.column([layout.Item(height=2), layout.Item(height=1)], 8, height=5)
        assert [rect.height for rect in rects] == [2, 1]


class TestCanvasWideGlyphEdges:
    def test_a_layer_shifted_off_the_left_blanks_the_half_covered_glyph(self):
        assert canvas.compose([canvas.Layer(["中文"], -1, 0)], cols=4, rows=1) == [" 文 "]

    def test_zero_sized_frames_and_widths(self):
        assert canvas.compose([canvas.Layer(["abc"], 0, 0)], cols=0, rows=0) == []
        assert canvas.compose([canvas.Layer(["中文"], 0, 0, width=1, height=1)], cols=4) == [
            "    "
        ]
        painter = canvas.Painter()
        assert "中" not in painter.paint(["中文"], 1)

    def test_canvas_window_keeps_a_zwj_emoji_whole_at_the_right_edge(self):
        layer = canvas.Layer(["👨‍👩‍👧‍👦x"], 0, 0)
        assert canvas.compose([layer], cols=2, rows=1) == ["👨‍👩‍👧‍👦"]
        assert canvas.compose([canvas.Layer(["❤️x"], 0, 0)], cols=2, rows=1) == ["❤️"]
        assert canvas.compose([canvas.Layer(["a❤️x"], 0, 0)], cols=2, rows=1) == ["a❤"]


class TestColourCapability:
    @staticmethod
    def _env(monkeypatch, **env):
        for name in ("COLORTERM", "NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE", "TERM_PROGRAM"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)

    def test_basic_terms_only_get_sixteen_colour_sgr(self, monkeypatch):
        for term in ("xterm", "vt100", "linux", "screen"):
            self._env(monkeypatch, TERM=term)
            assert ansi.colors() == 16
            assert ansi.fg("#ff0000") == "\x1b[91m"
            assert ansi.bg("#0000ff") == "\x1b[104m"
            assert ansi.fg("#000000", bold=True) == "\x1b[1;30m"

    def test_256_and_truecolor_capabilities(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color")
        assert ansi.colors() == 256
        assert ansi.fg("#ff0000") == "\x1b[38;5;196m"
        self._env(monkeypatch, TERM="xterm", COLORTERM="truecolor")
        assert ansi.colors() == 1 << 24
        assert ansi.fg("#ff0000") == "\x1b[38;2;255;0;0m"
        self._env(monkeypatch, TERM="xterm-kitty")
        assert ansi.colors() == 256

    def test_no_color_suppresses_colour_but_keeps_emphasis(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color", NO_COLOR="1")
        assert ansi.fg("#ff0000") == ""
        assert ansi.fg("#ff0000", bold=True) == ansi.BOLD
        assert ansi.bg("#00ff00") == ""
        rows = apply_style(["hi"], Style(fg="#ff0000", bg="#00ff00", bold=True), width=4)
        assert "\x1b[38;" not in rows[0] and "\x1b[48;" not in rows[0]
        assert "\x1b[1m" in rows[0]

    def test_force_color_beats_no_color(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color", NO_COLOR="1", FORCE_COLOR="1")
        assert ansi.fg("#ff0000") == "\x1b[38;5;196m"

    def test_dumb_terminal_gets_no_colour(self, monkeypatch):
        self._env(monkeypatch, TERM="dumb")
        assert ansi.fg("#ff0000") == ""
        assert ansi.bg("#00ff00") == ""


class TestLinkAtColumns:
    def test_link_hit_testing_follows_zwj_emoji_width(self):
        url = "https://example.test"
        text = ansi.osc8(url, "👨‍👩‍👧‍👦") + "x" + ansi.osc8(url, "y")
        assert ansi.link_at(text, 0) == url
        assert ansi.link_at(text, 1) == url
        assert ansi.link_at(text, 2) is None
        assert ansi.link_at(text, 3) == url

    def test_link_hit_testing_expands_tabs(self):
        url = "https://example.test"
        text = ansi.osc8(url, "a\tb")
        assert ansi.link_at(text, 0) == url
        assert ansi.link_at(text, 8) == url
