"""``ctx.term.diff``: the shapes the transcript paints under an edit.

The golden lists below are literal rows on purpose. A future change to the
gutter, a marker or a fold row has to edit an expected row and say why, which
is the only way the three styles stay stable for the app that adopted them.
"""

from __future__ import annotations

import re
from typing import ClassVar

import pytest
from ctx.term import ansi, diff, theme

LONG_OLD = "".join(f"line {index}\n" for index in range(1, 61))
LONG_NEW = LONG_OLD.replace("line 3\n", "LINE 3\n").replace("line 55\n", "LINE 55\n")

RENAME_OLD = "def run():\n    return 1\n"
RENAME_NEW = "def run():\n    return 2\n"

WIDE_OLD = "x = shorter\n"
WIDE_NEW = "x = a-value-that-keeps-going-past-the-column-edge\n"

CARD_GOLDEN = [
    "  ╭─ ± src/app.py ─────────────────────╮",
    "  │ 1 │   def run():                   │",
    "  │ 2 │ -     return 1                 │",
    "  │ 2 │ +     return 2                 │",
    "  ╰────────────────────────────────────╯",
]

FOLD_CARD_GOLDEN = [
    "  ╭─ ± src/big.py ─────────────────────────╮",
    "  │  1 │   line 1                          │",
    "  │  2 │   line 2                          │",
    "  │  3 │ - line 3                          │",
    "  │  3 │ + LINE 3                          │",
    "  │  4 │   line 4                          │",
    "  │  5 │   line 5                          │",
    "  │  6 │   line 6                          │",
    "  │ ·· │ 45 lines unchanged                │",
    "  │ 52 │   line 52                         │",
    "  │ 53 │   line 53                         │",
    "  │ 54 │   line 54                         │",
    "  │ 55 │ - line 55                         │",
    "  │ 55 │ + LINE 55                         │",
    "  │ 56 │   line 56                         │",
    "  │ 57 │   line 57                         │",
    "  │ 58 │   line 58                         │",
    "  │ ·· │ 2 lines unchanged                 │",
    "  ╰────────────────────────────────────────╯",
]

FOLD_UNIFIED_GOLDEN = [
    "  @@ -1,6 +1,6 @@",
    "   1 │  line 1",
    "   2 │  line 2",
    "   3 │- line 3",
    "   3 │+ LINE 3",
    "   4 │  line 4",
    "   5 │  line 5",
    "   6 │  line 6",
    "       ··· 45 lines unchanged",
    "  @@ -52,7 +52,7 @@",
    "  52 │  line 52",
    "  53 │  line 53",
    "  54 │  line 54",
    "  55 │- line 55",
    "  55 │+ LINE 55",
    "  56 │  line 56",
    "  57 │  line 57",
    "  58 │  line 58",
    "       ··· 2 lines unchanged",
]

SPLIT_GOLDEN = [
    "  1   one           │ 1   one          ",
    "  2 - two           │ 2 + TWO          ",
    "                    │ 3 + three        ",
]


def plain(rows: list[str]) -> list[str]:
    return [ansi.strip_ansi(row) for row in rows]


def bodies(rows: list[str]) -> str:
    """The text columns of every content row, joined back into one line."""
    parts: list[str] = []
    for row in plain(rows):
        match = re.match(r"^[^│]*│. (.*)$", row)
        if match and not row.lstrip().startswith("··"):
            parts.append(match.group(1))
    return "".join(parts)


def oracle_rows(old: str, new: str, cols: int, style: str = "minimal") -> list[str]:
    """What ``ctx.code.tui.blocks.diff`` paints for the same content rows."""
    oracle = pytest.importorskip("ctx.code.tui.blocks.diff")
    from ctx.code.tui.blocks import DiffOutput

    rows = diff._diff_rows(old, new)
    hunks, trailing = diff._hunks(rows, diff.DEFAULT_CONTEXT)
    lines: list[tuple[str, str, str]] = []
    for hunk in hunks:
        if hunk.fold:
            lines.append(("~", str(hunk.fold), ""))
        lines.extend((row.op, str(diff._number(row)), row.text) for row in hunk.rows)
    if trailing:
        lines.append(("~", str(trailing), ""))
    previous = oracle.diff_style()
    oracle.set_diff_style(style)
    try:
        return DiffOutput(lines=lines).rows(cols)
    finally:
        oracle.set_diff_style(previous)


def without_ranges(rows: list[str]) -> list[str]:
    """Rows with the ``@@`` range lines taken out: the oracle never paints them."""
    return [row for row in rows if "@@" not in ansi.strip_ansi(row)]


class TestUnifiedGolden:
    def test_pure_addition(self):
        assert plain(diff.render("one\ntwo\n", "one\ntwo\nthree\n", 40)) == [
            "  1 │  one",
            "  2 │  two",
            "  3 │+ three",
        ]

    def test_pure_deletion(self):
        assert plain(diff.render("one\ntwo\nthree\n", "one\nthree\n", 40)) == [
            "  1 │  one",
            "  2 │- two",
            "  3 │  three",
        ]

    def test_rename_with_edits(self):
        rows = diff.render(RENAME_OLD, RENAME_NEW, 40, path="src/app.py")
        assert plain(rows) == [
            "  ± src/app.py",
            "  1 │  def run():",
            "  2 │-     return 1",
            "  2 │+     return 2",
        ]

    def test_no_change_paints_nothing(self):
        assert diff.render("same\ntext\n", "same\ntext\n", 40) == []

    def test_empty_file_to_non_empty(self):
        assert plain(diff.render("", "one\ntwo\n", 40)) == ["  1 │+ one", "  2 │+ two"]

    def test_non_empty_to_empty(self):
        assert plain(diff.render("one\ntwo\n", "", 40)) == ["  1 │- one", "  2 │- two"]

    def test_gutter_is_as_wide_as_the_largest_number(self):
        old = "\n".join(str(index) for index in range(1, 130)) + "\n"
        new = old.replace("120\n", "hundred and twenty\n")
        rows = plain(diff.render(old, new, 40))
        assert "  120 │- 120" in rows
        assert "  117 │  117" in rows

    def test_styles_land_on_the_theme_slots(self):
        rows = diff.render(RENAME_OLD, RENAME_NEW, 40)
        assert theme.current().diff_removed_style + "-" in rows[1]
        assert theme.current().diff_added_style + "+" in rows[2]
        assert rows[1].startswith(theme.current().dim_style + "  2 │")


class TestUnifiedParity:
    """``blocks/diff.py`` is the oracle for the unified shape.

    The block renders through this module since the consumer adopted it, so
    these rows also pin that adapter's style mapping: a rename of a style or
    a dropped option shows up as a diff here.
    """

    @pytest.mark.parametrize(
        ("old", "new", "cols"),
        [
            ("one\ntwo\n", "one\ntwo\nthree\n", 40),
            ("one\ntwo\nthree\n", "one\nthree\n", 40),
            (RENAME_OLD, RENAME_NEW, 40),
            (LONG_OLD, LONG_NEW, 60),
            (WIDE_OLD, WIDE_NEW, 40),
            ("名前 = 1\nok\n", "名前 = 2\nok\n", 40),
            ("", "one\ntwo\n", 40),
            (WIDE_OLD, WIDE_NEW, 24),
        ],
    )
    def test_same_bytes_as_the_oracle(self, old, new, cols):
        mine = without_ranges(diff.render(old, new, cols))
        assert mine == oracle_rows(old, new, cols)

    def test_range_rows_are_the_only_addition(self):
        rows = diff.render(LONG_OLD, LONG_NEW, 60)
        assert len(rows) - len(without_ranges(rows)) == 2
        one = diff.render(LONG_OLD, LONG_OLD.replace("line 3\n", "X\n"), 60)
        assert len(one) == len(without_ranges(one))

    def test_path_header_matches_the_oracle_label(self):
        assert (
            plain(diff.render(RENAME_OLD, RENAME_NEW, 40, path="src/app.py"))[0]
            == "  ± src/app.py"
        )


class TestCardGolden:
    def test_card_is_exactly_as_wide_as_asked(self):
        rows = plain(diff.render(RENAME_OLD, RENAME_NEW, 40, path="src/app.py", style="card"))
        assert rows == CARD_GOLDEN
        assert {
            ansi.width(row) for row in diff.render(RENAME_OLD, RENAME_NEW, 40, style="card")
        } == {40}

    def test_card_folds_and_keeps_two_digit_numbers_aligned(self):
        rows = plain(diff.render(LONG_OLD, LONG_NEW, 44, path="src/big.py", style="card"))
        assert rows == FOLD_CARD_GOLDEN

    def test_card_without_a_path_has_a_plain_box(self):
        rows = plain(diff.render("a\n", "b\n", 40, style="card"))
        assert rows[0] == "  ╭────────────────────────────────────╮"
        assert rows[-1] == "  ╰────────────────────────────────────╯"

    def test_card_body_matches_the_oracle_and_fits_its_box(self):
        # The oracle used to paint its rows one cell wider than its own border
        # (41 cells at cols=40) and this test had to state that; it now renders
        # through this module, so the two agree and both stay inside the box.
        mine = diff.render(LONG_OLD, LONG_NEW, 60, style="card")
        theirs = oracle_rows(LONG_OLD, LONG_NEW, 60, style="card")
        assert mine == theirs
        assert max(ansi.width(row) for row in mine) <= 60

    def test_card_tints_the_changed_rows(self):
        rows = diff.render("a\n", "b\n", 40, style="card")
        assert diff.REMOVED_TINT in rows[1]
        assert diff.ADDED_TINT in rows[2]
        assert diff.REMOVED_TINT not in rows[0]


class TestSplitGolden:
    def test_old_and_new_side_by_side(self):
        assert plain(diff.render("one\ntwo\n", "one\nTWO\nthree\n", 40, style="split")) == (
            SPLIT_GOLDEN
        )

    def test_split_has_a_ruled_header_and_folds(self):
        rows = plain(diff.render(LONG_OLD, LONG_NEW, 60, path="src/big.py", style="split"))
        assert rows[0].startswith("  ── ± src/big.py ──")
        assert any("45 lines unchanged" in row for row in rows)
        assert any("│" in row and "52   line 52" in row for row in rows)

    def test_split_wraps_a_long_line_inside_its_column(self):
        rows = diff.render(WIDE_OLD, WIDE_NEW, 40, style="split")
        assert all(ansi.width(row) <= 40 for row in rows)
        assert any("↪" in ansi.strip_ansi(row) for row in rows)


class TestFolding:
    def test_two_hunks_print_their_ranges(self):
        assert plain(diff.render(LONG_OLD, LONG_NEW, 60)) == FOLD_UNIFIED_GOLDEN

    def test_a_single_hunk_prints_no_range_row(self):
        rows = plain(diff.render("one\ntwo\n", "one\nTWO\n", 40))
        assert not any("@@" in row for row in rows)

    def test_context_narrows_a_hunk(self):
        rows = plain(diff.render(LONG_OLD, LONG_NEW, 60, context=1))
        assert "       ··· 1 line unchanged" in rows
        assert "  @@ -2,3 +2,3 @@" in rows
        assert "   6 │  line 6" not in rows

    def test_context_zero_folds_everything_between_changes(self):
        rows = plain(diff.render(LONG_OLD, LONG_NEW, 60, context=0))
        assert rows[1] == "  @@ -3 +3 @@"
        assert rows == [
            "       ··· 2 lines unchanged",
            "  @@ -3 +3 @@",
            "   3 │- line 3",
            "   3 │+ LINE 3",
            "       ··· 51 lines unchanged",
            "  @@ -55 +55 @@",
            "  55 │- line 55",
            "  55 │+ LINE 55",
            "       ··· 5 lines unchanged",
        ]

    def test_fold_row_counts_one_line_in_the_singular(self):
        rows = plain(diff.render("a\nb\nc\n", "A\nb\nC\n", 40, context=0))
        assert rows == [
            "  @@ -1 +1 @@",
            "  1 │- a",
            "  1 │+ A",
            "      ··· 1 line unchanged",
            "  @@ -3 +3 @@",
            "  3 │- c",
            "  3 │+ C",
        ]


class TestWrapping:
    def test_a_long_line_wraps_with_a_continuation_mark(self):
        assert plain(diff.render(WIDE_OLD, WIDE_NEW, 40)) == [
            "  1 │- x = shorter",
            "  1 │+ x =",
            "    │↪ a-value-that-keeps-going-past-th",
            "    │↪ e-column-edge",
        ]

    def test_the_line_number_is_printed_once(self):
        rows = plain(diff.render("", "y = " + "z" * 90 + "\n", 40))
        assert rows[0] == "  1 │+ y ="
        assert all(row.startswith("    │↪") for row in rows[1:])

    def test_a_wide_glyph_is_never_split(self):
        text = "名前" * 30
        rows = diff.render("", text + "\n", 40)
        assert all(ansi.width(row) <= 40 for row in rows)
        assert bodies(rows) == text

    def test_a_row_that_fits_is_one_row(self):
        # 39 cells in a 40-column view: the row fits and takes the no-tokenizer
        # exit, so it must come back whole -- trailing spaces still trimmed,
        # inner runs of spaces still kept.
        assert plain(diff.render("x    = 39" + " " * 30 + "\n", "x    = 40\n", 40)) == [
            "  1 │- x    = 39",
            "  1 │+ x    = 40",
        ]
        # Past the column it wraps, as before.
        assert plain(diff.render("x    = " + "y " * 40 + "\n", "", 40))[:2] == [
            "  1 │- x    = y y y y y y y y y y y y y",
            "    │↪ y y y y y y y y y y y y y y y y",
        ]

    def test_a_very_long_single_line_wraps_without_blowing_up(self):
        """A minified file is one huge line: building it must stay linear."""
        text = "".join(f"w{index} " for index in range(12000))
        rows = diff.render("", text + "\n", 40)
        painted = "".join(
            body.split("│", 1)[1].lstrip("-+↪ ").rstrip() + " " for body in plain(rows)
        )
        assert painted.split() == text.split()
        assert all(ansi.width(row) <= 40 for row in rows)

    def test_no_row_passes_the_column(self):
        cases = [
            ("", "one\ntwo\n"),
            (WIDE_OLD, WIDE_NEW),
            (LONG_OLD, LONG_NEW),
            ("名前 = 1\n*****", "名前 = 2\n******"),
        ]
        for old, new in cases:
            for style in diff.STYLES:
                for cols in (20, 24, 33, 40, 80, 121):
                    rows = diff.render(old, new, cols, style=style)
                    assert all(ansi.width(row) <= cols for row in rows), (style, cols, old, new)

    @pytest.mark.parametrize("style", diff.STYLES)
    def test_no_row_passes_a_pane_narrower_than_the_gutter(self, style):
        # The gutter, the marker and a box edge are pinned cells: below the
        # width they need there is no text column left, and the row used to
        # run one to three cells past the pane and wrap on the terminal.
        old, new = "a\nb\nc\nd\n", "a\nB\nc\nE\n"
        window = [(" ", 1, "one"), ("-", 12345, "old"), ("+", 12346, "new"), ("~", 3, "x")]
        for cols in range(1, 20):
            for rows in (
                diff.render(old, new, cols, path="a.py", style=style),
                diff.render_rows(window, cols, path="a.py", style=style),
            ):
                assert all(ansi.width(row) <= cols for row in rows), (style, cols)


class TestSanitising:
    def test_escapes_from_content_never_reach_the_terminal(self):
        rows = diff.render(
            "a\x1b[2Jb\nc\x1b]0;pwned\x07d\n", "a\x1b[2Jc\nc\x1b]0;pwned\x07e\n", 40
        )
        for row in rows:
            assert "\x1b[2J" not in row
            assert "pwned" not in row
        assert plain(rows)[0] == "  1 │- ab"

    def test_no_control_character_survives_in_the_painted_text(self):
        rows = diff.render("a\x00b\x07c\n", "a\x00b\x08d\n", 40)
        for row in rows:
            assert not [char for char in ansi.strip_ansi(row) if ord(char) < 32]

    def test_a_tab_expands_to_the_next_stop(self):
        assert plain(diff.render("a\tb\n", "a\tc\n", 40)) == [
            "  1 │- a       b",
            "  1 │+ a       c",
        ]

    def test_runs_of_spaces_in_code_are_kept(self):
        assert plain(diff.render("x    = 1\n", "x    = 2\n", 40)) == [
            "  1 │- x    = 1",
            "  1 │+ x    = 2",
        ]

    def test_trailing_whitespace_is_dropped(self):
        assert plain(diff.render("a   \n", "a  \n", 40)) == []

    def test_no_colour_means_no_escapes(self, monkeypatch):
        monkeypatch.setenv("TERM", "dumb")
        monkeypatch.setenv("NO_COLOR", "1")
        theme.apply_theme(theme.VX_DARK)
        for style in diff.STYLES:
            rows = diff.render(RENAME_OLD, RENAME_NEW, 40, style=style)
            assert rows
            assert not [row for row in rows if "\x1b" in row]


class TestBinary:
    def test_nul_bytes_paint_one_binary_row(self):
        rows = diff.render("a\x00b", "a\x00c", 40, path="bin/x.dat")
        assert plain(rows) == ["  ± bin/x.dat · binary"]
        assert "\x00" not in rows[0]

    def test_binary_holds_for_every_style(self):
        for style in diff.STYLES:
            rows = plain(diff.render("\x00", "\x01", 40, style=style))
            assert rows == ["  binary"]

    def test_one_nul_side_is_enough(self):
        assert plain(diff.render("", "\x00z", 40)) == ["  binary"]


class TestPatch:
    PATCH = (
        "diff --git a/src/x.py b/src/x.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -1,3 +1,3 @@ def f():\n"
        " import os\n"
        "-x = 1\n"
        "+x = 2\n"
        " y = 3\n"
        "@@ -20,2 +20,3 @@\n"
        " def g():\n"
        "     pass\n"
        "+z = 9\n"
        "diff --git a/old.py b/new.py\n"
        "similarity index 90%\n"
        "rename from old.py\n"
        "rename to new.py\n"
        "--- a/old.py\n"
        "+++ b/new.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-a\n"
        "+A\n"
        " b\n"
        "diff --git a/bin.dat b/bin.dat\n"
        "index 5555555..6666666 100644\n"
        "Binary files a/bin.dat and b/bin.dat differ\n"
    )

    def test_every_file_gets_a_header_and_rows(self):
        assert plain(diff.render_patch(self.PATCH, 60)) == [
            "  ± src/x.py",
            "  @@ -1,3 +1,3 @@",
            "   1 │  import os",
            "   2 │- x = 1",
            "   2 │+ x = 2",
            "   3 │  y = 3",
            "       ··· 16 lines unchanged",
            "  @@ -20,2 +20,3 @@",
            "  20 │  def g():",
            "  21 │      pass",
            "  22 │+ z = 9",
            "  ± new.py",
            "  1 │- a",
            "  1 │+ A",
            "  2 │  b",
            "  ± bin.dat · binary",
        ]

    def test_context_narrows_a_hunk_the_patch_already_folded(self):
        rows = plain(diff.render_patch(self.PATCH, 60, context=1))
        assert "   2 │- x = 1" in rows
        assert "  @@ -21 +21,2 @@" in rows
        assert "       ··· 17 lines unchanged" in rows

    def test_a_deleted_line_that_looks_like_a_header_stays_content(self):
        patch = "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n--- x\n+x\n keep\n"
        assert plain(diff.render_patch(patch, 40)) == [
            "  ± x.py",
            "  1 │- -- x",
            "  1 │+ x",
            "  2 │  keep",
        ]

    def test_missing_newline_marker_is_ignored(self):
        patch = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n"
        assert plain(diff.render_patch(patch, 40))[-1] == "  1 │+ b"

    def test_hunk_counts_that_lie_do_not_swallow_the_next_file(self):
        patch = (
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,9 +1,9 @@\n-a\n+b\n"
            "diff --git a/y.py b/y.py\n--- a/y.py\n+++ b/y.py\n@@ -1 +1 @@\n-c\n+d\n"
        )
        assert plain(diff.render_patch(patch, 40)) == [
            "  ± x.py",
            "  1 │- a",
            "  1 │+ b",
            "  ± y.py",
            "  1 │- c",
            "  1 │+ d",
        ]

    def test_a_pure_insertion_names_the_line_it_follows(self):
        patch = "--- a/x.py\n+++ b/x.py\n@@ -3,0 +4,2 @@\n+one\n+two\n@@ -9,0 +12 @@\n+late\n"
        rows = plain(diff.render_patch(patch, 40))
        assert rows[0] == "  ± x.py"
        assert rows[1] == "       ··· 2 lines unchanged"
        assert rows[2] == "  @@ -3,0 +4,2 @@"
        assert "  @@ -11,0 +12 @@" in rows

    def test_card_and_split_take_a_patch_too(self):
        for style in ("card", "split"):
            rows = diff.render_patch(self.PATCH, 60, style=style)
            assert rows
            assert all(ansi.width(row) <= 60 for row in rows)

    def test_an_empty_patch_paints_nothing(self):
        assert diff.render_patch("", 40) == []


class TestEmphasis:
    def test_off_by_default(self):
        rows = diff.render("x = one\n", "x = two\n", 40)
        assert not [row for row in rows if "\x1b[7m" in row]

    def test_only_the_changed_word_is_reversed(self):
        rows = diff.render("def add(a, b):\n", "def add(a, c):\n", 40, emphasis=True)
        assert "\x1b[7mb):\x1b[27m" in rows[0]
        assert "\x1b[7mc):\x1b[27m" in rows[1]
        assert ansi.strip_ansi(rows[0]) == "  1 │- def add(a, b):"

    def test_a_rewritten_line_marks_nothing(self):
        rows = diff.render("alpha\n", "zulu\n", 40, emphasis=True)
        assert not [row for row in rows if "\x1b[7m" in row]


class TestOptions:
    def test_unknown_style_is_refused(self):
        with pytest.raises(ValueError, match="Unknown diff style"):
            diff.render("a\n", "b\n", 40, style="fancy")

    def test_unknown_style_slot_is_refused(self):
        with pytest.raises(ValueError, match="Unknown diff style slot"):
            diff.render("a\n", "b\n", 40, styles={"added_colour": "\x1b[35m"})

    def test_a_host_can_hand_in_its_own_slots(self):
        rows = diff.render("a\n", "b\n", 40, styles={"added": "\x1b[35m"})
        assert "\x1b[35mb" in rows[1]

    def test_path_defaults_to_none(self):
        assert not plain(diff.render("a\n", "b\n", 40))[0].startswith("  ±")

    def test_lazy_submodule_access(self):
        import ctx.term as term

        assert term.diff.render("a\n", "b\n", 40) == diff.render("a\n", "b\n", 40)


class TestThemedTints:
    """The tints and the number column come from the theme, not constants."""

    @staticmethod
    def _themed(**slots):
        from dataclasses import replace

        return theme.apply_theme(replace(theme.VX_DARK, **slots))

    def test_added_and_removed_rows_use_the_theme_tints(self):
        self._themed(diff_added_bg_style="\x1b[48;5;22m", diff_removed_bg_style="\x1b[48;5;52m")
        rows = diff.render("a\n", "b\n", 40, style="card")
        assert "\x1b[48;5;22m" in rows[2]
        assert "\x1b[48;5;52m" in rows[1]

    def test_a_theme_without_tints_falls_back_to_the_library_ones(self):
        self._themed(diff_added_bg_style="", diff_removed_bg_style="")
        rows = diff.render("a\n", "b\n", 40, style="card")
        assert diff.ADDED_TINT in rows[2]
        assert diff.REMOVED_TINT in rows[1]

    def test_the_built_ins_carry_their_own_tints(self):
        assert theme.VX_DARK.diff_added_bg_style == diff.ADDED_TINT
        assert theme.VX_DARK.diff_removed_bg_style == diff.REMOVED_TINT
        assert theme.VX_LIGHT.diff_added_bg_style != theme.VX_DARK.diff_added_bg_style

    def test_a_styles_override_beats_the_theme(self):
        self._themed(diff_added_bg_style="\x1b[48;5;22m")
        rows = diff.render("a\n", "b\n", 40, style="card", styles={"added_bg": "\x1b[48;5;93m"})
        assert "\x1b[48;5;93m" in rows[2]
        assert "\x1b[48;5;22m" not in rows[2]

    def test_the_gutter_slot_styles_the_number_column(self):
        self._themed(diff_gutter_style="\x1b[38;5;208m")
        row = diff.render("a\n", "b\n", 40)[0]
        assert "\x1b[38;5;208m1\x1b[38;5;245m" in row

    def test_a_default_gutter_costs_no_extra_escape(self):
        theme.apply_theme(theme.VX_DARK)
        row = diff.render("a\n", "b\n", 40)[0]
        assert row.startswith(f"{theme.VX_DARK.dim_style}  1 │")


class TestRenderRows:
    """A host that already holds the rows hands them in instead of re-diffing."""

    @staticmethod
    def _window(old: str, new: str, cols: int) -> list[tuple[str, str, str]]:
        rows = diff._diff_rows(old, new)
        hunks, trailing = diff._hunks(rows, diff.DEFAULT_CONTEXT)
        lines: list[tuple[str, str, str]] = []
        for hunk in hunks:
            if hunk.fold:
                lines.append(("~", str(hunk.fold), ""))
            lines.extend((row.op, str(diff._number(row)), row.text) for row in hunk.rows)
        if trailing:
            lines.append(("~", str(trailing), ""))
        return lines

    @pytest.mark.parametrize(
        ("old", "new", "cols"),
        [
            ("one\ntwo\n", "one\ntwo\nthree\n", 40),
            ("one\ntwo\nthree\n", "one\nthree\n", 40),
            (LONG_OLD, LONG_NEW, 60),
            (WIDE_OLD, WIDE_NEW, 24),
            ("名前 = 1\nok\n", "名前 = 2\nok\n", 40),
        ],
    )
    def test_a_window_paints_what_render_paints_minus_the_ranges(self, old, new, cols):
        lines = self._window(old, new, cols)
        assert diff.render_rows(lines, cols) == without_ranges(diff.render(old, new, cols))

    def test_a_window_never_paints_a_range_row(self):
        rows = diff.render_rows(self._window(LONG_OLD, LONG_NEW, 60), 60)
        assert not any("@@" in ansi.strip_ansi(row) for row in rows)

    def test_an_empty_number_paints_a_blank_gutter(self):
        rows = plain(diff.render_rows([("+", "", "x = 1")], 40))
        assert rows == ["    │+ x = 1"]

    def test_a_fold_row_counts_the_lines_it_hides(self):
        rows = plain(
            diff.render_rows(
                [("+", "1", "a"), ("~", "7", ""), ("+", "9", "b"), ("~", "2", "")], 40
            )
        )
        assert rows == [
            "  1 │+ a",
            "      ··· 7 lines unchanged",
            "  9 │+ b",
            "      ··· 2 lines unchanged",
        ]

    def test_the_card_paints_a_host_window_as_a_box(self):
        rows = plain(
            diff.render_rows(
                [(" ", "1", "one"), ("-", "2", "two"), ("+", "2", "TWO")],
                30,
                path="a.py",
                style="card",
            )
        )
        assert rows[0].startswith("  ╭─ ± a.py ─")
        assert any(row.rstrip().endswith("╯") for row in rows)
        assert rows[-1].startswith("  ╰")
        assert all(ansi.width(row) <= 30 for row in rows)

    def test_no_rows_is_no_output(self):
        assert diff.render_rows([], 40) == []
        assert plain(diff.render_rows([("~", "3", "")], 40)) == ["      ··· 3 lines unchanged"]

    def test_an_unknown_op_is_skipped(self):
        assert plain(diff.render_rows([("?", "1", "x"), ("+", "1", "y")], 40)) == ["  1 │+ y"]


class TestSoftAndBar:
    """The two marking styles the tool rows use: a tint, or one accent cell."""

    ROWS: ClassVar[list[tuple[str, str, str]]] = [
        (" ", "1", "one"),
        ("-", "2", "two"),
        ("+", "2", "TWO"),
    ]

    def test_soft_tints_every_changed_row_to_the_full_column(self):
        rows = diff.render_rows(self.ROWS, 40, style="soft")
        tinted = [row for row in rows if diff.REMOVED_TINT in row or diff.ADDED_TINT in row]
        assert len(tinted) == 2
        assert all(ansi.width(row) == 40 for row in tinted)
        assert diff.ADDED_TINT not in rows[0]

    def test_bar_spends_one_cell_on_the_accent(self):
        rows = plain(diff.render_rows(self.ROWS, 40, style="bar"))
        assert rows[1].startswith("  2 │▎- two")
        assert rows[2].startswith("  2 │▎+ TWO")
        assert rows[0].startswith("  1 │   one")

    @pytest.mark.parametrize("style", ["soft", "bar"])
    def test_every_marking_style_fits_the_width(self, style):
        for cols in (20, 24, 40, 80):
            for row in diff.render_rows(self.ROWS, cols, path="a.py", style=style):
                assert ansi.width(row) <= cols, (style, cols, ansi.strip_ansi(row))

    def test_a_ruled_style_stretches_its_header(self):
        rows = plain(diff.render_rows(self.ROWS, 40, path="a.py", style="soft"))
        assert rows[0].startswith("  ── ± a.py ──")
