"""Generative UI: streaming parse, evaluation, terminal rows, keyboard runtime."""

from pathlib import Path

import ctx.term as term
from ctx.term import genui, mouse
from ctx.term.genui import functions as genui_functions

STEPPER = (
    "root = Card([title, stepper, list, copy])\n$guests = 4\n$got = []\ntitle = "
    'Title("Pasta night for " + @Plural($guests, "guest"), "lg")\nstepper = '
    'Row([IconButton("minus", @Set($guests, @Clamp($guests - 1, 1, 20)), "Fewer"), '
    'Text($guests + "", "lg", null, "semibold"), IconButton("plus", @Set($guests, '
    '@Clamp($guests + 1, 1, 20)), "More")], 3)\nlines = @Each(base, "i", {name: '
    'i.name, qty: @Round(i.qty * $guests / 4) + i.unit})\nlist = Col(@Each(lines, "l", '
    'Pressable([Row([Text(@Includes($got, l.name) ? "[x] " : "[ ] ", "sm"), '
    'Text(l.qty + " " + l.name, "sm", null, null, false, @Includes($got, l.name))], '
    "2)], @Set($got, @Toggle($got, l.name)), @Includes($got, l.name), 2)), 1)\ncopy = "
    'Button("Copy list", @CopyToClipboard(@Join(@Each(lines, "l", "- " + l.qty + " " '
    '+ l.name), "\\n")), "outline", null, "sm", "copy")\nbase = [{name: "spaghetti", '
    'qty: 400, unit: " g"}, {name: "tomatoes", qty: 6, unit: ""}, {name: "parmesan", '
    'qty: 80, unit: " g"}]'
)

SAVINGS = """root = Card([head, total, slider, reset])
$initial = 10000
$years = 30
$rate = 5
head = Title("Retirement savings", "lg")
total = Title(@Format($initial * @Pow(1 + $rate / 100, $years), "currency", 0), "xl")
slider = Slider($years, 1, 50, 1, "Years")
reset = Button("Reset", @Reset($years, $initial), "ghost")"""

#: The demo program's shape: wrapped call arguments, a dict list inside an
#: ``@Each``, a ternary and a trailing ``@Concat`` -- every construct that used
#: to leave a half-written string or bracket in the middle of a stream frame.
STREAMED = """root = Card([head, body, actions], "outline", 1, 2)
$years = 20
$rate = 7
$name = "friend"
head = Row([
  Title("A " + @Plural($years, "year") + " plan, " + $name, "lg"),
  Badge("live", "success")
], 2, "center", "between")
body = Col([slider, stats, growth], 1)
slider = Slider($years, 1, 40, 1, "Years", " yr")
deposited = 500 * 12 * $years
compounded = @Round(deposited * @Pow(1 + $rate / 100, $years))
projected = $years > 10 ? compounded : deposited
stats = Row([
  Stat("Deposited", @Format(deposited, "currency", 0)),
  Stat("Projected", @Format(projected, "currency", 0))
], 2, "center", "between")
growth = Chart("line", @Each(@Range(0, 6), "i", {
  year: $years * i / 5,
  balance: @Round(deposited * i / 5 * @Pow(1 + $rate / 100, $years * (1 - i / 5)))
}), "year", ["balance"], "currency", false, 5)
summary = @Concat(["Saving ", @Format(500, "currency", 0), " a month for ",
  @Plural($years, "year")])
actions = Row([
  Button("Copy summary", @CopyToClipboard(summary), "outline", null, "sm", "copy")
], 2)
"""


def plain(rows):
    return term.ansi.strip_ansi("\n".join(rows))


class TestStreaming:
    def test_partial_lines_render_and_complete(self):
        ui = genui.GenUI()
        # root + declarations + a truncated title line: shell renders, no crash.
        ui.feed('root = Col([title, body])\n$guests = 4\ntitle = Title("Pasta for " + $guests)\n')
        rows = ui.render(60, streaming=True)
        assert rows
        assert not ui.is_complete  # body undefined / more coming
        ui.feed('body = Text("qty " + @Round(400 * $guests / 4) + " g")\n')
        rows = ui.render(60)
        assert "400 g" in plain(rows)
        assert ui.is_complete

    def test_half_written_last_line_is_skipped(self):
        ui = genui.GenUI('root = Title(name)\nname = Text("unterminated')
        rows = ui.render(40, streaming=True)
        assert rows == []
        assert ui.errors  # recorded, not fatal
        ui.feed('")\n')
        assert "unterminated" in plain(ui.render(40))
        assert ui.is_complete

    def test_partial_programs_never_raise(self):
        # Each pair is (still arriving, the same input once it is complete).
        # A multi-line statement is the shape that used to raise: the joined
        # logical line went through the tokenizer, which rejected a half-written
        # string mid-stream.
        pairs = [
            ('root = Col([\n  Text("hello")\n]', 'root = Col([\n  Text("hello")\n])'),
            ('root = Col([\n  Text("hello', 'root = Col([\n  Text("hello")\n])'),
            ("root = Col([\n  Text(1), 2", "root = Col([\n  Text(1), 2\n])"),
            ('root = Card([\n  Title("x")\n], 1', 'root = Card([\n  Title("x")\n], 1)'),
            (
                'root = Col([head])\nhead = Text("a" +',
                'root = Col([head])\nhead = Text("a" + "b")',
            ),
            ('root = Text("a\\', 'root = Text("a\\"b")'),
            ('root = Col([\n  Text("a",', 'root = Col([\n  Text("a", "sm")\n])'),
        ]
        for partial, complete in pairs:
            ui = genui.GenUI()
            for char in partial:
                ui.feed(char)
                rows = ui.render(40, streaming=True)  # must not raise
                assert isinstance(rows, list)
            assert not ui.is_complete
            assert plain(genui.GenUI(complete).render(40)).startswith("⚠") is False, complete
            assert genui.GenUI(complete).is_complete, complete

    def test_character_by_character_stream_never_raises(self):
        program = STREAMED
        ui = genui.GenUI()
        frames = []
        for char in program:
            ui.feed(char)
            rows = ui.render(64, streaming=True)
            assert isinstance(rows, list)
            frames.append(rows)
        assert frames[-1] == ui.render(64)
        assert ui.is_complete
        assert ui.render(64) and not ui.last_errors

    def test_trailing_comma_in_lists_and_calls(self):
        # What a formatter (or a model writing one item per line) leaves behind.
        ui = genui.GenUI('root = Col([\n  Text("a"),\n  Text("b"),\n])\n')
        assert ui.errors == []
        text = plain(ui.render(40))
        assert "a" in text and "b" in text
        assert genui.GenUI('root = Text("a", "sm",)').errors == []
        assert genui.GenUI('root = Text([1, 2, 3,][0] + "")').errors == []
        assert genui.GenUI('root = Text(@Round([1.6,][0]) + "")').errors == []

    def test_double_comma_is_an_error_that_names_the_spot(self):
        for source in ('root = Text([1,,2][0] + "")', 'root = Text("a",, "sm")'):
            ui = genui.GenUI(source)
            assert len(ui.errors) == 1, ui.errors
            assert "unexpected ','" in ui.errors[0] and "column" in ui.errors[0], ui.errors

    def test_missing_comma_is_an_error_that_names_the_spot(self):
        for source in ('root = Text([1 2][0] + "")', 'root = Text("a" "sm")'):
            ui = genui.GenUI(source)
            assert len(ui.errors) == 1, ui.errors
            assert "expected ','" in ui.errors[0] and "column" in ui.errors[0], ui.errors

    def test_references_may_precede_definitions(self):
        # Hoisting: root is first, data last (the streaming order).
        rows = genui.render(STEPPER, 70)
        text = plain(rows)
        assert "Pasta night for 4 guests" in text
        assert "400 g spaghetti" in text
        assert term.ansi.width(text.splitlines()[0]) <= 70


class TestStateAndKeys:
    def test_slider_arrow_updates_computed_kpi(self):
        ui = genui.GenUI(SAVINGS)
        before = plain(ui.render(60, interactive=True))
        assert "$43,219" in before
        # Focus order: Slider is the first focusable.
        assert ui.focusables[0].kind == "slider"
        assert ui.handle_key("right") is True
        after = plain(ui.render(60))
        assert "$45,380" in after  # 31 years

    def test_reset_button_restores_defaults(self):
        ui = genui.GenUI(SAVINGS)
        ui.render(60, interactive=True)
        ui.handle_key("tab")  # slider -> reset button
        assert ui.focusables[ui.focus_index].kind == "button"
        ui.handle_key("right")
        ui.handle_key("enter")
        assert ui.state["years"] == 30
        assert "$43,219" in plain(ui.render(60))

    def test_pressable_enter_toggles_checklist(self):
        ui = genui.GenUI(STEPPER)
        ui.render(70, interactive=True)
        pressables = [i for i, f in enumerate(ui.focusables) if f.kind == "pressable"]
        assert len(pressables) == 3
        ui.focus_index = pressables[0]
        ui.handle_key("enter")
        assert ui.state["got"] == ["spaghetti"]
        text = plain(ui.render(70))
        assert "[x]" in text and "400 g spaghetti" in text

    def test_stepper_buttons_change_state(self):
        ui = genui.GenUI(STEPPER)
        ui.render(70, interactive=True)
        plus = ui.focusables[1]
        assert plus.kind == "button"
        ui.focus_index = 1
        ui.handle_key("enter")
        assert ui.state["guests"] == 5
        assert "Pasta night for 5 guests" in plain(ui.render(70))

    def test_copy_action_drains(self):
        ui = genui.GenUI(STEPPER)
        ui.render(70, interactive=True)
        copy_idx = next(i for i, f in enumerate(ui.focusables) if f.label == "Copy list")
        ui.focus_index = copy_idx
        ui.handle_key("enter")
        actions = ui.drain_actions()
        assert actions and actions[0]["kind"] == "copy"
        assert "- 400 g spaghetti" in actions[0]["text"]
        assert ui.drain_actions() == []

    def test_to_assistant_default_button(self):
        src = 'root = Button("Tell me more")'
        ui = genui.GenUI(src)
        ui.render(40, interactive=True)
        ui.handle_key("enter")
        assert ui.drain_actions() == [
            {"kind": "assistant", "text": "Tell me more", "context": None}
        ]

    def test_segmented_and_input_keys(self):
        src = """root = Col([seg, name])
$view = "Week"
$name = ""
seg = SegmentedControl($view, ["Day", "Week", "Month"])
name = Input($name, "Name", "text", "who")"""
        ui = genui.GenUI(src)
        ui.render(50, interactive=True)
        assert ui.handle_key("right") is True
        assert ui.state["view"] == "Month"
        assert "[Month]" in plain(ui.render(50))
        ui.handle_key("tab")
        for ch in "sam":
            assert ui.handle_key(ch) is True
        assert ui.state["name"] == "sam"
        assert "sam" in plain(ui.render(50))

    def test_keys_without_focusables_are_not_consumed(self):
        ui = genui.GenUI('root = Title("static")')
        ui.render(40, interactive=True)
        assert ui.handle_key("tab") is False
        assert ui.handle_key("x") is False


class TestComponents:
    def test_table_and_chart_rows(self):
        src = """root = Col([t, c])
t = Table(["Plan", "Price"], [["Basic", "$9"], ["Pro", "$29"]])
c = Chart("bar", data, "month", ["revenue"])
data = [{month: "Jan", revenue: 10}, {month: "Feb", revenue: 30}, {month: "Mar", revenue: 20}]"""
        text = plain(genui.render(src, 60))
        assert "Basic" in text and "$29" in text
        assert "Feb" in text and "█" in text and "30" in text

    def test_pie_chart_proportions(self):
        src = """root = Chart("donut", data, "kind", ["value"])
data = [{kind: "A", value: 3}, {kind: "B", value: 1}]"""
        text = plain(genui.render(src, 50))
        assert "A · 3 (75%)" in text
        assert "B · 1 (25%)" in text

    def test_checkbox_radio_select(self):
        src = """root = Col([done, pick, choice])
$done = false
$pick = "b"
$choice = "x"
done = Checkbox($done, "Ship it")
pick = RadioGroup($pick, [{value: "a", label: "Alpha"}, {value: "b", label: "Beta"}], "Pick")
choice = Select($choice, ["x", "y"], "Letter")"""
        ui = genui.GenUI(src)
        text = plain(ui.render(50, interactive=True))
        assert "[ ] Ship it" in text
        assert "◉ Beta" in text
        ui.handle_key("enter")  # checkbox is first focusable
        assert ui.state["done"] is True
        ui.handle_key("tab")
        ui.handle_key("down")
        assert ui.state["pick"] == "a"

    def test_unsupported_components_degrade(self):
        src = """root = Col([m, img, draw, vid])
m = Map([MapMarker("A", 1, 2), MapMarker("B", 3, 4)], true)
img = SearchImage("Golden Gate")
draw = Svg([Rect(0, 0, 10, 10)], "0 0 100 100", "a square")
vid = YouTube("abc123", "Demo")"""
        text = plain(genui.render(src, 60))
        assert "1. A (1, 2)" in text
        assert "[image: Golden Gate]" in text
        assert "[drawing: a square]" in text
        assert "[video: Demo]" in text

    def test_unknown_component_and_function_do_not_crash(self):
        src = """root = Col([a, b])
a = Text("value " + @Nope(1))
b = Wibble("fallback text")"""
        text = plain(genui.render(src, 50))
        assert "fallback text" in text

    def test_box_pixel_height_is_not_terminal_rows(self):
        # height is pixels on the web (64px), never 64 terminal rows.
        src = 'root = Box([Text("hi")], null, null, null, null, null, null, 96, 64)'
        rows = genui.render(src, 40)
        assert len(rows) <= 6
        assert "hi" in plain(rows)

    def test_empty_box_is_a_progress_bar(self):
        src = (
            'root = Box([Box([], null, null, null, "chart2", "full", null, "50%", 6)], '
            'null, null, null, "border", "full", null, "100%", 6)'
        )
        text = plain(genui.render(src, 40))
        assert "█" in text

    def test_divide_by_zero_is_null_not_crash(self):
        src = 'root = Text("x" + @Default(1 / 0, 7))'
        assert "x7" in plain(genui.render(src, 40))


class TestFunctions:
    def test_data_functions(self):
        src = """root = Col([a, b, c, d])
rows = [{r: "N", amt: 10}, {r: "S", amt: 30}, {r: "N", amt: 20}]
a = Text("total " + @Sum(rows.amt))
b = Text("by-region " + @Join(@Each(@GroupBy(rows, "r", "amt"), "g", g.key + "=" + g.value), ","))
c = Text("top " + @Top(rows, "amt", 1)[0].r)
d = Text("split " + @Join(@Allocate(100, [1, 1, 1]), ","))"""
        text = plain(genui.render(src, 70))
        assert "total 60" in text
        assert "N=30" in text and "S=30" in text
        assert "top S" in text
        assert "33.34,33.33,33.33" in text

    def test_each_template_can_rereference_definitions(self):
        # A def first resolved as @Each's list must still resolve inside
        # the template (the evaluator cache used to null it out).
        src = """root = Text(@Join(@Each(rows, "r", r.v + @Sum(rows.v)), ","))
rows = [{v: 1}, {v: 2}]"""
        assert "4,5" in plain(genui.render(src, 40))

    def test_indexed_rows_inside_each(self):
        src = """root = Text(@Join(@Each(@Range(0, 2), "i", rows[i * 2].v), ","))
rows = [{v: "a"}, {v: "b"}, {v: "c"}, {v: "d"}]"""
        assert "a,c" in plain(genui.render(src, 40))

    def test_text_markdown_inline(self):
        rows = genui.render(
            'root = Text("**bold** and `code` and [link](https://example.com)")', 60
        )
        text = plain(rows)
        assert "bold" in text and "**" not in text and "`" not in text
        assert "link" in text
        assert any("\x1b[1m" in row for row in rows)  # the bold survived as SGR

    def test_format_and_dates(self):
        src = """root = Col([a, b])
a = Text(@Format(1234567, "compact", 1) + " " + @Format(45, "percent"))
b = Text(@FormatDate(@AddDays("2026-10-09", 2), "iso"))"""
        text = plain(genui.render(src, 50))
        assert "1.2M" in text and "45%" in text and "2026-10-11" in text

    def test_add_months_keeps_the_day_across_the_year(self):
        # ``_add_months`` indexed a two-entry "days in month" list, so every
        # month past February raised and the call went null.
        src = """root = Col([a, b, c])
a = Text(@AddMonths("2026-10-09", 2))
b = Text(@AddMonths("2026-01-31", 1))
c = Text(@AddMonths("2026-12-15", 1))"""
        rows = [row for row in plain(genui.render(src, 40)).splitlines() if row]
        assert rows == ["2026-12-09", "2026-02-28", "2027-01-15"]


class TestConcatText:
    """``@Concat`` builds one line; it used to hand the renderer a list."""

    def test_number_then_string(self):
        # The reported defect: a Stat value painted ``[14, ' b']``.
        src = 'root = Col([Stat("x", @Concat([$n, " b"]))])\n$n = 14'
        text = plain(genui.render(src, 40))
        assert "14 b" in text
        assert "'" not in text and "[" not in text and "]" not in text

    def test_string_then_number(self):
        src = 'root = Stat("x", @Concat(["n=", $n]))\n$n = 14'
        assert "n=14" in plain(genui.render(src, 40))

    def test_several_arguments_keep_their_order(self):
        src = 'root = Stat("x", @Concat("a", 1, "b", true, null, "c"))'
        assert "a1btruec" in plain(genui.render(src, 40))

    def test_an_empty_list_is_empty_text(self):
        src = 'root = Col([Text("a"), Stat("x", @Concat([])), Text("b")])'
        text = plain(genui.render(src, 40))
        assert "[]" not in text
        assert [row for row in plain(genui.render(src, 40)).splitlines() if row] == ["a", "x", "b"]

    def test_nested_lists_contribute_their_items(self):
        concat = genui_functions._FUNCTIONS["Concat"]
        assert concat([["a", ["b", ["c"]]], 2.0]) == "abc2"
        src = 'root = Text(@Concat([@Split("a,b", ","), " c"]))'
        assert plain(genui.render(src, 40)) == "ab c"

    def test_text_transforms_map_over_a_list(self):
        # The other list-taking builtins had the same repr defect: a list
        # reaching @Upper and friends was stringified to ``['A', 'B']``.
        src = """root = Col([row, trimmed, cut])
row = Text(@Join(@Upper(@Split("a, b,c", ",")), "/"))
trimmed = Text(@Join(@Trim([" x ", "y "]), "|"))
cut = Text(@Join(@Truncate(["abcdef", "ghijkl"], 3, ".."), "|"))"""
        text = plain(genui.render(src, 40))
        assert "A/B/C" in text
        assert "x|y" in text
        assert "a..|g.." in text
        assert "[" not in text and "'" not in text

    def test_plural_rejects_a_list_count(self):
        # A list is not a count: the call goes null instead of painting a repr.
        assert genui_functions._FUNCTIONS["Plural"]([[1, 2], "year"]) is None


class TestDateFamily:
    """A datetime keeps its clock through every date builtin."""

    @staticmethod
    def call(name, *args):
        return genui_functions._FUNCTIONS[name](list(args))

    def test_format_date_paints_the_time_of_a_datetime(self):
        # The reported defect: the date half was parsed first, so the clock
        # was fabricated as midnight for every ISO timestamp.
        src = """root = Col([a, b, c, d])
a = Text(@FormatDate("2026-12-20T15:56:20", "time"))
b = Text(@FormatDate("2026-12-20T15:56:20", "datetime"))
c = Text(@FormatDate("2026-12-20T15:56:20", "iso"))
d = Text(@FormatDate("2026-12-20T15:56:20", "date"))"""
        rows = [row for row in plain(genui.render(src, 40)).splitlines() if row]
        assert rows == ["3:56 PM", "Dec 20, 2026 3:56 PM", "2026-12-20T15:56:20", "Dec 20, 2026"]

    def test_a_bare_date_is_midnight(self):
        src = """root = Col([a, b, c, d])
a = Text(@FormatDate("2026-12-20", "time"))
b = Text(@FormatDate("2026-12-20", "datetime"))
c = Text(@FormatDate("2026-12-20", "iso"))
d = Text(@FormatDate("2026-12-20", "date"))"""
        text = plain(genui.render(src, 40))
        rows = [row for row in text.splitlines() if row]
        assert rows == ["12:00 AM", "Dec 20, 2026 12:00 AM", "2026-12-20", "Dec 20, 2026"]

    def test_offset_and_z_and_space_separators_keep_the_wall_clock(self):
        # The clock is the one written in the string; no conversion to local
        # time, and no conversion to UTC for ``Z``.
        assert self.call("FormatDate", "2026-12-20T15:56:20+05:30", "time") == "3:56 PM"
        assert self.call("FormatDate", "2026-12-20T15:56:20-08:00", "time") == "3:56 PM"
        assert self.call("FormatDate", "2026-12-20T15:56:20Z", "time") == "3:56 PM"
        assert self.call("FormatDate", "2026-12-20 15:56:20", "time") == "3:56 PM"

    def test_now_paints_the_current_clock(self):
        from datetime import datetime

        before = datetime.now()
        rows = genui.render('root = Text(@FormatDate(@Now(), "time"))', 40)
        after = datetime.now()
        painted = plain(rows)
        asked = {
            f"{(m.hour % 12) or 12}:{m.minute:02d} {m.strftime('%p')}" for m in (before, after)
        }
        assert painted in asked, painted

    def test_epoch_seconds_keep_their_clock(self):
        from datetime import datetime

        # 2026-12-20 15:56:20 in local time, whatever the machine's zone is.
        epoch = datetime(2026, 12, 20, 15, 56, 20).timestamp()
        assert self.call("FormatDate", epoch, "time") == "3:56 PM"

    def test_malformed_and_date_only_forms_are_null_not_a_crash(self):
        assert self.call("FormatDate", "2026", "date") is None
        assert self.call("FormatDate", "2026-02-30", "iso") is None
        assert self.call("FormatDate", "nope", "time") is None
        assert self.call("FormatDate", "2026-13-01T00:00:00", "iso") is None
        assert self.call("AddDays", "nope", 1) is None
        assert self.call("AddMonths", "2026", 1) is None
        assert self.call("Weekday", "2026", "long") is None
        assert self.call("StartOf", "2026-02-30", "month") is None

    def test_parse_keeps_the_type_of_what_it_read(self):
        from datetime import date, datetime

        from ctx.term.genui.values import _parse_date

        assert _parse_date("2026-12-20") == date(2026, 12, 20)
        assert type(_parse_date("2026-12-20")) is date
        assert _parse_date("2026-12-20T15:56:20") == datetime(2026, 12, 20, 15, 56, 20)
        assert type(_parse_date("2026-12-20T15:56:20")) is datetime
        assert _parse_date("2026-12-20T15:56:20Z") == datetime(2026, 12, 20, 15, 56, 20)
        assert _parse_date("2026-12-20 15:56:20") == datetime(2026, 12, 20, 15, 56, 20)
        assert _parse_date("2026-12-20T15:56:20+05:30") == datetime(2026, 12, 20, 15, 56, 20)
        assert _parse_date("2026-12-20T15:56") == datetime(2026, 12, 20, 15, 56)
        assert _parse_date("2026") is None
        assert _parse_date("") is None
        assert _parse_date(None) is None

    def test_add_days_keeps_the_clock(self):
        assert self.call("AddDays", "2026-12-20T15:56", 1) == "2026-12-21T15:56:00"
        assert self.call("AddDays", "2026-01-01T00:15", -1) == "2025-12-31T00:15:00"
        assert self.call("AddDays", "2026-12-20", 1) == "2026-12-21"
        assert self.call("AddDays", "2026-12-20", 0) == "2026-12-20"

    def test_add_days_crosses_leap_days_and_month_ends(self):
        assert self.call("AddDays", "2028-02-28T06:30", 1) == "2028-02-29T06:30:00"
        assert self.call("AddDays", "2028-02-29T06:30", 1) == "2028-03-01T06:30:00"
        assert self.call("AddDays", "2026-02-28T06:30", 1) == "2026-03-01T06:30:00"
        assert self.call("AddDays", "2026-12-31T23:59", 1) == "2027-01-01T23:59:00"

    def test_add_months_keeps_the_clock_and_clamps(self):
        assert self.call("AddMonths", "2026-01-31T15:56", 1) == "2026-02-28T15:56:00"
        assert self.call("AddMonths", "2028-01-31T15:56", 1) == "2028-02-29T15:56:00"
        assert self.call("AddMonths", "2026-12-15T08:05", 1) == "2027-01-15T08:05:00"
        assert self.call("AddMonths", "2028-02-29T10:00", 12) == "2029-02-28T10:00:00"
        assert self.call("AddMonths", "2026-10-09", 2) == "2026-12-09"
        assert self.call("AddMonths", "2026-03-31T09:00", -1) == "2026-02-28T09:00:00"

    def test_calendar_functions_read_the_date_half(self):
        # These answer about days and periods, so the clock plays no part.
        assert self.call("Weekday", "2026-12-20T23:59", "short") == "Sun"
        assert self.call("Weekday", "2026-12-20T00:01", "number") == 7
        assert self.call("DaysBetween", "2026-12-20T23:00", "2026-12-21T01:00") == 1
        assert self.call("MonthsBetween", "2026-01-31T23:00", "2026-02-01T01:00") == 1
        assert self.call("RelativeDate", "2026-12-21T15:56", "2026-12-20T08:00") == "tomorrow"
        assert self.call("StartOf", "2026-12-20T15:56", "month") == "2026-12-01"
        assert self.call("StartOf", "2026-12-20T15:56", "year") == "2026-01-01"

    def test_a_datetime_built_by_arithmetic_formats_its_time(self):
        # The composition the repro used: the clock has to survive the round trip.
        src = """root = Col([a, b])
a = Text(@FormatDate(@AddDays("2026-12-20T15:56", 1), "time"))
b = Text(@FormatDate(@AddMonths("2026-12-20T15:56", 1), "datetime"))"""
        rows = [row for row in plain(genui.render(src, 40)).splitlines() if row]
        assert rows == ["3:56 PM", "Jan 20, 2027 3:56 PM"]


class TestMouse:
    def test_parse_mouse_event(self):
        assert mouse.parse_mouse_event("mouse:wheelup:10:5") == ("wheelup", 4, 9)
        assert mouse.parse_mouse_event("mouse:left:1:1") == ("left", 0, 0)
        assert mouse.parse_mouse_event("tab") is None
        assert mouse.parse_mouse_event("mouse:left:x:y") is None

    def test_parse_mouse_event_handles_modifiers_click_chain_and_hover(self):
        assert mouse.parse_mouse_event("mouse:shift+double-left:10:5") == ("left", 4, 9)
        assert mouse.parse_mouse_event("mouse:ctrl+triple-right:10:5") == ("right", 4, 9)
        assert mouse.parse_mouse_event("mouse:hover:10:5") == ("hover", 4, 9)

    def test_hover_action_tracks_the_hovered_widget(self):
        ui = genui.GenUI(SAVINGS)
        ui.render(60, interactive=True)
        slider = ui.focusables[0]
        assert ui.handle_mouse("hover", slider.rect_row, slider.rect_col + 2) is True
        assert ui.handle_mouse("hover", slider.rect_row, slider.rect_col + 2) is False
        assert ui.handle_mouse("hover", 0, 0) is True

    def test_slider_click_and_drag_by_column(self):
        ui = genui.GenUI(SAVINGS)
        ui.render(60, interactive=True)
        slider = ui.focusables[0]
        assert slider.kind == "slider"
        start, width = slider.track
        row = slider.rect_row + slider.rect_height - 1  # the track row
        assert ui.handle_mouse("left", row, start) is True
        assert ui.state["years"] == 1
        assert ui.handle_mouse("move", row, start + width - 1) is True
        assert ui.state["years"] == 50
        assert ui.handle_mouse("release", row, start) is False
        # a later move (not dragging) only hovers
        ui.handle_mouse("left", row, start)
        assert ui.state["years"] == 1

    def test_segmented_radio_checkbox_and_button_clicks(self):
        src = """root = Col([seg, radio, check, ask])
$view = "Week"
$pick = "a"
$done = false
seg = SegmentedControl($view, ["Day", "Week", "Month"])
radio = RadioGroup($pick, [{value: "a", label: "Alpha"}, {value: "b", label: "Beta"}], "Pick")
check = Checkbox($done, "Ship it")
ask = Button("Tell me more")"""
        ui = genui.GenUI(src)
        ui.render(50, interactive=True)
        seg, radio, check, _ask = ui.focusables
        col_start, _col_end, _value = seg.segments[2]
        assert ui.handle_mouse("left", seg.rect_row, col_start) is True
        assert ui.state["view"] == "Month"
        beta_row = radio.option_rows[1][0]
        assert ui.handle_mouse("left", beta_row, radio.rect_col + 1) is True
        assert ui.state["pick"] == "b"
        assert ui.handle_mouse("left", check.rect_row, check.rect_col) is True
        assert ui.state["done"] is True
        ask = ui.focusables[3]
        assert ui.handle_mouse("left", ask.rect_row, ask.rect_col + 2) is True
        assert ui.drain_actions()[0]["text"] == "Tell me more"

    def test_hover_and_wheel(self):
        ui = genui.GenUI(SAVINGS)
        ui.render(60, interactive=True)
        slider = ui.focusables[0]
        row = slider.rect_row
        assert ui.handle_mouse("move", row, slider.rect_col + 2) is True
        assert ui.handle_mouse("move", row, slider.rect_col + 2) is False
        assert ui.handle_mouse("wheelup", row, slider.rect_col + 2) is True
        assert ui.state["years"] == 31
        assert ui.handle_mouse("wheeldown", row, slider.rect_col + 2) is True
        assert ui.state["years"] == 30
        assert ui.handle_mouse("left", 0, 0) is False  # the card border: no widget

    def test_render_cache_reuses_rows_until_state_changes(self):
        # @Random makes every fresh evaluation (almost surely) differ, so
        # identical rows prove the cache served the second render; a state
        # change must miss the cache and re-render.
        ui = genui.GenUI('root = Text(@Random(0, 1000000, true) + "")')
        assert ui.render(40) == ui.render(40)
        other = genui.GenUI('root = Text($n + "")\n$n = 1')
        assert "1" in plain(other.render(40))
        other.state["n"] = 2
        assert "2" in plain(other.render(40))

    def test_unrelated_definition_is_not_re_evaluated(self, monkeypatch):
        calls: list = []
        original = genui_functions._FUNCTIONS["Sum"]
        monkeypatch.setitem(
            genui_functions._FUNCTIONS, "Sum", lambda args: (calls.append(1), original(args))[1]
        )
        src = """root = Col([x, y])
$x = 1
$y = 1
x = Text("x " + @Sum([$x, 1]))
y = Text("y " + @Sum([$y, 1]))"""
        ui = genui.GenUI(src)
        ui.render(40)
        assert len(calls) == 2
        ui.state["y"] = 5
        rows = ui.render(40)
        # Only y reads $y, so x's value is served from the memo.
        assert len(calls) == 3
        assert "y 6" in plain(rows)

    def test_checkbox_label_survives_a_row(self):
        src = """root = Row([Checkbox($done, "Show assumptions"), Spacer(), Badge("new", "info")])
$done = true"""
        text = plain(genui.render(src, 60))
        assert "[x] Show assumptions" in text

    def test_select_click_focuses_then_picks_expanded_option(self):
        src = """root = Select($choice, ["x", "y"], "Letter")
$choice = "x\""""
        ui = genui.GenUI(src)
        ui.render(40, interactive=True)
        select = ui.focusables[0]
        # first click focuses + cycles to y and reveals the options row
        assert ui.handle_mouse("left", select.rect_row, select.rect_col) is True
        assert ui.state["choice"] == "y"
        ui.render(40, interactive=True)
        select = ui.focusables[0]
        assert select.segments
        start, _end, _value = select.segments[0]
        options_row = select.rect_row + select.rect_height - 1
        assert ui.handle_mouse("left", options_row, start) is True
        assert ui.state["choice"] == "x"


class TestSegmentsAndPrompt:
    def test_extract_mixed_and_streaming(self):
        reply = 'Intro text\n\n```genui\nroot = Title("Hi")\n```\n\nDone.\n'
        segments = genui.extract_segments(reply)
        assert [s.kind for s in segments] == ["text", "genui", "text"]
        assert segments[1].text == 'root = Title("Hi")'
        assert segments[1].closed is True
        open_reply = 'Intro\n```genui\nroot = Title("Hi")\nbody = Text("x'
        segments = genui.extract_segments(open_reply)
        assert segments[-1].kind == "genui"
        assert segments[-1].closed is False

    def test_streaming_closing_fence_is_not_program_text(self):
        # The closing fence arrives one backtick at a time; a partial fence
        # must not slip into the program, or the text would shrink when the
        # fence completes and the host would reset the whole UI.
        head = 'Intro\n```genui\nroot = Title("Hi")\n'
        for tail, closed in (("`", False), ("``", False), ("```", True)):
            segments = genui.extract_segments(head + tail)
            assert segments[-1].kind == "genui"
            assert segments[-1].text == 'root = Title("Hi")', tail
            assert segments[-1].closed is closed, tail

    def test_plain_code_fence_stays_text(self):
        segments = genui.extract_segments("```python\nx = 1\n```")
        assert segments == [genui.Segment("text", "```python\nx = 1\n```")]

    def test_system_prompt_advertises_supported_catalog(self):
        prompt = genui.system_prompt()
        assert "root" in prompt and "Slider(" in prompt and "Table(" in prompt
        assert "HtmlView" not in prompt and "SearchImage" not in prompt
        assert "80" in prompt
        fence = genui.fence_prompt()
        # Fence mode must carry the catalog itself: the model only sees this.
        assert "Slider(" in fence and "@ToAssistant" in fence and "```genui" in fence

    def test_prompt_file_matches_system_prompt(self):
        # docs/genui-prompt.md is the copy-paste prompt for other projects;
        # everything below its COPY marker must be system_prompt() verbatim.
        path = Path(__file__).resolve().parents[1] / "docs" / "genui-prompt.md"
        below = path.read_text().split("<!-- COPY BELOW THIS LINE -->\n", 1)[1]
        assert below == genui.system_prompt()

    def test_lazy_public_api(self):
        assert term.genui.render('root = Title("Hi")', 20)
        assert term.genui.GenUI('root = Title("Hi")').is_complete


class TestNewLanguageFeatures:
    def test_multiline_expression_and_named_arguments(self):
        src = """root = Card([
  Title("Hello"),
  Col([
    Slider(value: $n, min: 1, max: 10, label: "Count"),
    Text("n is " + $n)
  ], 1)
])
$n = 3"""
        ui = genui.GenUI(src)
        text = plain(ui.render(50, interactive=True))
        assert "Hello" in text
        assert "Count" in text and "n is 3" in text
        assert ui.focusables[0].kind == "slider"
        ui.handle_key("right")
        assert ui.state["n"] == 4

    def test_named_function_arguments(self):
        src = 'root = Text(@Format(value: 1234567, style: "compact", decimals: 1))'
        assert "1.2M" in plain(genui.render(src, 40))


class TestChartUpgrades:
    def test_stacked_bars_and_legend(self):
        src = """root = Chart("bar", data, "month", ["a", "b"], "number", true)
data = [{month: "Jan", a: 10, b: 20}, {month: "Feb", a: 5, b: 15}]"""
        text = plain(genui.render(src, 60))
        assert "Jan" in text and "30" in text
        assert "a" in text and "b" in text  # legend

    def test_line_chart_height(self):
        src = """root = Chart("area", data, "x", ["v"], "number", false, 6)
data = [{x: 1, v: 1}, {x: 2, v: 9}, {x: 3, v: 4}]"""
        rows = genui.render(src, 50)
        assert len(rows) >= 6
        assert "9" in plain(rows) and "1" in plain(rows)

    def test_column_chart(self):
        src = 'root = Chart("column", [{x: "A", v: 4}], "x", ["v"])'
        assert "A" in plain(genui.render(src, 40))


class TestNewFunctions:
    def test_format_styles_bytes_ordinal_currency(self):
        src = """root = Col([
  Text(@Format(1536, "bytes", 1)),
  Text(@Format(3, "ordinal") + " " + @Format(11, "ordinal") + " " + @Format(22, "ordinal")),
  Text(@Format(100, "currency", 0, "INR"))
])"""
        text = plain(genui.render(src, 50))
        assert "1.5 KB" in text
        assert "3rd 11th 22nd" in text
        assert "\u20b9100" in text

    def test_row_aggregates_and_sortby(self):
        src = """root = Col([
  Text(@SumBy(rows, "n") + " " + @AvgBy(rows, "n") + " " + @CountBy(rows, "n")),
  Text(@MaxBy(rows, "n") + " " + @MinBy(rows, "n")),
  Text(@Join(@Each(@SortBy(rows, "n", "desc"), "r", r.k), ","))
])
rows = [{k: "a", n: 2}, {k: "b", n: 9}, {k: "c", n: 4}]"""
        text = plain(genui.render(src, 50))
        assert "15 5.0 3" in text or "15 5 3" in text
        assert "9 2" in text
        assert "b,c,a" in text

    def test_text_math_and_date_helpers(self):
        src = """root = Col([
  Text(@Truncate("abcdefgh", 5, "..")),
  Text(@StartsWith("hello", "he") + " " + @EndsWith("hello", "lo")),
  Text(@Median([1, 5, 3]) + " " + @Round(@Log(8, 2)) + " " + @Round(@Exp(0))),
  Text(@RelativeDate(@Today()) + " " + @Weekday("2026-10-12", "short")),
  Text(@Histogram([1, 2, 2, 9], 2, 0, 10)[0].label)
])"""
        text = plain(genui.render(src, 60))
        assert "abc.." in text
        assert "true true" in text
        assert "3 3 1" in text
        assert "today Mon" in text
        assert "0\u20135" in text

    def test_histogram_percent(self):
        src = (
            "root = Text(@Join(@Each(@Histogram([1, 1, 1, 9], 2, 0, 10, "
            '"percent"), "b", b.value + ""), ","))'
        )
        text = plain(genui.render(src, 50))
        assert "75" in text and "25" in text


class TestNewComponents:
    def test_progress_bar_stat_gauge_callout(self):
        src = """root = Col([
  ProgressBar(37, 100, "Build", true, "chart2"),
  Stat("Revenue", "$43,219", 12.5, "vs last year"),
  Gauge(72, 100, "CPU", "%"),
  Callout("warning", "Careful", Text("Check the numbers")),
  Callout("success", "Done", Text("All good"))
])"""
        text = plain(genui.render(src, 60))
        assert "Build" in text and "37%" in text
        assert "Revenue" in text and "$43,219" in text and "12.5%" in text
        assert "CPU" in text and "72%" in text
        assert "Careful" in text and "Check the numbers" in text
        assert "Done" in text

    def test_diff_log_tree_heatmap(self):
        src = """root = Col([
  Diff("a\\nb", "a\\nc", "old", "new"),
  Log([{text: "ok", level: "success"}, {text: "bad", level: "error"}]),
  Tree([TreeItem("src", ["a.py"]), "README.md"]),
  Heatmap(["r1", "r2"], ["c1", "c2"], [[1, 5], [3, 9]])
])"""
        text = plain(genui.render(src, 60))
        # The diff comes from ctx.term.diff: a ruled-ish label row, then the
        # gutter's own marker column rather than difflib's raw "-b" line.
        assert "± old → new" in text
        assert "│- b" in text and "│+ c" in text and "│  a" in text
        assert "ok" in text and "bad" in text
        assert "\u2514\u2500 README.md" in text
        assert "r1" in text and "c2" in text

    def test_multiselect_keyboard_and_mouse(self):
        src = """root = Col([
  MultiSelect($pick, ["A", "B", "C"], "Pick some"),
  Text("got " + @Join($pick, ","))
])
$pick = []"""
        ui = genui.GenUI(src)
        text = plain(ui.render(50, interactive=True))
        assert "Pick some" in text and "[ ] A" in text
        ui.handle_key("enter")
        assert ui.state["pick"] == ["A"]
        ui.handle_key("down")
        ui.handle_key("enter")
        assert ui.state["pick"] == ["A", "B"]
        assert "got A,B" in plain(ui.render(50))
        widget = ui.focusables[0]
        row_start, _row_end, _val = widget.option_rows[0]
        assert ui.handle_mouse("left", row_start, widget.rect_col + 1) is True
        assert ui.state["pick"] == ["B"]

    def test_toggle_stepper_rating_keys_and_mouse(self):
        src = """root = Col([
  Toggle($on, "Dark mode"),
  NumberStepper($qty, 1, 5, 1, "Qty"),
  Rating($stars, 5, "Score")
])
$on = false
$qty = 2
$stars = 3"""
        ui = genui.GenUI(src)
        text = plain(ui.render(50, interactive=True))
        assert "Dark mode" in text and "Qty" in text and "3/5" in text
        ui.focus_index = 0
        ui.handle_key("enter")
        assert ui.state["on"] is True
        ui.focus_index = 1
        ui.handle_key("right")
        assert ui.state["qty"] == 3
        widget = ui.focusables[1]
        plus_start, _plus_end, _delta = widget.segments[1]
        assert ui.handle_mouse("left", widget.segment_row, plus_start + 1) is True
        assert ui.state["qty"] == 4
        ui.focus_index = 2
        ui.handle_key("right")
        assert ui.state["stars"] == 4
        rating = ui.focusables[2]
        star_start, _end, _value = rating.segments[1]
        assert ui.handle_mouse("left", rating.segment_row, star_start) is True
        assert ui.state["stars"] == 2

    def test_tabs_switch_content(self):
        src = """root = Tabs($tab, [
  {label: "Plan", value: "plan", content: Text("the plan")},
  {label: "Cost", value: "cost", content: Text("the cost")}
])
$tab = "plan\""""
        ui = genui.GenUI(src)
        text = plain(ui.render(50, interactive=True))
        assert "[Plan]" in text and "the plan" in text and "the cost" not in text
        ui.handle_key("right")
        text = plain(ui.render(50))
        assert "the cost" in text and "the plan" not in text

    def test_accordion_toggles_children(self):
        src = """root = Accordion($open, "Details", [Text("hidden body")])
$open = false"""
        ui = genui.GenUI(src)
        text = plain(ui.render(50, interactive=True))
        assert "Details" in text and "hidden body" not in text
        ui.handle_key("enter")
        assert ui.state["open"] is True
        assert "hidden body" in plain(ui.render(50))

    def test_copy_button_and_form_submit(self):
        src = """root = Col([
  CopyButton("hello", "Copy greeting"),
  Form([Checkbox($ok, "I agree")], @ToAssistant("submitted"), "Send")
])
$ok = false"""
        ui = genui.GenUI(src)
        ui.render(50, interactive=True)
        copy_idx = next(i for i, f in enumerate(ui.focusables) if f.label == "Copy greeting")
        ui.focus_index = copy_idx
        ui.handle_key("enter")
        actions = ui.drain_actions()
        assert actions[0]["kind"] == "copy" and actions[0]["text"] == "hello"
        ui.focus_index = next(i for i, f in enumerate(ui.focusables) if f.label == "Send")
        ui.handle_key("enter")
        assert ui.drain_actions()[0]["text"] == "submitted"


class TestRuntimeUpgrades:
    def test_input_cursor_editing_and_paste(self):
        src = """root = Input($name, "Name")
$name = "world\""""
        ui = genui.GenUI(src)
        ui.render(40, interactive=True)
        ui.state["name"] = "world"
        ui._cursors["name"] = 0
        ui.handle_key("right")
        ui.handle_key("x")
        assert ui.state["name"] == "wxorld"
        ui.handle_key("home")
        ui.handle_key("delete")
        assert ui.state["name"] == "xorld"
        ui.handle_key("end")
        ui.handle_key("paste: there")
        assert ui.state["name"] == "xorld there"
        ui.handle_key("ctrl+u")
        assert ui.state["name"] == ""

    def test_textarea_newlines_and_line_movement(self):
        src = 'root = TextArea($body, "Body", "type here", 4)\n$body = "one\\ntwo"'
        ui = genui.GenUI(src)
        text = plain(ui.render(40, interactive=True))
        assert "one" in text and "two" in text
        ui._cursors["body"] = 3
        ui.handle_key("enter")
        assert ui.state["body"] == "one\n\ntwo"
        ui.handle_key("left")
        assert ui._cursors["body"] == 3
        ui.handle_key("down")
        assert ui._cursors["body"] == 4

    def test_new_actions_and_notice(self):
        src = """root = Col([
  Button("Reveal", @Reveal("src/a.py")),
  Button("Export", @Export("a,b", "out.csv")),
  Button("Prefill", @Prefill("draft")),
  Button("Ask", @Ask("question")),
  Button("Open", @OpenUrl("https://example.com"))
])"""
        ui = genui.GenUI(src)
        ui.render(50, interactive=True)
        expected = [
            ("reveal", "src/a.py", None),
            ("export", "a,b", "out.csv"),
            ("prefill", "draft", None),
            ("ask", "question", None),
            ("open_url", "https://example.com", None),
        ]
        for idx, (kind, text, context) in enumerate(expected):
            ui.focus_index = idx
            ui.handle_key("enter")
            actions = ui.drain_actions()
            assert actions == [{"kind": kind, "text": text, "context": context}]
            assert ui.notice
        assert "Opening https://example.com" in plain(ui.render(50))

    def test_undo_and_state_save_load(self):
        ui = genui.GenUI(SAVINGS)
        ui.render(60, interactive=True)
        assert ui.state["years"] == 30
        ui.handle_key("right")
        assert ui.state["years"] == 31
        saved = ui.save_state()
        ui.handle_key("right")
        assert ui.state["years"] == 32
        assert ui.undo() is True
        assert ui.state["years"] == 31
        assert ui.undo() is True
        assert ui.state["years"] == 30
        assert ui.undo() is False
        ui.load_state(saved)
        assert ui.state["years"] == 31
        assert "$45,380" in plain(ui.render(60))


class TestValidateAndCli:
    def test_validate_reports_problems_with_hints(self):
        problems = genui.validate(
            'root = Col([a, b])\n$bad = @Sum([1])\na = Wibble("x")\nb = Text(@Nope(1))'
        )
        messages = "\n".join(p["message"] for p in problems)
        assert "unknown component `Wibble`" in messages
        assert "unknown function `@Nope`" in messages
        assert "default must be a literal" in messages
        assert "missing `root`" in genui.validate("x = 1")[0]["message"]
        assert all("hint" in p for p in problems)

    def test_validate_clean_program(self):
        assert genui.validate(SAVINGS) == []

    def test_cli_check_and_render(self, tmp_path, capsys):
        from ctx.term.genui.__main__ import main

        good = tmp_path / "good.genui"
        good.write_text('root = Title("Hi")')
        assert main([str(good), "--cols", "30"]) == 0
        assert "Hi" in capsys.readouterr().out
        assert main([str(good), "--check"]) == 0
        assert capsys.readouterr().out.strip() == "ok"
        bad = tmp_path / "bad.genui"
        bad.write_text('root = Wibble("x")')
        assert main([str(bad), "--check"]) == 1
        err = capsys.readouterr().err
        assert "unknown component `Wibble`" in err and "hint:" in err


class TestExploratoryFixes:
    def test_radio_group_named_args_in_any_order(self):
        src = 'root = RadioGroup(label: "Pick", options: ["a", "b"], value: $v)\n$v = "a"'
        assert genui.validate(src) == []
        ui = genui.GenUI(src)
        text = plain(ui.render(40, interactive=True))
        assert "Pick" in text and "◉ a" in text
        ui.handle_key("right")
        assert ui.state["v"] == "b"

    def test_svg_primitives_are_known_to_validate(self):
        src = 'root = Svg([Rect(0, 0, 1, 1), Circle(1, 1, 2), Path("M0 0")], "0 0 10 10", "d")'
        assert genui.validate(src) == []
        assert "[drawing: d]" in plain(genui.render(src, 40))

    def test_line_comments_anywhere_outside_strings(self):
        src = """root = Col([ // start
  // first item
  Text("a"), // inline
  Text("https://example.com")
])
"""
        assert genui.validate(src) == []
        text = plain(genui.render(src, 50))
        assert "a" in text and "https://example.com" in text

    def test_validate_reports_new_problem_kinds(self):
        def messages(src):
            return "\n".join(p["message"] for p in genui.validate(src))

        assert "undefined reference `missing`" in messages("root = Text(missing)")
        assert "`$level` is used but never declared" in messages("root = Slider($level, 0, 10)")
        assert "unknown argument `colr`" in messages('root = Text("hi", colr: "red")')
        assert "defined more than once" in messages('a = Text("1")\na = Text("2")\nroot = a')

    def test_long_notice_is_clipped_to_width(self):
        src = 'root = Button("Open", @OpenUrl("https://example.com/very/long/path"))'
        ui = genui.GenUI(src)
        ui.render(20, interactive=True)
        ui.handle_key("enter")
        rows = ui.render(20)
        assert all(term.ansi.width(row) <= 20 for row in rows)
        assert "Opening" in plain(rows)

    def test_slider_default_step_is_readable(self):
        src = "root = Slider($n, 1, 5)\n$n = 1"
        ui = genui.GenUI(src)
        ui.render(40, interactive=True)
        ui.handle_key("right")
        assert ui.state["n"] == 2

    def test_slider_drag_is_one_undo_step(self):
        src = 'root = Col([Slider($n, 0, 100), Text("n " + $n)])\n$n = 0'
        ui = genui.GenUI(src)
        ui.render(60, interactive=True)
        slider = ui.focusables[0]
        row = slider.rect_row + slider.rect_height - 1
        start, width = slider.track
        ui.handle_mouse("left", row, start)
        for col in range(start + 2, start + width, 2):
            ui.handle_mouse("move", row, col)
        ui.handle_mouse("release", row, start)
        assert ui.state["n"] == 100
        assert len(ui._history) == 1
        assert ui.undo() is True
        assert ui.state["n"] == 0

    def test_textarea_window_follows_cursor(self):
        src = 'root = TextArea($t, "Body", "ph", 2)\n$t = "l1\\nl2\\nl3\\nl4"'
        ui = genui.GenUI(src)
        ui.render(30, interactive=True)
        ui._cursors["t"] = len("l1\nl2\nl3")
        text = plain(ui.render(30))
        assert "l3" in text and "l1" not in text

    def test_charts_clip_at_narrow_widths_and_ignore_negatives(self):
        cases = [
            'root = Chart("pie", [{x: "A", v: -1}, {x: "B", v: 2}], "x", ["v"])',
            'root = Chart("bar", [{x: "alpha", v: 10}, {x: "beta", v: 5}], "x", ["v"])',
            'root = Heatmap(["row one", "row two"], ["c1", "c2", "c3"], [[1, 2, 3], [4, 5, 6]])',
        ]
        for src in cases:
            for width in (10, 20, 40):
                rows = genui.render(src, width)
                assert all(term.ansi.width(row) <= width for row in rows), (src, width, rows)
        pie = plain(genui.render(cases[0], 40))
        assert "-100%" not in pie and "200%" not in pie
        assert "B" in pie

    def test_stacked_chart_with_negatives_falls_back_to_grouped(self):
        src = 'root = Chart("bar", [{x: "A", a: 5, b: -3}], "x", ["a", "b"], "number", true)'
        text = plain(genui.render(src, 40))
        assert "A · a" in text and "A · b" in text and "-" in text


class TestRenderDiagnostics:
    """A finished program that paints nothing says why instead of going blank."""

    def test_undefined_variable_paints_a_reason(self):
        rows = genui.render("root = Text($missing)", 40)
        assert len(rows) == 1
        assert plain(rows).startswith("⚠ genui: ")
        assert term.ansi.width(plain(rows)) <= 40

    def test_unknown_call_names_the_call(self):
        ui = genui.GenUI("root = Text(@NoSuch(1))")
        rows = ui.render(40)
        assert "unknown function: @NoSuch" in plain(rows)
        assert ui.last_errors == ["unknown function: @NoSuch"]

    def test_unknown_call_nested_in_concat_is_reported(self):
        # A call inside @Concat used to be dropped and the page painted on.
        for src in (
            'root = Text(@Concat(["a", @NoSuch(1)]))',
            'root = Text(@Concat(["a", @Concat(["b", @NoSuch(1)])]))',
        ):
            ui = genui.GenUI(src)
            text = plain(ui.render(40))
            assert text.startswith("⚠ genui: unknown function: @NoSuch"), src
            assert ui.last_errors == ["unknown function: @NoSuch"], src

    def test_a_nested_failure_matches_the_top_level_one(self):
        # In a slot that paints anyway (a Stat value), the nested call is as
        # empty as a top-level one, and the error is recorded either way.
        top = genui.GenUI('root = Col([Stat("x", @NoSuch(1))])')
        nested = genui.GenUI('root = Col([Stat("x", @Concat(["a", @NoSuch(1)]))])')
        assert plain(top.render(40)) == plain(nested.render(40))
        assert top.last_errors == nested.last_errors == ["unknown function: @NoSuch"]

    def test_an_undefined_value_still_joins_as_nothing(self):
        # Only a recorded error nulls a call; a plain null is empty text.
        ui = genui.GenUI('root = Text(@Concat([$missing, "x"]))')
        assert plain(ui.render(40)) == "x"
        assert ui.last_errors == []

    def test_parse_error_is_reported(self):
        ui = genui.GenUI("root = ((")
        assert plain(ui.render(40)).startswith("⚠ genui: line 1:")
        assert ui.last_errors == ["line 1: unexpected end of statement"]

    def test_division_by_zero_and_cycles_are_not_blank(self):
        for src in ("root = Text(1/0)", "root = a\na = b\nb = a"):
            text = plain(genui.render(src, 40))
            assert text.startswith("⚠ genui:"), (src, text)

    def test_streaming_stays_blank_until_definitions_arrive(self):
        ui = genui.GenUI("root = Col([title, body])")
        assert ui.render(40, streaming=True) == []
        ui.feed('\ntitle = Text("a")\nbody = Text("b")\n')
        assert "a" in plain(ui.render(40))
        assert ui.last_errors == []

    def test_empty_program_stays_blank(self):
        assert genui.render("", 40) == []
        assert genui.render("   \n", 40) == []

    def test_long_reason_is_clipped_to_width(self):
        rows = genui.GenUI('root = Text("a" "unterminated').render(12)
        assert rows and all(term.ansi.width(r) <= 12 for r in rows)
        assert "…" in plain(rows)

    def test_a_painted_page_is_never_prefixed_with_a_warning(self):
        ui = genui.GenUI('root = Text("hi")')
        assert ui.render(40) == ["hi"]
        assert ui.last_errors == []


_ODD = ("\x1b[2J", "\x1b]0;pwn\x07", "\x1b]0;pwn\x1b\\", "\x07", "\x00", "\r")
_RENDERER_ESC = __import__("re").compile(r"\x1b\[[0-9;:]*m|\x1b\]8;;[^\x1b\x07]*(?:\x07|\x1b\\)")


def foreign_escapes(rows):
    """Every escape the renderer would not emit, plus stray control chars."""
    text = "".join(rows)
    bad = []
    index = text.find("\x1b")
    while index != -1:
        match = _RENDERER_ESC.match(text, index)
        if match is None:
            bad.append(text[index : index + 24].encode("unicode_escape").decode())
            index = text.find("\x1b", index + 1)
            continue
        index = text.find("\x1b", match.end())
    for ch in ("\x07", "\x00", "\r"):
        if ch in text:
            bad.append(ch.encode("unicode_escape").decode())
    return bad


class TestStepsWizard:
    """``Steps`` is the multi-step flow: one tracked number, one visible step."""

    WIZARD = """root = Col([head, wizard])
$step = 1
head = Text("Step " + $step, "sm")
wizard = Steps($step, [
  Step("One", [Text("first body")], "first hint"),
  Step("Two", [Text("second body")], "second hint"),
  Step("Three", [Text("third body")] , "third hint")
])"""

    def test_only_the_current_step_paints_its_children(self):
        text = plain(genui.render(self.WIZARD, 60))
        assert "Step 1 of 3" in text
        assert "first body" in text
        assert "second body" not in text and "third body" not in text
        # Every title and hint is listed, so the flow reads as a checklist.
        for title in ("One", "Two", "Three"):
            assert title in text
        assert "second hint" in text

    def test_marks_done_current_and_upcoming(self):
        source = self.WIZARD.replace("$step = 1", "$step = 2")
        text = plain(genui.render(source, 60))
        assert "Step 2 of 3" in text
        assert "\u25cf 1. One" in text  # done
        assert "\u25b8 2. Two" in text  # current
        assert "\u25cb 3. Three" in text  # upcoming
        assert "second body" in text and "first body" not in text

    def test_a_step_binding_drives_the_wizard(self):
        src = """root = Col([wizard, next])
$step = 1
wizard = Steps($step, [Step("A", [Text("a")]), Step("B", [Text("b")])])
next = Button("Next", @Set($step, @Clamp($step + 1, 1, 2)))"""
        ui = genui.GenUI(source=src)
        ui.render(50, interactive=True)
        ui.activate()
        text = plain(ui.render(50, interactive=True))
        assert "Step 2 of 2" in text and "b" in text

    def test_step_children_can_hold_widgets(self):
        src = 'root = Steps($step, [Step("A", [Input($name, "Name")])])\n'
        src += '$step = 1\n$name = ""'
        ui = genui.GenUI(source=src)
        rows = ui.render(40, interactive=True)
        assert any(f.binding == "name" for f in ui.focusables)
        assert "Name" in plain(rows)

    def test_validate_rejects_a_non_binding(self):
        problems = genui.validate('root = Steps(1, [Step("A")])')
        assert any("Steps" in p["message"] and "$variable" in p["message"] for p in problems)

    def test_action_with_named_steps_validates(self):
        # ``Action([...])`` is renderer-supported but not in the catalog, so a
        # multi-step button must not be reported as an unknown component.
        src = 'root = Button("Go", Action([@Set($a, 1), @Fetch("x", $a)]))\n$a = 0'
        assert genui.validate(src) == []


class TestFetch:
    """``@Fetch`` asks the host; ``Query`` shows loading, data and failure."""

    PROGRAM = (
        "root = Col([q, load])\n$rows = []\n$loaded = false\n"
        'q = Query("commits", Text("loading\u2026"), '
        '$loaded ? Table(["n"], @Each($rows, "r", [r.n])) : Text("idle"))\n'
        'load = Button("Load", Action([@Set($loaded, true), @Fetch("commits", $rows)]))'
    )

    def _ui(self):
        ui = genui.GenUI(source=self.PROGRAM)
        ui.render(50, interactive=True)
        return ui

    def test_query_shows_the_fallback_before_any_fetch(self):
        text = plain(self._ui().render(50))
        assert "idle" in text

    def test_activate_queues_a_fetch_and_paints_loading(self):
        ui = self._ui()
        ui.activate()
        actions = ui.drain_actions()
        fetch = next(a for a in actions if a["kind"] == "fetch")
        assert fetch["text"] == "commits"
        assert fetch["context"] == {"into": "rows"}
        assert ui.fetch_pending == {"commits": "rows"}
        assert "loading\u2026" in plain(ui.render(50))

    def test_resolve_writes_the_value_into_the_binding(self):
        ui = self._ui()
        ui.activate()
        ui.drain_actions()
        ui.resolve_fetch("commits", [{"n": 7}, {"n": 8}])
        text = plain(ui.render(50))
        assert "7" in text and "8" in text and "loading\u2026" not in text
        assert ui.fetch_pending == {}

    def test_failure_is_visible_on_the_query(self):
        ui = self._ui()
        ui.activate()
        ui.drain_actions()
        ui.fail_fetch("commits", "network down")
        text = plain(ui.render(50))
        assert "network down" in text
        assert ui.fetch_pending == {}

    def test_a_second_fetch_while_pending_is_dropped(self):
        ui = self._ui()
        ui.activate()
        ui.drain_actions()
        ui.activate()
        assert [a for a in ui.drain_actions() if a["kind"] == "fetch"] == []

    def test_no_action_is_drained_without_a_press(self):
        assert self._ui().drain_actions() == []

    def test_fetch_with_no_target_just_requests(self):
        src = 'root = Button("Ping", @Fetch("health"))'
        ui = genui.GenUI(source=src)
        ui.render(40, interactive=True)
        ui.activate()
        fetch = next(a for a in ui.drain_actions() if a["kind"] == "fetch")
        assert fetch["context"] == {"into": None}
        ui.resolve_fetch("health", "ok")
        assert ui.fetch_pending == {}


class TestEscapeSafety:
    """Widget text is model output: it must not carry terminal control."""

    def test_text_widgets_cannot_inject_control(self):
        programs = (
            'root = Text("{seq}")',
            'root = Title("{seq}")',
            'root = Caption("{seq}")',
            'root = Label("{seq}")',
            'root = Quote("{seq}")',
            'root = List(["{seq}"])',
            'root = Markdown("a{seq}b")',
        )
        for seq in _ODD:
            for template in programs:
                rows = genui.render(template.format(seq=seq), 40)
                assert foreign_escapes(rows) == [], (seq, template)

    def test_link_text_and_target_cannot_inject_control(self):
        for seq in _ODD:
            rows = genui.render(f'root = Link("t", "https://x/ {seq}")', 40)
            assert foreign_escapes(rows) == [], seq

    def test_a_legitimate_tab_survives(self):
        rows = genui.render('root = Text("a\tb")', 40)
        assert rows == ["a\tb"]

    def test_styling_survives_sanitizing(self):
        rows = genui.render('root = Text("hi", "lg", "info")', 40)
        assert "\x1b[" in "".join(rows)
