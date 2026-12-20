"""Generic chrome: rules, status lines, chips, pills, composer blocks, frames."""

from __future__ import annotations

import pytest
from ctx.term import ansi, chrome, theme


def plain(text: str) -> str:
    return ansi.strip_ansi(text)


def plain_rows(rows: list[str]) -> list[str]:
    return [ansi.strip_ansi(row).rstrip() for row in rows]


class TestRule:
    def test_fills_the_width(self):
        assert plain(chrome.rule(20)) == "─" * 20

    def test_never_zero_cells(self):
        assert ansi.width(chrome.rule(0)) == 1

    def test_styled_with_the_divider_slot(self):
        assert chrome.rule(10).startswith("\x1b[38;5;240m")


class TestStatusLine:
    def test_left_only_pads_to_width(self):
        row = chrome.status_line(cols=20, left="hi")
        assert ansi.width(row) == 20
        assert plain(row).startswith("hi")

    def test_right_is_pinned_to_the_edge(self):
        row = chrome.status_line(cols=20, left="left", right="right")
        assert plain(row).endswith("right")
        assert plain(row).index("right") == 15
        assert ansi.width(row) == 20

    def test_long_left_is_clipped(self):
        row = chrome.status_line(cols=10, left="x" * 40)
        assert ansi.width(row) == 10
        assert "…" in plain(row)

    def test_too_wide_right_drops_the_left(self):
        row = chrome.status_line(cols=6, left="left", right="averylongnote")
        assert ansi.width(row) <= 6


class TestCenteredPill:
    def test_is_centered(self):
        row = chrome.centered_pill("hello", cols=20)
        text = plain(row)
        start = text.index("hello")
        end = start + len("hello")
        assert abs((start + end) / 2 - 10) <= 1

    def test_is_clickable_when_a_uri_is_given(self):
        row = chrome.centered_pill("go", cols=20, uri="vx://go")
        assert ansi.link_at(row, ansi.width(row) // 2) == "vx://go"

    def test_plain_without_a_uri(self):
        row = chrome.centered_pill("go", cols=20)
        assert ansi.link_at(row, ansi.width(row) // 2) is None

    def test_narrow_terminal_clips(self):
        row = chrome.centered_pill("a very long label", cols=10)
        assert ansi.width(row) == 10


class TestChipRow:
    def test_chips_and_hint(self):
        row = chrome.chip_row(["one", "two"], cols=60, hint="ctrl+x to drop")
        text = plain(row)
        assert "⧉ one" in text and "⧉ two" in text
        assert "ctrl+x to drop" in text

    def test_hint_alone_without_chips(self):
        row = chrome.chip_row([], cols=40, hint="nothing yet")
        assert plain(row).strip() == "nothing yet"

    def test_clips_to_the_width(self):
        row = chrome.chip_row(["a" * 50], cols=20, hint="hint")
        assert ansi.width(row) == 20

    def test_custom_marker(self):
        row = chrome.chip_row(["x"], cols=40, marker="• ")
        assert "• x" in plain(row)


class TestComposerBlock:
    def test_rule_and_text(self):
        rows, caret = chrome.input_block("hi", 2, cols=20, max_rows=1)
        assert plain(rows[0]) == "─" * 20
        assert rows[1] == "❯ hi"
        assert caret == (1, 4)

    def test_prompt_label_sits_above_the_text(self):
        rows, caret = chrome.input_block("hi", 2, cols=20, max_rows=1, prompt="Ask")
        assert plain(rows[0]) == "─" * 20
        assert plain(rows[1]).strip() == "Ask"
        assert rows[2] == "❯ hi"
        assert caret == (2, 4)

    def test_above_rows_sit_between_the_prompt_and_the_text(self):
        rows, caret = chrome.input_block(
            "hi", 2, cols=20, max_rows=1, prompt="Ask", above=["⧉ chip"]
        )
        assert plain(rows[2]).strip() == "⧉ chip"
        assert rows[3] == "❯ hi"
        assert caret == (3, 4)

    def test_secret_masks(self):
        rows, _caret = chrome.input_block("secret", 6, cols=20, max_rows=1, secret=True)
        assert "•" * 6 in rows[1]
        assert "secret" not in rows[1]

    def test_scrolled_away_caret_is_none(self):
        text = "\n".join("x" for _ in range(10))
        _rows, caret = chrome.input_block(text, 0, cols=20, max_rows=3, scroll=7)
        assert caret is None


class TestFrame:
    def test_pads_to_the_height(self):
        out = chrome.frame(["a", "b"], ["f"], rows=5)
        assert out == ["a", "b", "", "", "f"]

    def test_clips_the_head_to_make_room_for_the_foot(self):
        out = chrome.frame(["a"] * 10, ["f1", "f2"], rows=4)
        assert out == ["a", "a", "f1", "f2"]

    def test_clips_the_foot_when_it_overflows(self):
        out = chrome.frame(["a"], ["f1", "f2", "f3", "f4"], rows=2)
        assert out == ["a", "f1"]

    def test_head_is_top_aligned(self):
        out = chrome.frame(["top"], ["foot"], rows=4)
        assert out[0] == "top"
        assert out[-1] == "foot"


class TestBox:
    @pytest.mark.parametrize("cols", [1, 2, 8, 12, 40])
    def test_every_row_is_exactly_cols_cells(self, cols):
        rows = chrome.box(["hello world this is long", "b"], cols, title="Plan", right="2/3")
        assert {ansi.width(row) for row in rows} == {cols}

    @pytest.mark.parametrize("cols", [1, 2, 8, 12, 40])
    def test_cjk_titles_stay_cell_exact(self, cols):
        rows = chrome.box(["x"], cols, title="中文标题很长", right="ok")
        assert all(ansi.width(row) == cols for row in rows)

    def test_a_title_and_a_note_share_the_top_rule(self):
        rows = plain_rows(chrome.box(["x"], 40, title="Plan", right="2/3"))
        assert rows[0] == "╭─ Plan ───────────────────────── 2/3 ─╮"

    def test_a_long_title_is_clipped_not_overflowed(self):
        rows = chrome.box(["x"], 12, title="a very long title indeed")
        assert ansi.width(rows[0]) == 12
        assert "…" in plain(rows[0])

    def test_a_title_too_long_for_any_box_still_fits(self):
        rows = plain_rows(chrome.box(["x"], 4, title="really long"))
        assert ansi.width(rows[0]) == 4

    def test_a_note_only_rule_pins_the_note_right(self):
        rows = plain_rows(chrome.box(["x"], 20, right="R"))
        assert rows[0] == "╭────────────── R ─╮"

    def test_body_rows_are_clipped_and_padded(self):
        rows = plain_rows(chrome.box(["short", "x" * 60], 16))
        assert rows[1] == "│short         │"
        assert rows[2] == "│" + "x" * 14 + "│"
        assert len(rows[1]) == 16

    def test_an_empty_body_is_just_the_frame(self):
        assert plain_rows(chrome.box([], 10)) == ["╭────────╮", "╰────────╯"]

    def test_the_three_styles(self):
        assert plain_rows(chrome.box(["a"], 8))[0].startswith("╭")
        assert plain_rows(chrome.box(["a"], 8, style="heavy"))[0] == "┏━━━━━━┓"
        assert plain_rows(chrome.box(["a"], 8, style="ascii")) == [
            "+------+",
            "|a     |",
            "+------+",
        ]

    def test_none_drops_the_frame(self):
        assert plain_rows(chrome.box(["abcdef"], 4, style="none")) == ["abcd"]

    def test_an_unknown_style_is_refused(self):
        with pytest.raises(ValueError, match="Unknown box style"):
            chrome.box(["a"], 10, style="fancy")

    def test_borders_use_the_divider_slot_and_the_title_is_bold(self):
        row = chrome.box(["a"], 20, title="T")[0]
        assert row.startswith("\x1b[38;5;240m╭")
        assert "\x1b[1;38;5;255m T " in row

    def test_a_passed_theme_styles_the_frame(self):
        from dataclasses import replace

        custom = replace(theme.VX_DARK, divider_style="\x1b[38;5;99m", tag_style="\x1b[38;5;98m")
        row = chrome.box(["a"], 20, title="T", theme=custom)[0]
        assert "\x1b[38;5;99m╭" in row
        assert "\x1b[38;5;98m T " in row


class TestBoxFoot:
    def test_a_foot_paints_the_bottom_rule(self):
        rows = plain_rows(chrome.box(["x"], 20, foot="3 files"))
        assert rows[-1] == "╰─ 3 files ────────╯"

    def test_a_foot_and_a_note_share_the_bottom_rule(self):
        rows = plain_rows(chrome.box(["x"], 40, foot="keys", foot_right="2/3"))
        assert rows[-1] == "╰─ keys " + "─" * 25 + " 2/3 ─╯"

    def test_title_and_foot_paint_different_rules(self):
        rows = plain_rows(chrome.box(["x"], 30, title="Plan", foot="done"))
        assert rows[0].startswith("╭─ Plan ")
        assert rows[-1].startswith("╰─ done ")

    @pytest.mark.parametrize("cols", [1, 2, 8, 40])
    def test_every_row_is_exactly_cols_with_a_foot(self, cols):
        rows = chrome.box(["body"], cols, title="T", right="1/2", foot="F", foot_right="9/9")
        assert {ansi.width(row) for row in rows} == {cols}

    def test_an_over_long_foot_is_clipped_not_overflowed(self):
        rows = plain_rows(chrome.box(["x"], 12, foot="a very long foot indeed"))
        assert ansi.width(rows[-1]) == 12
        assert "…" in rows[-1]

    def test_a_cjk_foot_stays_cell_exact(self):
        rows = chrome.box(["x"], 24, foot="已编辑 3 个文件", foot_right="完成")
        assert all(ansi.width(row) == 24 for row in rows)

    def test_no_foot_keeps_the_plain_bottom_rule(self):
        rows = plain_rows(chrome.box(["x"], 10))
        assert rows[-1] == "╰────────╯"

    def test_note_share_gives_a_long_note_more_room(self):
        tight = plain_rows(chrome.box(["x"], 24, title="Title", right="a long note here"))[0]
        # note_share=3 (default) clips the note to a third; note_share=2 to half.
        loose = plain_rows(
            chrome.box(["x"], 24, title="Title", right="a long note here", note_share=2)
        )[0]
        assert "long" not in tight
        assert "long" in loose

    def test_omitting_note_share_matches_three(self):
        a = chrome.box(["x"], 30, title="Plan", right="2/3")
        b = chrome.box(["x"], 30, title="Plan", right="2/3", note_share=3)
        assert a == b


class TestCard:
    def test_it_insets_the_body_and_adds_air(self):
        rows = plain_rows(chrome.card(["one", "two"], 20, title="Card"))
        assert rows == [
            "╭─ Card ───────────╮",
            "│                  │",
            "│ one              │",
            "│ two              │",
            "│                  │",
            "╰──────────────────╯",
        ]

    def test_it_stays_cell_exact(self):
        for cols in (1, 2, 8, 12, 40):
            rows = chrome.card(["a long body row that keeps going"], cols, title="中" * 6)
            assert all(ansi.width(row) == cols for row in rows)


class TestProgress:
    @pytest.mark.parametrize("cols", [0, 1, 2, 7, 10, 40])
    def test_the_bar_is_exactly_cols_cells(self, cols):
        assert ansi.width(chrome.progress(0.42, cols)) == cols

    def test_it_fills_and_empties_from_the_fraction(self):
        assert chrome.progress(0.5, 10) == "█████░░░░░"
        assert chrome.progress(0, 10) == "░" * 10
        assert chrome.progress(1, 10) == "█" * 10

    def test_it_clamps_outside_zero_to_one(self):
        assert chrome.progress(-2, 4) == "░░░░"
        assert chrome.progress(3, 4) == "████"

    def test_a_non_finite_fraction_reads_empty(self):
        assert chrome.progress(float("nan"), 4) == "░░░░"
        assert chrome.progress(float("inf"), 4) == "████"

    def test_the_glyphs_can_be_swapped(self):
        assert chrome.progress(0.5, 4, filled="#", empty="-") == "##--"

    def test_a_wide_glyph_still_yields_cols_cells(self):
        assert ansi.width(chrome.progress(0.5, 5, filled="国", empty="·")) == 5


class TestSpinner:
    def test_it_walks_the_frame_set_and_wraps(self):
        frames = [chrome.spinner(index) for index in range(len(chrome.SPINNER))]
        assert len(set(frames)) == len(chrome.SPINNER)
        assert chrome.spinner(len(chrome.SPINNER)) == frames[0]
        assert chrome.spinner(-1) == chrome.SPINNER[-1]

    def test_a_single_cell_always(self):
        assert all(ansi.width(chrome.spinner(index)) == 1 for index in range(30))

    def test_reduced_motion_holds_the_first_frame(self):
        assert chrome.spinner(7, reduced=True) == chrome.SPINNER[0]

    def test_the_flag_falls_back_to_the_theme(self, monkeypatch):
        monkeypatch.setenv("VX_REDUCED_MOTION", "1")
        assert chrome.spinner(7) == chrome.SPINNER[0]
        monkeypatch.delenv("VX_REDUCED_MOTION")
        assert chrome.spinner(7) == chrome.SPINNER[7]


TABS = ["one", "two", "three", "four", "five", "six", "seven", "eight"]


class TestTabs:
    @pytest.mark.parametrize("cols", [100, 40, 20])
    def test_every_row_is_exactly_cols(self, cols):
        for style in ("plain", "line", "box"):
            rows = chrome.tabs(TABS, 3, cols, style=style)
            assert all(ansi.width(row) == cols for row in rows), style

    def test_all_eight_fit_at_100(self):
        row = plain(chrome.tabs(TABS, 0, 100)[0])
        assert all(label in row for label in TABS)
        assert not row.rstrip().endswith(("+1", "+2"))

    def test_the_overflow_note_counts_the_hidden_tabs(self):
        row = plain(chrome.tabs(TABS, 0, 40)[0])
        assert "one" in row and "+4" in row  # four of eight tabs are hidden
        assert "eight" not in row

    def test_the_active_tab_scrolls_into_view(self):
        row = plain(chrome.tabs(TABS, 6, 40)[0])
        assert "seven" in row
        assert row.lstrip().startswith("+4")  # four tabs before it are hidden

    def test_the_last_tab_is_reachable(self):
        row = plain(chrome.tabs(TABS, 7, 30)[0])
        assert "eight" in row
        assert row.lstrip().startswith("+5")

    def test_the_active_tab_is_never_hidden(self):
        for active in range(len(TABS)):
            for cols in (12, 20, 40, 60):
                row = plain(chrome.tabs(TABS, active, cols)[0])
                assert TABS[active][: max(1, cols // 2)] in row, (active, cols)

    def test_a_label_wider_than_the_strip_is_clipped(self):
        rows = chrome.tabs(["a label much wider than the strip"], 0, 20)
        assert all(ansi.width(row) == 20 for row in rows)
        assert "…" in plain(rows[0])

    def test_a_narrow_strip_drops_the_notes_before_the_active_label(self):
        row = plain(chrome.tabs(["abcdefghij", "second"], 0, 8)[0])
        assert "abc" in row and "+1" not in row

    def test_cjk_labels_stay_cell_exact(self):
        for cols in (20, 30, 40):
            rows = chrome.tabs(["参数", "gamma", "délta", "中文标题"], 1, cols)
            assert all(ansi.width(row) == cols for row in rows), cols
        assert "参数" in plain(chrome.tabs(["参数", "gamma"], 0, 40)[0])

    def test_the_line_style_underlines_the_active_tab(self):
        label_row, rule_row = (plain(row) for row in chrome.tabs(TABS, 0, 100))
        start = label_row.index("one") - 1  # the active tab's leading pad cell
        assert rule_row.count("━") == 5
        assert rule_row.index("━") == start

    def test_the_plain_style_is_one_row(self):
        assert len(chrome.tabs(TABS, 0, 40, style="plain")) == 1

    def test_the_box_style_frames_three_rows(self):
        rows = plain_rows(chrome.tabs(["a", "b"], 0, 12, style="box"))
        assert len(rows) == 3
        assert rows[0].startswith("╭") and rows[0].endswith("╮")
        assert rows[1].startswith("│") and rows[1].endswith("│")
        assert rows[2].startswith("╰") and rows[2].endswith("╯")

    def test_the_box_style_degrades_below_three_columns(self):
        for cols in (0, 1, 2):
            rows = chrome.tabs(["a", "b"], 0, cols, style="box")
            assert len(rows) == 1
            assert ansi.width(rows[0]) == cols

    def test_the_active_tab_uses_the_selected_style(self):
        row = chrome.tabs(["a", "b"], 1, 20)[0]
        assert f"{theme.current().selected_completion_style} b " in row
        assert f"{theme.current().dim_style} a " in row

    def test_an_empty_strip_is_one_blank_row(self):
        assert chrome.tabs([], 0, 10) == [""]

    def test_a_zero_width_strip_is_blank(self):
        assert chrome.tabs(["a"], 5, 0) == [""]

    def test_the_active_index_clamps(self):
        row = plain(chrome.tabs(["a", "b"], 99, 20)[0])
        assert row.startswith(" a ") and theme.current().selected_completion_style

    def test_an_unknown_style_is_refused(self):
        with pytest.raises(ValueError, match="Unknown tab style"):
            chrome.tabs(["a"], 0, 10, style="fancy")


TREE = [
    (
        "src",
        [("ctx", [("term", [("chrome.py", []), ("ansi.py", [])]), ("code", [])]), ("main.py", [])],
    ),
    ("README.md", []),
    ("tests", [("test_chrome.py", [])]),
]


class TestTree:
    def test_a_nested_tree_draws_the_guides(self):
        rows = plain_rows(chrome.Tree(TREE).rows(40))
        assert [row.rstrip() for row in rows] == [
            "├─ ▾ src",
            "│  ├─ ▾ ctx",
            "│  │  ├─ ▾ term",
            "│  │  │  ├─   chrome.py",
            "│  │  │  └─   ansi.py",
            "│  │  └─   code",
            "│  └─   main.py",
            "├─   README.md",
            "└─ ▾ tests",
            "   └─   test_chrome.py",
        ]

    @pytest.mark.parametrize("cols", [1, 2, 20, 40])
    def test_every_row_is_exactly_cols(self, cols):
        rows = chrome.Tree(TREE).rows(cols)
        assert all(ansi.width(row) == cols for row in rows)

    def test_a_label_wider_than_the_row_is_clipped(self):
        tree = chrome.Tree([("a file name that is far too long for the pane", [])])
        rows = tree.rows(20)
        assert ansi.width(rows[0]) == 20
        assert "…" in plain(rows[0])

    def test_cjk_labels_keep_the_guides_aligned(self):
        tree = chrome.Tree([("src", [("参数目录", [("中文文件.py", [])])])])
        rows = plain_rows(tree.rows(30))
        assert [ansi.clip(row, 6) for row in rows] == ["└─ ▾ s", "   └─ ", "      "]
        assert all(ansi.width(row) == 30 for row in tree.rows(30))

    def test_collapsing_keeps_the_cursor_on_the_same_node(self):
        tree = chrome.Tree(TREE)
        assert tree.label(2) == "term"
        assert tree.rows(40, cursor=2)[2].startswith(theme.current().selected_completion_style)
        tree.toggle(1)  # close "ctx" above the cursor
        assert "term" not in [label for label, _depth, _last in tree.flatten()]
        assert tree.label(2) == "term"
        tree.toggle(1)
        assert ("term", 2, False) in tree.flatten()
        assert tree.index_at(2) == 2
        assert tree.rows(40, cursor=2)[2].startswith(theme.current().selected_completion_style)

    def test_flatten_lists_the_visible_nodes(self):
        tree = chrome.Tree(TREE)
        assert [label for label, _depth, _last in tree.flatten()] == [
            "src",
            "ctx",
            "term",
            "chrome.py",
            "ansi.py",
            "code",
            "main.py",
            "README.md",
            "tests",
            "test_chrome.py",
        ]
        tree.collapse_all()
        assert tree.flatten() == [("src", 0, False), ("README.md", 0, False), ("tests", 0, True)]

    def test_expand_all_shows_the_leaves(self):
        tree = chrome.Tree(TREE)
        tree.collapse_all()
        tree.expand_all()
        assert len(tree.flatten()) == 10

    def test_expand_overrides_fold_state_for_one_render(self):
        tree = chrome.Tree(TREE)
        assert len(tree.rows(40, expand=False)) == 3
        assert len(tree.rows(40, expand=True)) == 10
        assert len(tree.rows(40, expand=1)) == 6
        assert len(tree.rows(40)) == 10  # the override did not stick

    def test_ascii_guides(self):
        rows = plain_rows(chrome.Tree(TREE).rows(30, guides="ascii"))
        assert rows[0] == "|- v src"
        assert rows[2] == "|  |  |- v term"
        assert rows[4] == "|  |  |  `-   ansi.py"
        assert all(ansi.width(row) == 30 for row in chrome.Tree(TREE).rows(30, guides="ascii"))

    def test_no_guides_is_plain_indentation(self):
        rows = plain_rows(chrome.Tree(TREE).rows(30, guides="none"))
        assert rows[0].startswith("▾ src")
        assert rows[1].startswith("  ▾ ctx")
        assert "│" not in "".join(rows) and "├" not in "".join(rows)

    def test_the_cursor_row_is_styled(self):
        rows = chrome.Tree(TREE).rows(30, cursor=0)
        assert rows[0].startswith(theme.current().selected_completion_style)
        assert all(not row.startswith("\x1b[1;38;5;255m") for row in rows[1:])

    def test_index_at_hit_tests_visible_rows(self):
        tree = chrome.Tree(TREE)
        assert tree.index_at(0) == 0
        assert tree.index_at(3) == 3
        assert tree.index_at(99) is None
        assert tree.index_at(-1) is None
        tree.toggle(2)
        assert tree.index_at(2) == 2
        below = tree.index_at(3)
        assert below is None or tree.label(below) != "chrome.py"

    def test_children_answer_for_a_folded_node(self):
        tree = chrome.Tree(TREE)
        assert tree.has_children(1)
        assert tree.children(1) == [2, 5]
        tree.toggle(1)
        assert "term" not in [label for label, _d, _l in tree.flatten()]
        # Folded, so a preview cannot see the branch through flatten().
        assert tree.children(1) == [2, 5]
        assert tree.label(tree.children(1)[0]) == "term"

    def test_a_leaf_has_no_children(self):
        tree = chrome.Tree(TREE)
        assert not tree.has_children(3)
        assert tree.children(3) == []
        assert tree.node(3).children == ()

    def test_node_snapshots_the_label_depth_and_flags(self):
        tree = chrome.Tree(TREE)
        root = tree.node(0)
        assert (root.index, root.label, root.depth) == (0, "src", 0)
        assert (root.expanded, root.is_last, root.parent) == (True, False, None)
        leaf = tree.node(4)
        assert (leaf.label, leaf.depth, leaf.is_last, leaf.parent) == ("ansi.py", 3, True, 2)
        tree.toggle(0)
        assert tree.node(0).expanded is False
        assert root.expanded is True  # the snapshot held still

    def test_the_child_indices_are_pre_order(self):
        tree = chrome.Tree(TREE)

        def walk(index: int, depth: int) -> None:
            item = tree.node(index)
            assert item.depth == depth
            for child in item.children:
                assert child > index
                walk(child, depth + 1)

        for index in range(len(tree)):
            if tree.node(index).parent is None:
                walk(index, 0)
        listed = sorted(child for node in range(len(tree)) for child in tree.children(node))
        assert listed == [
            index for index in range(len(tree)) if tree.node(index).parent is not None
        ]

    def test_objects_with_label_and_children_are_accepted(self):
        class Node:
            def __init__(self, label, children=(), expanded=True):
                self.label = label
                self.children = list(children)
                self.expanded = expanded

        tree = chrome.Tree([Node("root", [Node("leaf")], expanded=False)])
        assert [label for label, _d, _l in tree.flatten()] == ["root"]
        tree.toggle(0)
        assert [label for label, _d, _l in tree.flatten()] == ["root", "leaf"]

    def test_a_leaf_toggle_does_not_change_anything(self):
        tree = chrome.Tree([("leaf", [])])
        assert tree.toggle(0) is True
        assert len(tree.flatten()) == 1

    def test_the_node_count(self):
        assert len(chrome.Tree(TREE)) == 10

    def test_an_unknown_guides_style_is_refused(self):
        with pytest.raises(ValueError, match="Unknown tree guides"):
            chrome.Tree(TREE).rows(20, guides="braille")


class TestLog:
    def test_partial_lines_arrive_in_pieces(self):
        log = chrome.Log(rows=4)
        log.append("hel")
        assert plain_rows(log.rows(20))[0] == "hel"
        log.append("lo\n")
        assert log.lines == ["hello"]
        log.append("partial")
        assert plain_rows(log.rows(20))[-1] == "partial"

    def test_the_tail_fills_the_pane(self):
        log = chrome.Log(rows=3)
        log.append("\n".join(f"line {i}" for i in range(1, 8)) + "\n")
        rows = plain_rows(log.rows(20))
        assert rows[0].startswith("… 5 earlier")
        assert rows[1:] == ["line 6", "line 7"]

    def test_every_row_is_exactly_cols(self):
        log = chrome.Log(rows=3)
        log.append("a long line that will wrap\nshort\n中文行中文行中文行\n")
        for cols in (1, 2, 10, 20):
            assert all(ansi.width(row) == cols for row in log.rows(cols))

    def test_the_ring_evicts_and_counts(self):
        log = chrome.Log(rows=4, max_lines=4)
        log.append("\n".join(f"l{i}" for i in range(6)) + "\n")
        assert log.lines == ["l2", "l3", "l4", "l5"]
        assert log.count == 4
        assert log.dropped == 2

    def test_the_truncation_marker_reports_the_hidden_lines(self):
        log = chrome.Log(rows=3, max_lines=3)
        log.append("\n".join(f"l{i}" for i in range(10)) + "\n")
        rows = plain_rows(log.rows(20))
        assert rows[0].startswith("…")
        assert "earlier" in rows[0]
        assert rows[1:] == ["l8", "l9"]

    def test_no_marker_when_nothing_is_hidden(self):
        log = chrome.Log(rows=5)
        log.append("one\ntwo\n")
        assert not any("earlier" in plain(row) for row in log.rows(20))

    def test_scrolling_up_freezes_and_returning_reenables_follow(self):
        log = chrome.Log(rows=3)
        log.append("\n".join(f"line {i}" for i in range(1, 10)) + "\n")
        assert log.at_bottom
        log.scroll_up(2)
        assert not log.at_bottom
        assert plain_rows(log.rows(20))[1:] == ["line 6", "line 7"]
        log.append("line 10\n")
        assert plain_rows(log.rows(20))[1:] == ["line 7", "line 8"]
        log.scroll_down(2)
        assert log.at_bottom
        assert plain_rows(log.rows(20))[-1] == "line 10"

    def test_scrolling_past_the_top_stops_at_the_oldest_line(self):
        log = chrome.Log(rows=3)
        log.append("\n".join(f"line {i}" for i in range(1, 6)) + "\n")
        log.scroll_up(99)
        assert plain_rows(log.rows(20)) == ["line 1", "line 2", "line 3"]

    def test_a_log_that_fits_the_pane_ignores_scroll_up(self):
        log = chrome.Log(rows=10)
        log.append("one\ntwo\nthree\n")
        log.scroll_up(1)
        assert plain_rows(log.rows(20)) == ["one", "two", "three"]
        log.scroll_up(99)
        assert plain_rows(log.rows(20)) == ["one", "two", "three"]
        assert log.at_bottom

    def test_paging_a_long_log_reaches_both_ends(self):
        log = chrome.Log(rows=10)
        log.append("\n".join(f"line {i}" for i in range(1, 101)) + "\n")
        log.scroll_up(10**6)
        assert plain_rows(log.rows(20)) == [f"line {i}" for i in range(1, 11)]
        assert not log.at_bottom
        # A frozen view slides with new output instead of yanking back down.
        log.append("line 101\n")
        assert not log.at_bottom
        log.scroll_down(10**6)
        assert log.at_bottom
        assert plain_rows(log.rows(20))[-1] == "line 101"

    def test_a_one_row_pane_scrolls_to_its_first_line(self):
        log = chrome.Log(rows=1)
        log.append("one\ntwo\nthree\n")
        assert plain_rows(log.rows(20)) == ["three"]
        log.scroll_up(99)
        assert plain_rows(log.rows(20)) == ["one"]
        log.scroll_down(1)
        assert plain_rows(log.rows(20)) == ["two"]
        assert not log.at_bottom

    def test_follow_resumes_after_a_clamped_scroll(self):
        log = chrome.Log(rows=2)
        log.append("a\nb\nc\n")
        log.scroll_up(99)  # clamped: the oldest line is the top of the pane
        assert plain_rows(log.rows(20)) == ["a", "b"]
        assert not log.at_bottom
        log.scroll_down(99)
        assert log.at_bottom
        log.append("d\n")
        assert plain_rows(log.rows(20)) == ["c", "d"]

    def test_wrapped_rows_are_the_scroll_room(self):
        log = chrome.Log(rows=4)
        log.append("\n".join("y" * 40 for _ in range(3)) + "\n")
        tail = plain_rows(log.rows(20))
        log.scroll_up(99)
        assert plain_rows(log.rows(20))[0] == "y" * 20
        log.scroll_down(99)
        assert plain_rows(log.rows(20)) == tail

    def test_to_bottom_resumes_follow(self):
        log = chrome.Log(rows=2)
        log.append("a\nb\nc\n")
        log.scroll_up(5)
        log.to_bottom()
        assert log.at_bottom
        assert plain_rows(log.rows(20)) == ["b", "c"]

    def test_follow_false_ignores_the_scroll_offset(self):
        log = chrome.Log(rows=2)
        log.append("a\nb\nc\n")
        log.scroll_up(2)
        assert plain_rows(log.rows(20)) == ["a", "b"]
        assert plain_rows(log.rows(20, follow=False)) == ["b", "c"]

    def test_an_empty_log_paints_nothing(self):
        assert chrome.Log(rows=3).rows(20) == []

    def test_carriage_returns_do_not_leave_control_bytes(self):
        log = chrome.Log(rows=2)
        log.append("spin\nstep\r\n")
        assert log.lines == ["spin", "step"]
        assert all("\r" not in row for row in log.rows(20))

    def test_the_marker_keeps_the_row_width(self):
        log = chrome.Log(rows=3, max_lines=2)
        log.append("\n".join("x" * 5 for _ in range(5)) + "\n")
        assert all(ansi.width(row) == 8 for row in log.rows(8))


class TestSparkline:
    def test_empty_input_is_empty(self):
        assert chrome.sparkline([], 10) == ""
        assert chrome.sparkline([1, 2], 0) == ""

    @pytest.mark.parametrize("width", [1, 2, 7, 20])
    def test_the_row_is_exactly_width_cells(self, width):
        assert ansi.width(chrome.sparkline([1, 5, 2, 9], width)) == width

    def test_the_ramp_covers_low_to_high(self):
        assert chrome.sparkline([0, 1], 2) == "▁█"
        assert chrome.sparkline([0, 1], 9)[:1] == " "
        assert chrome.sparkline([0, 1], 9).endswith("█")

    def test_a_flat_series_sits_on_the_lowest_step(self):
        assert chrome.sparkline([5, 5, 5], 3) == "▁▁▁"

    def test_the_window_is_the_newest_values(self):
        assert chrome.sparkline([1, 2, 3, 100], 2) == "▁█"

    def test_gaps_for_none_and_non_finite(self):
        assert chrome.sparkline([None, 1, float("nan"), 3], 4) == " ▁ █"

    def test_the_ascii_style(self):
        assert chrome.sparkline([0, 1], 2, style="ascii") == ".@"

    def test_an_unknown_style_is_refused(self):
        with pytest.raises(ValueError, match="Unknown sparkline style"):
            chrome.sparkline([1], 4, style="dots")


class TestDigits:
    def test_plain_formats_with_thousands_separators(self):
        assert chrome.digits(1234567890) == ["1,234,567,890"]
        assert chrome.digits(1234.5) == ["1,234.5"]

    def test_seven_segment_is_three_rows(self):
        rows = chrome.digits(8, style="seven")
        assert rows == [" _", "|_|", "|_|"]

    def test_seven_segment_draws_a_clock(self):
        rows = chrome.digits(1234.5, style="seven")
        assert len(rows) == 3
        assert ansi.width(rows[2]) == 21  # one three-cell glyph per character
        assert rows[2].count("_") == 3

    def test_unknown_characters_read_as_blanks(self):
        rows = chrome.digits("a", style="seven")
        assert [row.strip() for row in rows] == ["", "", ""]

    def test_an_unknown_style_is_refused(self):
        with pytest.raises(ValueError, match="Unknown digits style"):
            chrome.digits(1, style="roman")
