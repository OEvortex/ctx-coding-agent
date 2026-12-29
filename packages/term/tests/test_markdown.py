"""Markdown rendering: structure detection and inline styling."""

import importlib.util
import re
import subprocess
import sys
import time

import pytest
from ctx.term import ansi, markdown
from ctx.term import theme as _theme

_STRIP = re.compile(r"\x1b\[[0-9;]*m")


def plain_rows(text: str, cols: int = 80) -> list[str]:
    return [_STRIP.sub("", r) for r in markdown.render(text, cols)]


def stripped_rows(text: str, cols: int = 80) -> list[str]:
    """Rows with SGR *and* OSC 8 removed, for asserts on visible text."""
    return [ansi.strip_ansi(r) for r in markdown.render(text, cols)]


class TestHeadings:
    def test_h1_renders_bold_underlined(self):
        rows = markdown.render("# Title", 80)
        assert any("Title" in r for r in rows)
        assert any("\x1b[1m" in r or "\x1b[4m" in r for r in rows)

    def test_h3(self):
        rows = plain_rows("### Sub")
        assert any("Sub" in r for r in rows)

    def test_setext_h2(self):
        rows = markdown.render("Title\n---\nbody text", 80)
        plain = [ansi.strip_ansi(r) for r in rows]
        assert "Title" in plain[0]
        assert any("\x1b[1m" in r for r in rows)
        assert not any(set(r) == {"─"} for r in plain)


class TestLists:
    def test_bullet(self):
        rows = plain_rows("- item one\n- item two")
        text = "\n".join(rows)
        assert "item one" in text and "item two" in text
        assert "•" in text

    def test_ordered(self):
        rows = plain_rows("1. first\n2. second")
        text = "\n".join(rows)
        assert "first" in text and "1)" in text

    def test_task_checkbox(self):
        rows = plain_rows("- [x] done thing\n- [ ] todo thing")
        text = "\n".join(ansi.strip_ansi(r) for r in rows)
        assert "☑" in text and "☐" in text

    def test_three_deep_two_space_bullets_nest(self):
        rows = plain_rows("- a\n  - b\n    - c", 40)
        assert rows == ["• a", "  • b", "    • c"]

    def test_three_deep_four_space_bullets_nest(self):
        rows = plain_rows("- a\n    - b\n        - c", 50)
        assert rows == ["• a", "    • b", "        • c"]

    def test_mixed_ordered_and_unordered_nest(self):
        rows = plain_rows("- a\n  1. b\n    - c", 40)
        assert rows[0] == "• a"
        assert rows[1].strip() == "1) b"
        assert rows[2] == "    • c"

    def test_nested_task_list_still_nests(self):
        rows = plain_rows("- a\n  - [x] b\n    - [ ] c", 40)
        assert [r.strip() for r in rows] == ["• a", "☑ b", "☐ c"]

    def test_indented_code_block_survives_after_list(self):
        rows = plain_rows("- a\n  - b\n\n    code here", 40)
        assert "• a" in rows[0] and "• b" in rows[1]
        assert "code here" in rows

    def test_indented_code_block_before_list_still_code(self):
        rows = plain_rows("    code here\n\n- a\n  - b", 40)
        assert "code here" in rows
        assert "• a" in rows and "  • b" in rows


class TestFences:
    def test_code_fence_renders_panel(self):
        rows = plain_rows("```python\nprint(1)\n```")
        text = "\n".join(rows)
        assert "python" in text
        assert "print(1)" in text

    def test_unclosed_fence_still_renders(self):
        rows = plain_rows("```\ncode line")
        assert any("code line" in r for r in rows)

    def test_fence_drops_raw_escapes(self):
        rows = markdown.render("```\na\x1b[31mb\n```", 80)
        assert "[31m" not in "\n".join(rows)
        assert any("ab" in ansi.strip_ansi(r) for r in rows)


class TestQuotesAndRules:
    def test_blockquote(self):
        rows = plain_rows("> quoted text")
        assert any("quoted text" in r for r in rows)
        assert any("│" in r for r in rows)

    def test_horizontal_rule(self):
        rows = plain_rows("---")
        assert any("─" in r for r in rows)


class TestInline:
    def test_inline_code(self):
        rows = markdown.render("use `foo()` here", 80)
        assert any("foo()" in r for r in rows)

    def test_bold(self):
        rows = markdown.render("a **bold** word", 80)
        assert any("\x1b[1m" in r for r in rows)

    def test_link_renders_label(self):
        rows = plain_rows("see [docs](https://x.com)")
        assert any("docs" in r for r in rows)

    def test_image_renders_alt(self):
        rows = plain_rows("![chart](https://x.com/i.png)")
        assert any("chart" in r for r in rows)

    def test_autolink(self):
        rows = markdown.render("visit https://example.com now", 80)
        assert any("https://example.com" in r for r in rows)

    def test_link_is_an_osc8_hyperlink(self):
        rows = markdown.render("see [docs](https://x.com)", 80)
        assert any("\x1b]8;;https://x.com\x1b\\" in r for r in rows)

    def test_autolink_is_an_osc8_hyperlink(self):
        rows = markdown.render("visit https://example.com now", 80)
        assert any("\x1b]8;;https://example.com\x1b\\" in r for r in rows)

    def test_entity_decodes(self):
        rows = plain_rows("fish &amp; chips &#124; ok")
        assert any("fish & chips | ok" in r for r in rows)

    def test_raw_html_tag_dropped_text_kept(self):
        rows = plain_rows("a <b>bold</b> <span>x</span>")
        assert any("a bold x" in r for r in rows)

    def test_raw_escape_dropped(self):
        rows = markdown.render("a\x1b[31mb", 80)
        assert "[31m" not in "\n".join(rows)
        assert any("ab" in ansi.strip_ansi(r) for r in rows)


class TestImages:
    def test_callable_draws_a_standalone_image_at_the_full_width(self):
        calls = []

        def hook(src, alt, width):
            calls.append((src, alt, width))
            return [f"<<{alt} {width}>>", "row two"]

        rows = markdown.render("![chart](https://x/i.png)", 40, images=hook)
        assert calls == [("https://x/i.png", "chart", 40)]
        assert [ansi.strip_ansi(r) for r in rows] == ["<<chart 40>>", "row two"]

    def test_rows_from_the_hook_are_kept_whole(self):
        # The host knows what its protocol needs: an image row arrives at
        # the width it was asked for and is not re-wrapped or clipped.
        rows = markdown.render("![a](b.png)", 40, images=lambda src, alt, width: ["x" * width])
        assert rows == ["x" * 40]

    def test_default_placeholder(self):
        rows = markdown.render("![chart](https://x/i.png)", 40)
        assert [ansi.strip_ansi(r) for r in rows] == ["[image: chart]"]

    def test_placeholder_is_dim(self):
        rows = markdown.render("![chart](https://x/i.png)", 40)
        assert rows[0].startswith(markdown._theme.current().dim_style)

    def test_placeholder_fits_the_width(self):
        long_alt = "a" * 80
        rows = markdown.render(f"![{long_alt}](https://x/i.png)", 20)
        assert len(rows) == 1
        assert ansi.width(rows[0]) <= 20
        assert ansi.strip_ansi(rows[0]).endswith("…")

    def test_missing_src_falls_back_to_the_alt(self):
        for md in ("![alt]()", "![alt]( )"):
            rows = markdown.render(md, 40)
            assert [ansi.strip_ansi(r) for r in rows] == ["[image: alt]"], md

    def test_empty_alt_shows_the_source(self):
        rows = markdown.render("![](https://x/i.png)", 40)
        assert [ansi.strip_ansi(r) for r in rows] == ["[image: https://x/i.png]"]

    def test_hide_drops_the_image(self):
        assert markdown.render("![a](b.png)", 40, images="hide") == []
        rows = markdown.render("before ![a](b.png) after", 40, images="hide")
        assert [ansi.strip_ansi(r) for r in rows] == ["before after"]

    def test_image_inside_a_list_item_reads_as_text(self):
        calls = []
        rows = markdown.render(
            "- item ![a](b.png) tail", 40, images=lambda *args: calls.append(args) or ["pic"]
        )
        assert calls == []
        assert [ansi.strip_ansi(r) for r in rows] == ["• item [image: a] tail"]

    def test_image_inside_a_table_cell_reads_as_text(self):
        rows = plain_rows("| A | B |\n|---|---|\n| ![a](b.png) | 2 |")
        assert rows[-1] == "[image: a]│2"

    def test_inline_image_keeps_surrounding_text(self):
        rows = plain_rows("see ![a](b.png) above")
        assert rows == ["see [image: a] above"]

    def test_the_hook_reaches_an_image_inside_a_quote(self):
        calls = []
        rows = markdown.render(
            "> ![a](b.png)", 40, images=lambda *args: calls.append(args) or ["<pic>"]
        )
        assert calls == [("b.png", "a", 38)]
        assert [ansi.strip_ansi(r) for r in rows] == ["│ <pic>"]

    def test_a_bad_images_argument_is_refused(self):
        with pytest.raises(TypeError):
            markdown.render("![a](b.png)", 40, images="placeholder")

    def test_image_row_with_no_line_of_its_own_is_not_drawn(self):
        calls = []
        rows = markdown.render(
            "one\n![a](b.png)", 40, images=lambda *args: calls.append(args) or ["pic"]
        )
        assert calls == []
        assert any("[image: a]" in ansi.strip_ansi(r) for r in rows)


class TestReferences:
    def test_footnotes_collect_into_a_numbered_block(self):
        md = "Text[^a] and more[^b].\n\n[^a]: The first note.\n[^b]: The second note."
        rows = stripped_rows(md)
        assert rows[0] == "Text[1] and more[2]."
        assert rows[1] == ""
        assert rows[2] == "[1] The first note."
        assert rows[3] == "[2] The second note."

    def test_footnotes_number_in_order_of_first_reference(self):
        md = "Second[^b] first[^a].\n\n[^a]: A.\n[^b]: B."
        rows = stripped_rows(md)
        assert rows[0] == "Second[1] first[2]."
        assert rows[2] == "[1] B."
        assert rows[3] == "[2] A."

    def test_footnote_marker_is_dim_and_the_body_wraps_hanging(self):
        md = "Note[^n].\n\n[^n]: " + "word " * 12
        rows = markdown.render(md, 24)
        assert rows[0].count("\x1b") >= 2
        assert ansi.strip_ansi(rows[2]).startswith("[1] word")
        assert ansi.strip_ansi(rows[3]).startswith("    ")
        assert all(ansi.width(r) <= 24 for r in rows)

    def test_footnote_definition_line_is_not_prose(self):
        rows = stripped_rows("Body[^1].\n\n[^1]: note text")
        assert not any("[^1]:" in r for r in rows)

    def test_unreferenced_footnote_definition_is_dropped(self):
        rows = stripped_rows("Body.\n\n[^1]: never used")
        assert rows == ["Body."]

    def test_a_footnote_body_resolves_its_own_reference_links(self):
        md = "A note[^1]\n\n[^1]: see [docs][d]\n\n[d]: https://e.example"
        rows = markdown.render(md, 40)
        assert ansi.strip_ansi(rows[2]) == "[1] see docs"
        assert "\x1b]8;;https://e.example\x1b\\" in rows[2]

    def test_a_footnote_body_may_cite_another_footnote(self):
        rows = stripped_rows("A[^1]\n\n[^1]: cites[^2]\n[^2]: second")
        assert rows == ["A[1]", "", "[1] cites[2]", "[2] second"]

    def test_unresolved_footnote_stays_literal(self):
        rows = stripped_rows("Broken[^nope] here.")
        assert rows == ["Broken[^nope] here."]

    def test_reference_link_resolves_with_its_hyperlink(self):
        rows = markdown.render("See [the docs][docs].\n\n[docs]: https://example.com/d", 60)
        assert ansi.strip_ansi(rows[0]) == "See the docs."
        assert "\x1b]8;;https://example.com/d\x1b\\" in rows[0]

    def test_collapsed_and_case_insensitive_references(self):
        md = "A [Docs][] and a [manual][MANUAL].\n\n[docs]: https://x.example/d\n[manual]: https://x.example/m"
        rows = stripped_rows(md)
        assert rows[0] == "A Docs and a manual."

    def test_shortcut_reference_without_a_second_bracket_is_not_a_link(self):
        rows = stripped_rows("A [docs] word.\n\n[docs]: https://x.example")
        assert rows == ["A [docs] word."]

    def test_unresolved_reference_stays_literal(self):
        rows = stripped_rows("See [text][nope] here.\n\n[docs]: https://x.example")
        assert rows == ["See [text][nope] here."]

    def test_reference_inside_a_table_cell(self):
        md = "| A | B |\n|---|---|\n| [link][r] | 2 |\n\n[r]: https://x.example"
        rows = stripped_rows(md)
        assert rows[2] == "link│2"

    def test_definition_inside_a_fence_stays_code(self):
        md = "```\n[docs]: https://x.example\n```\n\nSee [docs][docs]."
        rows = stripped_rows(md)
        assert "[docs]: https://x.example" in "\n".join(rows)
        assert rows[-1] == "See [docs][docs]."

    def test_malformed_references_never_raise(self):
        for md in (
            "[][]: x",
            "[a][",
            "[^]: note",
            "[]",
            "[[[[]]]]",
            "[a][]",
            "[^1]:",
            "[x]: ",
            "[a][b](c)",
        ):
            rows = markdown.render(md, 40)
            assert isinstance(rows, list)
            assert all("\x00" not in r for r in rows)

    def test_autolink_drops_the_angle_brackets(self):
        rows = markdown.render("Visit <https://example.com/x> now.", 60)
        assert ansi.strip_ansi(rows[0]) == "Visit https://example.com/x now."
        assert "\x1b]8;;https://example.com/x\x1b\\" in rows[0]

    def test_email_autolink_links_to_mailto(self):
        rows = markdown.render("Write <me@example.com> today.", 60)
        assert ansi.strip_ansi(rows[0]) == "Write me@example.com today."
        assert "\x1b]8;;mailto:me@example.com\x1b\\" in rows[0]

    def test_bare_www_url_is_a_link(self):
        rows = markdown.render("go to www.example.com now", 60)
        assert ansi.strip_ansi(rows[0]) == "go to www.example.com now"
        assert "\x1b]8;;https://www.example.com\x1b\\" in rows[0]

    def test_trailing_punctuation_on_a_bare_www_url(self):
        rows = stripped_rows("see www.example.com.", 60)
        assert rows == ["see www.example.com."]
        assert (
            "\x1b]8;;https://www.example.com\x1b\\"
            in markdown.render("see www.example.com.", 60)[0]
        )

    def test_www_inside_a_word_is_not_a_link(self):
        rows = markdown.render("awww.example.com", 60)
        assert "\x1b]8" not in rows[0]


class TestTable:
    def test_table_renders_cells(self):
        md = "| A | B |\n|---|---|\n| 1 | 2 |"
        rows = plain_rows(md)
        text = "\n".join(rows)
        assert "A" in text and "1" in text and "2" in text

    def test_escaped_pipe_stays_in_cell(self):
        md = "| A | B |\n|---|---|\n| 1 | x \\| y |"
        rows = plain_rows(md)
        assert "x | y" in "\n".join(rows)
        assert rows[-1].count("│") == 1

    def test_pipe_inside_code_span_stays_in_cell(self):
        md = "| A | B |\n|---|---|\n| `x|y` | z |"
        rows = plain_rows(md)
        assert "x|y" in "\n".join(rows)
        assert rows[-1].count("│") == 1

    def test_extra_pipes_merge_into_last_cell(self):
        # A stray ``|`` in a cell must not mint phantom columns that
        # squeeze (and push past) every other row of the table.
        md = "| Layer | Capabilities |\n|---|---|\n| Menu | label | description | metadata |"
        rows = plain_rows(md, cols=80)
        assert "label | description | metadata" in "\n".join(rows)
        assert all(len(r) <= 80 for r in rows)
        assert all(r.count("│") <= 1 for r in rows[2:])

    def test_single_dash_separator(self):
        rows = plain_rows("| A | B |\n|-|-|\n| 1 | 2 |")
        text = "\n".join(rows)
        assert "┼" in text and "1" in text

    def test_header_separator_count_mismatch_is_prose(self):
        for md in (
            "| A | B | C |\n|---|---|\n| 1 | 2 | 3 |",
            "| A | B |\n|---|---|---|\n| 1 | 2 |",
        ):
            text = "\n".join(plain_rows(md))
            assert "┼" not in text
            assert "A" in text and "1" in text

    def test_pipe_prose_without_separator_is_not_a_table(self):
        text = "\n".join(plain_rows("| grep -r foo .\nplain text after"))
        assert "┼" not in text and "─" not in text
        assert "grep" in text

    def test_two_tables_back_to_back_stay_separate(self):
        rows = plain_rows("| A |\n|---|\n| 1 |\n| B |\n|---|\n| 2 |")
        assert sum(1 for r in rows if set(r) == {"─"}) == 2

    def test_separator_shaped_data_row_is_kept(self):
        rows = plain_rows("| A | B |\n|---|---|\n| --- | --- |")
        assert "---" in rows[-1]

    def test_blank_line_rows_without_separator_are_prose(self):
        rows = plain_rows("| A | B |\n|---|---|\n| 1 | 2 |\n\n| 3 | 4 |")
        assert "\n".join(rows).count("┼") == 1

    def test_link_pipe_in_mid_cell(self):
        rows = plain_rows(
            "| A | B | C |\n|---|---|---|\n| [a | b](https://example.com) | mid | end |"
        )
        assert "a | b" in rows[-1]
        assert rows[-1].count("│") == 2

    def test_bold_pipe_in_mid_cell(self):
        rows = plain_rows("| A | B | C |\n|---|---|---|\n| **a | b** | mid | end |")
        assert "**" not in rows[-1]
        assert "a | b" in rows[-1]
        assert rows[-1].count("│") == 2

    def test_bare_url_pipe_in_mid_cell(self):
        rows = plain_rows("| A | B | C |\n|---|---|---|\n| see http://x/a|b end | mid | end |")
        assert "http://x/a|b" in rows[-1]
        assert rows[-1].count("│") == 2

    def test_math_pipe_in_cell(self):
        rows = plain_rows("| A | B |\n|---|---|\n| $a|b$ | 2 |")
        assert "a∣b" in rows[-1]
        assert rows[-1].count("│") == 1

    def test_br_in_cell_is_a_hard_break(self):
        rows = markdown.render("| A | B |\n|---|---|\n| x<br>y | 2 |", 80)
        assert all("\x00" not in r for r in rows)
        plain = [ansi.strip_ansi(r) for r in rows]
        assert plain == ["A│B", "─┼─", "x│2", "y│ "]

    def test_code_span_escaped_pipe_shows_pipe(self):
        rows = plain_rows("| A | B |\n|---|---|\n| `a\\|b` | 2 |")
        assert "a|b" in rows[-1]
        assert "a\\|b" not in rows[-1]

    def test_html_and_entity_in_cell(self):
        rows = plain_rows("| A | B |\n|---|---|\n| <b>bold</b> &amp; | 2 |")
        assert "bold &" in rows[-1]
        assert "<b>" not in rows[-1]

    def test_wide_table_wraps_instead_of_clipping(self):
        md = (
            "| Layer | Module | Capabilities |\n"
            "|---|---|---|\n"
            "| Input | `terminal.py` | Raw mode, alternate screen, bracketed paste, "
            "mouse support |\n"
            "| Menu/Picker | `menu.py` | three-col: label \\| description \\| "
            "metadata@right; scrollable |"
        )
        rows = plain_rows(md, cols=80)
        text = "\n".join(rows)
        assert "…" not in text
        assert all(len(r) == 80 for r in rows)
        # Wrapped-off tails survive on continuation lines.
        assert "support" in text
        assert "scrollable" in text
        assert any("support" in r and r.count("│") == 2 for r in rows)

    def test_wider_than_the_pane_never_exceeds_cols(self):
        md = "| " + " | ".join(f"col{index}" for index in range(12)) + " |\n"
        md += "|" + "---|" * 12 + "\n"
        md += "| " + " | ".join("x" * 30 for _ in range(12)) + " |"
        for cols in (20, 33, 45, 80):
            rows = markdown.render(md, cols)
            assert rows, cols
            assert all(ansi.width(r) <= cols for r in rows), cols
            assert all("…" not in ansi.strip_ansi(r) for r in rows), cols

    def test_a_one_cell_column_still_cuts_with_an_ellipsis(self):
        md = "| 名称 | 值 | 备注 |\n|---|---|---|\n| 终端 | 渲染 | 内容 |"
        rows = [ansi.strip_ansi(r) for r in markdown.render(md, 5)]
        assert all(len(r) <= 5 for r in rows)
        assert any("…" in r for r in rows)

    def test_long_word_wraps_not_clipped(self):
        rows = plain_rows("| A | B |\n|---|---|\n| abcdefghijklmnop | x |", cols=10)
        text = "\n".join(rows)
        assert "…" not in text
        assert "mnop" in text
        assert all(len(r) <= 10 for r in rows)

    def test_narrow_table_wraps_and_fits(self):
        rows = markdown.render(
            "| Aaaa | Bbbb | Cccc | Dddd |\n|---|---|---|---|\n| 1111 | 2222 | 3333 | 4444 |", 12
        )
        assert all(ansi.width(r) == 12 for r in rows)
        plain = [ansi.strip_ansi(r) for r in rows]
        assert all(r.count("│") == 3 for r in plain if "┼" not in r)
        assert "…" not in "\n".join(plain)
        assert plain[3] == "111│22│33│44" and plain[4] == "1  │22│33│44"

    def test_tiny_width_single_column_wraps(self):
        rows = markdown.render("| Abcdef |\n|---|\n| 123456 |", 2)
        assert all(ansi.width(r) == 2 for r in rows)
        assert "".join(ansi.strip_ansi(r) for r in rows) == "Abcdef──123456"

    def test_tab_in_cell_expands_and_aligns(self):
        rows = plain_rows("| A | B |\n|---|---|\n| x\ty | 2 |", cols=80)
        assert all("\t" not in r for r in rows)
        assert rows[1].index("┼") == rows[2].index("│")

    def test_alignment_comes_from_the_delimiter_row(self):
        md = "| L | C | R |\n|:---|:---:|---:|\n| a | b | c |\n| longer cell | mid | 42 |"
        rows = plain_rows(md, cols=40)
        assert rows[0] == "L          │ C │ R"
        assert rows[2] == "a          │ b │ c"
        assert rows[3] == "longer cell│mid│42"

    def test_cjk_cells_align_on_cell_width(self):
        rows = plain_rows("| 名称 | 值 |\n|---|---|\n| 终端 | 渲染 |", cols=40)
        # Each CJK glyph takes two cells, so the separator lands at the same
        # display column on every row even though the character counts differ.
        assert rows[0].index("│") == rows[2].index("│")
        assert rows[0] == "名称│值  "
        assert rows[2] == "终端│渲染"

    def test_inline_code_and_bold_survive_in_cells(self):
        rows = markdown.render("| A | B |\n|---|---|\n| `code` | **bold** |", 40)
        body = rows[2]
        assert "\x1b[1m" in body
        assert "bold" in ansi.strip_ansi(body)
        # The inline-code slot paints `code`; the table never re-styles it.
        assert markdown._inline("`code`") in body

    def test_ragged_rows_pad_and_merge(self):
        rows = plain_rows("| A | B |\n|---|---|\n| only one |\n| 1 | 2 | 3 |")
        assert rows[2] == "only one│     "
        assert rows[3] == "1       │2 | 3"

    def test_empty_header_cell_keeps_its_column(self):
        rows = plain_rows("|  | B |\n|---|---|\n| 1 | 2 |")
        assert rows[0] == " │B"
        assert rows[1] == "─┼─"
        assert rows[2] == "1│2"

    def test_nbsp_padding_survives_strip(self):
        rows = plain_rows("| A | B |\n|---|---|\n| \u00a0x\u00a0 | 2 |")
        assert "\u00a0x\u00a0" in rows[-1]

    def test_heading_with_pipe_terminates_table(self):
        rows = markdown.render("| A | B |\n|---|---|\n| 1 | 2 |\n# Head | ing", 80)
        plain = [ansi.strip_ansi(r) for r in rows]
        assert "Head | ing" in plain[-1]
        assert "│" not in plain[-1]
        assert "\x1b[1m" in rows[-1]

    def test_bullet_with_pipe_terminates_table(self):
        rows = plain_rows("| A | B |\n|---|---|\n| 1 | 2 |\n- bullet | item")
        assert any("•" in r and "bullet" in r for r in rows)
        assert not any(r.startswith("- bullet │") for r in rows)

    def test_indented_table_under_bullet_keeps_indent(self):
        rows = plain_rows("- item:\n  | A | B |\n  |---|---|\n  | 1 | 2 |")
        assert rows[1].startswith("  A")

    def test_streaming_keeps_rows_inside_cols(self):
        md = "| A | B |\n|---|---|\n| loooooooooong | 2 |"
        rows = [ansi.strip_ansi(r) for r in markdown.render(md, 80, streaming=True)]
        # Natural widths while streaming: the wide body cell keeps its
        # content and the narrow one stays narrow.
        assert rows[2] == "loooooooooong│2"
        assert all(ansi.width(r) == ansi.width(rows[0]) for r in rows)

    def test_streaming_widths_follow_terminal_width(self):
        md = (
            "| ID | Name | Notes |\n"
            "|---|---|---|\n"
            "| kilo-auto/free | Auto Free | Router that rotates through free models |\n"
        )
        narrow = [ansi.strip_ansi(r) for r in markdown.render(md, 40, streaming=True)]
        wide = [ansi.strip_ansi(r) for r in markdown.render(md, 100, streaming=True)]
        assert all(len(r) <= 40 for r in narrow)
        assert all(len(r) <= 100 for r in wide)
        assert len(wide[0]) > len(narrow[0])

    def test_streaming_widths_stable_as_rows_arrive(self):
        head = "| A | B |\n|---|---|\n"
        first = [
            ansi.strip_ansi(r) for r in markdown.render(head + "| 1 | 2 |", 80, streaming=True)
        ]
        second = [
            ansi.strip_ansi(r)
            for r in markdown.render(head + "| 1 | 2 |\n| 3 | 4 |", 80, streaming=True)
        ]
        assert [len(r) for r in first] == [len(r) for r in second[: len(first)]]

    def test_streaming_short_header_keeps_body_readable(self):
        md = (
            "| ID | Name | Notes |\n"
            "|---|---|---|\n"
            "| kilo-auto/free | Auto Free | Router that rotates through available free models |\n"
        )
        rows = [ansi.strip_ansi(r) for r in markdown.render(md, 118, streaming=True)]
        assert "kilo-auto/free" in rows[2]
        assert "Router that rotates" in rows[2]
        assert all(len(r) <= 118 for r in rows)

    def test_streaming_long_header_widens_its_column(self):
        md = "| A | A very long header |\n|---|---|\n| 1 | 2 |"
        rows = [ansi.strip_ansi(r) for r in markdown.render(md, 80, streaming=True)]
        assert "A very long header" in rows[0]
        assert all(len(r) <= 80 for r in rows)


class TestHighlighting:
    @pytest.fixture(autouse=True)
    def _restore_registry(self):
        before = set(markdown.languages())
        yield
        markdown.set_highlighter(None)
        for name in set(markdown.languages()) - before:
            markdown.unregister_language(name)

    def _keyword(self) -> str:
        return _theme.current().syntax.keyword_style

    def _string(self) -> str:
        return _theme.current().syntax.string_style

    def _comment(self) -> str:
        return _theme.current().syntax.comment_style

    def _number(self) -> str:
        return _theme.current().syntax.number_style

    def _function(self) -> str:
        return _theme.current().syntax.function_style

    def test_a_docstring_spans_lines(self):
        rows = markdown.code_panel(
            ["def f():", '    """First line.', '    Second line."""', "    return 1"], "python", 40
        )
        string = self._string()
        assert f'{string}"""First line.\x1b[0m' in rows[2]
        assert f'{string}    Second line."""\x1b[0m' in rows[3]
        # The line after the close is code again, not string.
        assert f"{self._keyword()}return\x1b[0m" in rows[4]

    def test_a_single_quoted_triple_string_spans_lines_too(self):
        rows = markdown.code_panel(["'''a", "b'''"], "python", 30)
        string = self._string()
        assert f"{string}b'''\x1b[0m" in rows[2]

    def test_a_block_comment_spans_lines_and_returns_to_code(self):
        rows = markdown.code_panel(["/* note", "   more */ call()"], "c", 40)
        comment = self._comment()
        assert f"{comment}/* note\x1b[0m" in rows[1]
        assert f"{comment}   more */\x1b[0m" in rows[2]
        # Real code after the close is highlighted again.
        assert f"{self._function()}call\x1b[0m" in rows[2]

    def test_a_line_comment_closes_no_open_block(self):
        # ``/*`` inside a string or after ``#`` must not open a block.
        rows = markdown.code_panel(['s = "/* not a comment"', "x = 1"], "python", 40)
        assert f"{self._number()}1\x1b[0m" in rows[2]

    def test_a_decorator_is_painted_apart_from_a_call(self):
        rows = markdown.code_panel(["@dataclass", "def f():"], "python", 40)
        assert f"{self._function()}@dataclass\x1b[0m" in rows[1]

    def test_numeric_literal_forms(self):
        for literal in ("0xFF", "1_000", "1.5e3", "0b1010"):
            rows = markdown.code_panel([f"x = {literal}"], "python", 40)
            assert f"{self._number()}{literal}\x1b[0m" in rows[1], literal

    def test_a_registered_language_highlights_its_keywords(self):
        markdown.register_language("ziggy", keywords={"fn", "const"}, line_comments=("//",))
        rows = markdown.code_panel(["fn main() void", "const x = 1"], "ziggy", 40)
        assert f"{self._keyword()}fn\x1b[0m" in rows[1]
        assert f"{self._keyword()}const\x1b[0m" in rows[2]

    def test_built_in_languages_are_registered(self):
        for name in ("python", "zig", "rust", "sql", "go", "bash"):
            assert name in markdown.languages()
        rows = markdown.code_panel(["return 1"], "python", 40)
        assert f"{self._keyword()}return\x1b[0m" in rows[1]

    def test_language_names_are_case_insensitive(self):
        rows = markdown.code_panel(["fn main() {}"], "Rust", 40)
        assert f"{self._keyword()}fn\x1b[0m" in rows[1]

    def test_sql_keywords_match_any_case(self):
        rows = markdown.code_panel(["select a from t"], "sql", 40)
        assert rows[1].count(self._keyword()) == 2

    def test_function_names_and_operators_use_their_slots(self):
        syntax = _theme.current().syntax
        rows = markdown.code_panel(["def hello(x):", "    return call(x) + 1"], "python", 50)
        assert f"{syntax.keyword_style}def\x1b[0m" in rows[1]
        assert f"{syntax.function_style}hello\x1b[0m" in rows[1]
        assert f"{syntax.function_style}call\x1b[0m" in rows[2]
        assert f"{syntax.operator_style}+\x1b[0m" in rows[2]
        assert f"{syntax.number_style}1\x1b[0m" in rows[2]

    def test_a_multiply_is_not_a_comment(self):
        syntax = _theme.current().syntax
        row = markdown.highlight_line("int x = a * b; // tail", language="c")
        assert f"{syntax.operator_style}*\x1b[0m" in row
        assert f"{syntax.comment_style}// tail\x1b[0m" in row
        # a leading star is still a block-comment continuation line
        cont = markdown.highlight_line("* still a comment", language="c")
        assert cont == f"{syntax.comment_style}* still a comment\x1b[0m"

    def test_an_inline_block_comment_keeps_colouring_the_rest(self):
        syntax = _theme.current().syntax
        row = markdown.highlight_line("int x = /* c */ y + 1;", language="c")
        assert f"{syntax.comment_style}/* c */\x1b[0m" in row
        assert f"{syntax.operator_style}+\x1b[0m" in row
        assert f"{syntax.number_style}1\x1b[0m" in row

    def test_a_language_s_own_comments_and_strings(self):
        rows = markdown.code_panel(["-- pick one", "x = 'v'"], "sql", 40)
        assert _theme.current().syntax.comment_style + "-- pick one" in rows[1]
        assert _theme.current().syntax.string_style + "'v'" in rows[2]

    def test_built_in_syntax_palettes_are_visible_and_distinct(self):
        for theme in (_theme.VX_DARK, _theme.VX_LIGHT):
            syntax = theme.syntax
            slots = [
                syntax.keyword_style,
                syntax.string_style,
                syntax.number_style,
                syntax.comment_style,
                syntax.function_style,
                syntax.variable_style,
                syntax.operator_style,
            ]
            assert all(slots), theme.name
            assert len(set(slots)) == len(slots), theme.name

    def test_unknown_language_falls_back_to_the_default_highlight(self):
        lines = ["def f():", '    s = "x"', "    return 42", "# note"]
        assert (
            markdown.code_panel(lines, "klingon", 40)[1:] == markdown.code_panel(lines, "", 40)[1:]
        )

    def test_highlighter_hook_is_offered_every_line_first(self):
        seen = []
        markdown.set_highlighter(
            lambda line, language: seen.append((line, language)) or f"<{line}>"
        )
        rows = markdown.code_panel(["x = 1", "fn f()"], "zig", 30)
        assert seen == [("x = 1", "zig"), ("fn f()", "zig")]
        assert rows[1] == "<x = 1>"
        assert rows[2] == "<fn f()>"

    def test_highlighter_hook_can_decline_a_line(self):
        before = markdown.code_panel(["fn f() {}"], "zig", 30)
        markdown.set_highlighter(lambda line, language: None)
        assert markdown.code_panel(["fn f() {}"], "zig", 30) == before

    def test_clearing_the_hook_restores_the_built_in(self):
        before = markdown.code_panel(["fn f() {}"], "zig", 30)
        markdown.set_highlighter(lambda line, language: "<hooked>")
        assert markdown.code_panel(["fn f() {}"], "zig", 30)[1] == "<hooked>"
        markdown.set_highlighter(None)
        assert markdown.code_panel(["fn f() {}"], "zig", 30) == before

    def test_a_non_callable_highlighter_is_refused(self):
        with pytest.raises(TypeError):
            markdown.set_highlighter("pygments")  # ty: ignore[invalid-argument-type]

    def test_unregistering_a_language_restores_the_default(self):
        markdown.register_language("ziggy", keywords={"fn"})
        assert f"{self._keyword()}fn" in markdown.code_panel(["fn a()"], "ziggy", 30)[1]
        markdown.unregister_language("ziggy")
        assert (
            markdown.code_panel(["fn a()"], "ziggy", 30)[1]
            == markdown.code_panel(["fn a()"], "", 30)[1]
        )

    def test_registering_a_name_replaces_its_grammar(self):
        markdown.register_language("ziggy", keywords={"alpha"})
        markdown.register_language("ziggy", keywords={"beta"})
        rows = markdown.code_panel(["alpha beta"], "ziggy", 30)
        assert rows[1] == "alpha " + f"{self._keyword()}beta\x1b[0m"

    def test_pygments_is_not_imported_when_unused(self):
        code = (
            "import sys, ctx.term.markdown as m;"
            "m.render('```zig\\nfn f() void\\n```', 40);"
            "print('pygments' in sys.modules)"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert out.stdout.strip() == "False", out.stderr

    def test_the_pygments_adapter_degrades_without_pygments(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def blocked(name, *args, **kwargs):
            if name == "pygments" or name.startswith("pygments."):
                raise ImportError("no pygments here")
            return real_import(name, *args, **kwargs)

        markdown.set_highlighter(markdown.pygments_highlighter())
        monkeypatch.setattr(builtins, "__import__", blocked)
        rows = markdown.code_panel(["fn f() void"], "zig", 40)
        assert f"{self._keyword()}fn\x1b[0m" in rows[1]

    def test_the_pygments_adapter_paints_when_available(self):
        if importlib.util.find_spec("pygments") is None:
            pytest.skip("pygments is not installed")
        markdown.set_highlighter(markdown.pygments_highlighter())
        rows = markdown.code_panel(["fn main() {}"], "rust", 40)
        assert "\x1b[" in rows[1]
        assert "fn" in ansi.strip_ansi(rows[1])

    def test_a_four_backtick_fence_holds_a_three_backtick_line(self):
        md = "````markdown\n```python\nprint(1)\n```\n````\nafter"
        rows = plain_rows(md)
        text = "\n".join(rows)
        assert "```python" in text
        assert "print(1)" in text
        assert rows[-1] == "after"

    def test_a_fence_with_a_longer_marker_is_not_closed_by_a_shorter_one(self):
        md = "````\n```\ncode\n```\n````\nprose"
        rows = plain_rows(md)
        assert rows[-1] == "prose"
        assert "code" in "\n".join(rows)


class TestPathologicalShapes:
    """Shapes a stream can hold a renderer hostage to are linear now.

    Each of these re-rendered the whole reply at 60 fps while streaming, so
    a quadratic scan froze the TUI for seconds at a stretch mid-reply (the
    SDK kept streaming fine). Bounds are loose; the shapes took seconds
    before and take milliseconds now.
    """

    def _renders_quickly(self, text: str) -> None:
        started = time.perf_counter()
        rows = markdown.render(text, 100)
        elapsed = time.perf_counter() - started
        assert isinstance(rows, list)
        assert elapsed < 2.0, f"render took {elapsed:.2f}s for {len(text)} chars"

    def test_unclosed_brackets(self):
        self._renders_quickly("see a[0] " + "[" * 20000)

    def test_unmatched_emphasis_markers(self):
        self._renders_quickly("word " * 2000 + "*x " * 8000)

    def test_wide_pipe_line(self):
        wide = ("| " + " | ".join(f"column_{i}" for i in range(200)) + " |") * 20
        self._renders_quickly(wide)


class TestAStreamedReply:
    """A reply that arrives a few characters at a time, frame by frame.

    The host re-renders the whole open paragraph on every token. The wrap of
    the part that has settled is kept between frames, so the frame costs the
    tail -- but the rows must be the ones a cold render of the same text gives.
    """

    def test_a_growing_unbroken_reply_renders_as_a_cold_render_does(self):
        text = (
            "The quick brown fox jumps over the lazy dog while the terminal "
            "renders **bold**, `code` and *italic* spans into one unbroken "
            "paragraph with no blank line anywhere in it, which is the shape "
            "a streamed reply has until it closes.\n"
        )
        from ctx.term import cache

        ansi._lane = None
        for cut in range(0, len(text) + 1):
            streamed = markdown.render(text[:cut], 40)
            cache.bump_generation()
            ansi._lane = None
            ansi._wrap_cached.cache_clear()
            markdown._inline_cached.cache_clear()
            assert streamed == markdown.render(text[:cut], 40), cut


class TestIncrementalInlineParse:
    """A growing paragraph re-parses only its unsettled tail."""

    TEXT = (
        "plain **bold** and *it* and _u_ and `code` and ~~s~~ then [l](http://x.y) and "
        "![a](b.png) plus <https://e.org> and &amp; and snake_case_name and an "
        "**unclosed span that arrives later** and a URL http://example.com/path with _a_b"
    )

    @staticmethod
    def _cold(text: str) -> str:
        markdown._inline_lane = None
        return markdown._inline_impl(text)

    def test_growing_inline_matches_a_cold_parse_at_every_cut(self):
        markdown._inline_lane = None
        for cut in range(1, len(self.TEXT) + 1):
            assert markdown._inline(self.TEXT[:cut]) == self._cold(self.TEXT[:cut]), cut

    def test_an_unclosed_marker_restyles_when_it_closes(self):
        markdown._inline_lane = None
        assert ansi.BOLD not in markdown._inline("a **bo")
        assert ansi.BOLD in markdown._inline("a **bold**")
        markdown._inline_lane = None
        assert ansi.ITALIC not in markdown._inline("snake_case")
        assert ansi.ITALIC in markdown._inline("snake_case_ _it_")

    def test_a_growing_paragraph_renders_rows_like_a_cold_render(self):
        text = self.TEXT + " " + "more prose that keeps arriving " * 6
        markdown._inline_lane = None
        for cut in range(1, len(text) + 1, 7):
            streamed = markdown.render(text[:cut], 40, streaming=True)
            markdown._inline_lane = None
            markdown._inline_cached.cache_clear()
            assert streamed == markdown.render(text[:cut], 40, streaming=True), cut


def test_block_state_is_memoized_per_line_and_starting_state():
    from ctx.term.markdown import code as code_mod

    grammar = code_mod._GRAMMARS["c"]
    code_mod._block_state.cache_clear()
    line = "int x = 1; /* open"
    assert code_mod._block_state(line, grammar, code_mod._BLOCK_NONE) == code_mod._BLOCK_COMMENT
    hits = code_mod._block_state.cache_info().hits
    assert code_mod._block_state(line, grammar, code_mod._BLOCK_NONE) == code_mod._BLOCK_COMMENT
    assert code_mod._block_state.cache_info().hits == hits + 1
    plain = "int y = 2;"
    assert code_mod._block_state(plain, grammar, code_mod._BLOCK_NONE) == code_mod._BLOCK_NONE
    assert (
        code_mod._block_state(plain, grammar, code_mod._BLOCK_COMMENT) == code_mod._BLOCK_COMMENT
    )


class TestAnOpenFenceKeepsItsLines:
    """A streamed fence re-lays only the lines it has not laid out yet.

    ``code_panel`` memoizes each line's highlighted rows and width, so the
    frame cost of a fence that grows by a line is one line's work. The rows
    must be the ones a cold render gives, and a theme, width, grammar or line
    change must drop the memo for what it invalidates.
    """

    @staticmethod
    def _lines(n: int) -> list[str]:
        return [
            f"    value = compute_{i}(request) + {i}  # step {i} of the loop" for i in range(n)
        ]

    @staticmethod
    def _cold(body, language: str, cols: int) -> list[str]:
        markdown.code._PANEL_LINES.clear()
        return markdown.code_panel(list(body), language, cols)

    def test_a_growing_fence_renders_as_a_cold_render_does(self):
        body = self._lines(40)
        for cols in (24, 60, 100):
            for end in range(len(body) + 1):
                grew = markdown.code_panel(list(body[:end]), "python", cols)
                assert grew == self._cold(body[:end], "python", cols), (cols, end)

    def test_only_the_new_lines_are_laid_out(self, monkeypatch):
        body = self._lines(200)
        markdown.code_panel(body, "python", 100)
        laid: list[tuple[str, ...]] = []
        highlight = markdown.code._highlight

        def spy(chunk, theme, language=""):
            laid.append((chunk,))
            return highlight(chunk, theme, language)

        monkeypatch.setattr(markdown.code, "_highlight", spy)
        markdown.code_panel([*body, "    tail = 1"], "python", 100)
        assert laid == [("    tail = 1",)]

    def test_a_changed_line_is_laid_out_again(self):
        body = self._lines(60)
        before = markdown.code_panel(body, "python", 100)
        body[30] = "    value = 0"
        after = markdown.code_panel(body, "python", 100)
        assert after != before
        assert after == self._cold(body, "python", 100)

    def test_a_wider_box_lays_the_lines_out_again(self):
        body = [f"    call({i}) {{ return {i} }}" for i in range(30)]
        wide = markdown.code_panel(body, "python", 100)
        narrow = markdown.code_panel(body, "python", 20)
        assert narrow == self._cold(body, "python", 20)
        assert narrow != wide
        assert markdown.code_panel(body, "python", 100) == wide

    def test_a_theme_switch_lays_the_lines_out_again(self):
        body = self._lines(10)
        before = markdown.code_panel(body, "python", 60)
        _theme.apply_theme(_theme.VX_LIGHT)
        try:
            after = markdown.code_panel(body, "python", 60)
            assert after == self._cold(body, "python", 60)
            assert after != before
        finally:
            _theme.apply_theme(_theme.VX_DARK)
        assert markdown.code_panel(body, "python", 60) == before

    def test_a_new_grammar_lays_the_lines_out_again(self):
        body = ["alpha beta"]
        before = markdown.code_panel(body, "ziggy", 40)
        markdown.register_language("ziggy", keywords={"alpha"})
        try:
            after = markdown.code_panel(body, "ziggy", 40)
            assert after == self._cold(body, "ziggy", 40)
            assert after != before
        finally:
            markdown.unregister_language("ziggy")

    def test_a_new_highlighter_lays_the_lines_out_again(self):
        body = self._lines(4)
        before = markdown.code_panel(body, "python", 60)
        markdown.set_highlighter(lambda line, language: f"<{line}>")
        try:
            assert markdown.code_panel(body, "python", 60)[1] == f"<{body[0]}>"
        finally:
            markdown.set_highlighter(None)
        assert markdown.code_panel(body, "python", 60) == before

    def test_the_panel_stays_exactly_as_wide_as_its_content_demands(self):
        body = ["short"]
        first = markdown.code_panel(body, "python", 100)
        assert ansi.width(first[-1]) == len("python") + 4  # the label decides, not 5 cells
        markdown.code_panel([*body, "x" * 40], "python", 100)  # grow, then shrink back
        assert markdown.code_panel(body, "python", 100) == first
        grown = markdown.code_panel([*body, "x" * 40], "python", 100)
        assert ansi.width(grown[-1]) == 40
        assert markdown.code_panel([*body, "x" * 40], "", 100) == self._cold(
            [*body, "x" * 40], "", 100
        )


def test_narrow_widths_keep_every_construct_inside_cols():
    source = (
        "- item with text\n"
        "  1. nested ordered item\n"
        "- [ ] a task\n"
        "> a quoted line\n\n"
        "Reference[^a].\n\n"
        "[^a]: A note.\n\n"
        "终端日志 😀 and prose\n\n"
        "```py\nprint(1)\n```\n"
    )
    for cols in range(1, 10):
        rows = markdown.render(source, cols)
        assert rows, cols
        assert all(ansi.width(row) <= cols for row in rows), (cols, rows)
