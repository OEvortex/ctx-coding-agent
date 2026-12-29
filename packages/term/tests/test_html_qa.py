"""Regression tests for HTML/CSS parser and renderer QA fixes."""

import pytest
from ctx.term import ansi
from ctx.term.html import HTML, render


@pytest.fixture(autouse=True)
def _truecolor(monkeypatch):
    monkeypatch.setenv("COLORTERM", "truecolor")


def plain(html: str, cols: int = 40, css: str = "") -> list[str]:
    return [ansi.strip_ansi(row) for row in render(html, cols, css=css)]


class TestParserFixes:
    def test_style_in_head_is_applied(self):
        html = (
            "<html><head><title>T</title><style>p { color: #ff0000 }</style></head>"
            "<body><p>Hi</p></body></html>"
        )
        assert "\x1b[38;2;255;0;0mHi" in "".join(render(html, 30))

    def test_head_text_and_script_are_not_rendered(self):
        html = (
            "<head><title>secret</title>"
            "<script>var x = '<p>bad</p>';</script>"
            "<style>p { color: #ff0000 }</style></head><p>ok</p>"
        )
        assert plain(html, 30) == ["ok"]
        assert "\x1b[38;2;255;0;0mok" in "".join(render(html, 30))

    def test_br_in_paragraph_breaks_line(self):
        assert plain("<p>line1<br>line2</p>") == ["line1", "line2"]

    def test_hidden_br_does_not_break(self):
        assert plain("<p>a<br style='display:none'>b</p>") == ["ab"]

    def test_nested_blocks_in_div_keep_breaks(self):
        assert plain("<div><p>first</p><p>second</p></div>") == ["first", "", "second"]

    def test_hr_between_nested_paragraphs_renders(self):
        assert plain("<div><p>a</p><hr><p>b</p></div>", 10) == ["a", "", "─" * 10, "", "b"]

    def test_list_item_with_paragraphs_keeps_breaks(self):
        assert plain("<ul><li><p>a</p><p>b</p></li></ul>") == ["• a", "", "  b"]


class TestBoxModelFixes:
    def test_padding_not_inherited_by_block_children(self):
        rows = render("<div style='padding:1 2; border:1px'><p>Card</p></div>", 20)
        text = [ansi.strip_ansi(row) for row in rows]
        assert len(text) == 3
        assert all(ansi.width(row) == 20 for row in rows)
        assert text[1].startswith("│   Card") and text[1].endswith("│")

    def test_border_rows_align_right_rail(self):
        rows = render("<div style='border:1px'><p>short</p></div>", 20)
        text = ansi.strip_ansi(rows[0])
        assert text.startswith("│ short")
        assert text.endswith("│")
        assert ansi.width(rows[0]) == 20

    def test_border_zero_has_no_bogus_color(self):
        from ctx.term.html.model import _Node
        from ctx.term.html.selectors import _Stylesheet

        sheet = _Stylesheet("div { border: 0 }")
        overrides, _ = sheet.overrides_for(_Node("div", parent=_Node("root")))
        assert overrides.border == 0
        assert overrides.border_color in (None, "")

    def test_border_none_clears_border(self):
        rows = plain("<p style='border:1px solid red'>a</p><p style='border:none'>b</p>")
        assert "│" in rows[0]
        assert rows[2] == "b"

    def test_horizontal_margins_apply_to_blocks(self):
        assert plain("<p style='margin-left:4'>hi</p>", 20) == ["    hi"]
        assert plain("<p style='margin:1 4'>hi</p>", 20) == ["    hi"]

    def test_background_shorthand_extracts_color_token(self):
        html = "<p style='background: #ff0000 no-repeat'>x</p>"
        assert "\x1b[48;2;255;0;0m" in "".join(render(html, 20))

    def test_padded_container_table_fits_width(self):
        rows = render(
            "<div style='padding:0 10px'><table>"
            "<tr><th>alpha beta gamma delta epsilon</th></tr></table></div>",
            30,
        )
        assert all(ansi.width(row) <= 30 for row in rows)
        assert "alpha" in "\n".join(ansi.strip_ansi(row) for row in rows)

    def test_pre_with_padding_fits_width(self):
        rows = render("<pre style='padding:0 2'>" + "x" * 40 + "</pre>", 20)
        assert all(ansi.width(row) <= 20 for row in rows)


class TestNarrowWidthsFixes:
    def test_blockquote_never_overflows(self):
        html = "<blockquote>quoted words that wrap around narrow terminals</blockquote>"
        for cols in range(1, 20):
            rows = render(html, cols)
            assert all(ansi.width(row) <= cols for row in rows), cols

    def test_block_image_wraps(self):
        rows = render("<img alt='a long alt text here'>", 10)
        assert all(ansi.width(row) <= 10 for row in rows)
        assert "image" in ansi.strip_ansi(rows[0])


class TestSelectorsFixes:
    def test_attribute_presence_and_equality(self):
        html = (
            "<style>p[data-x]{color:#ff0000} p[title=hi]{font-weight:bold}</style>"
            "<p data-x title=hi>yes</p><p>no</p>"
        )
        rows = render(html, 40)
        assert "\x1b[38;2;255;0;0m" in rows[0] and "\x1b[1m" in rows[0]
        assert "\x1b[38;2;255;0;0m" not in rows[2]

    def test_attribute_operators_and_quote_space(self):
        html = (
            "<style>p[title='a b']{color:#ff0000} p[class*=warn]{font-weight:bold}</style>"
            "<p title='a b' class='big-warn'>a</p><p title='a' class='ok'>b</p>"
        )
        rows = render(html, 40)
        assert "\x1b[38;2;255;0;0m" in rows[0] and "\x1b[1m" in rows[0]
        assert "\x1b[38;2;255;0;0m" not in rows[2]

    def test_attribute_prefix_suffix_pipe_and_insensitive(self):
        html = (
            "<style>p[class^=hi]{color:#ff0000} p[class$=lo]{font-weight:bold} "
            "p[lang|=en]{text-decoration:underline} p[title=HI i]{font-style:italic}</style>"
            "<p class=high>a</p><p class=hello>b</p><p lang=en-US>c</p><p title=hi>d</p>"
        )
        rows = render(html, 40)
        indexed = {ansi.strip_ansi(row): row for row in rows if ansi.strip_ansi(row)}
        assert "\x1b[38;2;255;0;0m" in indexed["a"]
        assert "\x1b[1m" in indexed["b"]
        assert "\x1b[4m" in indexed["c"]
        assert "\x1b[3m" in indexed["d"]

    def test_sibling_combinators(self):
        html = (
            "<style>h1 + p{color:#ff0000} span ~ p{font-weight:bold}</style>"
            "<h1>T</h1><p>next</p><span>s</span><p>later</p>"
        )
        rows = render(html, 40)
        text = {ansi.strip_ansi(row): row for row in rows if ansi.strip_ansi(row)}
        assert "\x1b[38;2;255;0;0m" in text["next"]
        assert "\x1b[38;2;255;0;0m" not in text["later"]
        assert "\x1b[1m" in text["later"]

    def test_nth_child_uses_identity_for_identical_siblings(self):
        html = "<style>li:nth-child(2){color:#ff0000}</style><ul><li>a</li><li>a</li></ul>"
        rows = render(html, 40)
        assert "\x1b[38;2;255;0;0m" not in rows[0]
        assert "\x1b[38;2;255;0;0m" in rows[1]

    def test_at_media_rules_are_ignored(self):
        html = "<style>@media (max-width: 10px) { p { color: #ff0000 } }</style><p>x</p>"
        assert "\x1b[38;2;255;0;0m" not in "".join(render(html, 40))


class TestColorDepth:
    def test_truecolor_when_advertised(self):
        html = "<p style='color:#ff0000; background-color:#00ff00'>x</p>"
        joined = "".join(render(html, 10))
        assert "\x1b[38;2;255;0;0m" in joined
        assert "\x1b[48;2;0;255;0m" in joined

    def test_256_color_when_term_supports_it(self, monkeypatch):
        monkeypatch.delenv("COLORTERM", raising=False)
        monkeypatch.setenv("TERM", "xterm-256color")
        html = "<p style='color:#ff0000; background-color:#00ff00'>x</p>"
        joined = "".join(render(html, 10))
        assert "38;5;" in joined and "48;5;" in joined
        assert "38;2;" not in joined and "48;2;" not in joined

    def test_basic_16_colors_when_only_16(self, monkeypatch):
        monkeypatch.delenv("COLORTERM", raising=False)
        monkeypatch.setenv("TERM", "xterm")
        joined = "".join(render("<p style='color:#ff0000'>x</p>", 10))
        assert "\x1b[91m" in joined
        assert "38;5;" not in joined and "38;2;" not in joined

    def test_no_color_drops_html_colors(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        html = "<p style='color:#ff0000; background-color:#00ff00'>x</p>"
        joined = "".join(render(html, 10))
        assert "\x1b[38;" not in joined and "\x1b[48;" not in joined


class TestFlexAndBuilderFixes:
    def test_flex_shorthand_number_is_grow_not_basis(self):
        rows = plain("<div style='display:flex'><p style='flex:1'>a</p><p>b</p></div>", 20)
        assert rows == ["a" + " " * 18 + "b"]

    def test_flex_shorthand_with_basis(self):
        rows = plain("<div style='display:flex'><p style='flex:1 1 5'>a</p><p>b</p></div>", 20)
        assert rows[0].startswith("a") and rows[0].endswith("b")

    def test_builder_nested_lists_do_not_mutate_document(self):
        page = HTML(width=40).p("intro").ul(["first", {"text": "parent", "children": ["child"]}])
        markup = page.to_html()
        assert markup.count("intro") == 1
        assert markup == (
            "<p>intro</p>\n<ul><li>first</li><li>parent<ul><li>child</li></ul></li></ul>"
        )
        assert plain(markup) == ["intro", "", "• first", "• parent", "  • child"]
