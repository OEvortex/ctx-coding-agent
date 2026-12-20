"""Every text position writes text: no value reaches the screen as a repr.

``["a", "b"]`` painted on a terminal is Python syntax, not an answer, so a
value written into a text slot goes through ``values._str``: a list as its
items, a record as its ``key: value`` fields. These tests pin the three
positions that still leaked (``+``, ``Stat``, ``@Join``) and sweep the whole
function catalog so a new builtin cannot bring the repr back.
"""

import json

import ctx.term as term
from ctx.term import genui
from ctx.term.genui import functions as genui_functions

_NON_DET = {"Random", "Shuffle", "Pick", "Now", "Today", "RelativeDate"}

#: One call per builtin, as Python values: the same table feeds both the
#: painted program and the value the repr check compares against.
_SAMPLES: dict[str, list] = {
    "Abs": [-2],
    "AddDays": ["2026-10-09", 2],
    "AddMonths": ["2026-10-09", 2],
    "Allocate": [100, [1, 1]],
    "Append": [[1, 2], 3],
    "Avg": [[1, 2, 3]],
    "AvgBy": [[{"v": 1}, {"v": 2}], "v"],
    "Between": [[{"n": 3}, {"n": 1}], "n", 2, 4],
    "Bucket": [[{"d": "2026-01-05", "v": 1}], "d", "month", "v"],
    "Capitalize": ["hello world"],
    "Ceil": [2.1],
    "Change": [110, 100],
    "Chunk": [[1, 2, 3, 4], 2],
    "Clamp": [12, 0, 10],
    "Concat": ["a", 1, ["b"]],
    "Convert": [1, "km", "m"],
    "Count": [[1, 2, 3]],
    "CountBy": [[{"v": 1}, {"v": 2}], "v"],
    "Cumulative": [[{"v": 1}, {"v": 2}], "v"],
    "DaysBetween": ["2026-10-09", "2026-10-19"],
    "Default": [None, "fallback"],
    "Duration": [3725],
    "EndsWith": ["abc", "c"],
    "Exp": [1],
    "Filter": [[{"n": 3}, {"n": 1}], "n", ">", 2],
    "Find": [[{"n": 1}], "n", 1],
    "First": [[1, 2, 3]],
    "Flatten": [[[1, 2], [3]]],
    "Floor": [2.7],
    "Format": [1234.5, "currency", 0],
    "FormatDate": ["2026-10-09", "iso"],
    "GroupBy": [[{"k": "a", "v": 1}, {"k": "b", "v": 2}], "k", "v"],
    "Histogram": [[1, 2, 2, 3], 2],
    "Includes": [[1, 2], 2],
    "IndexOf": [[1, 2], 2],
    "Join": [["a", "b"], "-", ""],
    "Last": [[1, 2, 3]],
    "Lerp": [0, 10, 0.25],
    "Log": [8, 2],
    "Lower": ["AB"],
    "Max": [[1, 2, 3]],
    "MaxBy": [[{"v": 1}, {"v": 2}], "v"],
    "Median": [[1, 2, 3]],
    "Min": [[1, 2, 3]],
    "MinBy": [[{"v": 1}, {"v": 2}], "v"],
    "MixColor": ["#000000", "#ffffff", 0.5],
    "MonthsBetween": ["2026-01-09", "2026-10-19"],
    "MovingAvg": [[1, 2, 3], 2],
    "Now": [],
    "Pad": ["7", 3, "0"],
    "Payment": [1000, 0.05, 12],
    "Percent": [1, 4],
    "Pick": [[1, 2, 3]],
    "Pivot": [[{"r": "a", "c": "x", "v": 1}], "r", "c", "v"],
    "Plural": [2, "year"],
    "Pow": [2, 8],
    "Prepend": [[1, 2], 0],
    "Random": [1, 5, True],
    "Range": [0, 6],
    "RelativeDate": ["2026-10-09", "2026-10-10"],
    "Remove": [[{"n": 1}, {"n": 2}], "n", 1],
    "RemoveAt": [[1, 2], 0],
    "Replace": ["a-b", "-", "+"],
    "Reverse": [[1, 2]],
    "Round": [2.567, 2],
    "Shuffle": [[1, 2, 3]],
    "Slice": [[1, 2, 3], 1],
    "Sort": [[{"n": 3}, {"n": 1}], "n"],
    "SortBy": [[{"v": 1}, {"v": 2}], "v"],
    "Split": ["a,b", ","],
    "Sqrt": [9],
    "StartOf": ["2026-10-09", "month"],
    "StartsWith": ["abc", "a"],
    "Stats": [[1, 2, 3]],
    "Sum": [[1, 2, 3]],
    "SumBy": [[{"v": 1}, {"v": 2}], "v"],
    "Take": [[1, 2, 3], 2],
    "Today": [],
    "Toggle": [[1, 2], 3],
    "Top": [[{"n": 3}, {"n": 1}], "n", 1],
    "Trim": ["  x  "],
    "Truncate": ["abcdef", 3, ".."],
    "Unique": [[1, 1, 2]],
    "Update": [[{"n": 1}], "n", 1, "n", 2],
    "Upper": ["ab"],
    "Weekday": ["2026-10-09", "long"],
}

_REPR_CHARS = "'[]{}\""


def plain(rows):
    return term.ansi.strip_ansi("\n".join(rows))


def _call(name: str, args: list) -> str:
    return f"@{name}({', '.join(json.dumps(arg) for arg in args)})"


def _containers(value: object):
    if isinstance(value, list):
        yield value
        for item in value:
            yield from _containers(item)
    elif isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _containers(item)


def _text_positions(call: str) -> str:
    """One program painting ``call`` in every position that asks for text."""
    return (
        "root = Col([labelled, statted, added, joined])\n"
        f"labelled = Text({call})\n"
        f"statted = Stat({json.dumps('v')}, {call})\n"
        f"added = Text({json.dumps('x ')} + {call})\n"
        f"joined = Text(@Join([{call}], {json.dumps(' | ')}))\n"
    )


class TestTextPositions:
    def test_concat_operator_joins_a_list_operand(self):
        # "a " + @Split(...) used to paint ``a ['a', 'b']``.
        src = 'root = Text("a " + @Split("a,b", ","))'
        assert plain(genui.render(src, 40)) == "a a b"

    def test_stat_value_is_text_not_a_repr(self):
        # Stat paints its value with _str, so the list repr reached the screen.
        rows = genui.render('root = Stat("x", @Split("a,b", ","))', 40)
        assert plain(rows).splitlines() == ["x", "a b"]

    def test_join_over_chunk_groups_joins_each_group(self):
        # @Join used to stringify a nested list: ``[1, 2] | [3, 4]``.
        src = 'root = Text(@Join(@Chunk([1, 2, 3, 4], 2), " | "))'
        assert plain(genui.render(src, 40)) == "1 2 | 3 4"

    def test_a_record_writes_its_fields(self):
        src = 'root = Col([Text(@Stats([1, 2])), Stat("s", @Stats([1, 2]))])'
        text = plain(genui.render(src, 60))
        assert "count: 2, min: 1, max: 2" in text
        assert not set(text) & set("'{}[]")

    def test_a_null_and_an_empty_list_add_nothing(self):
        src = 'root = Col([Text("a" + @Take([], 1)), Text("b" + $none)], 0)\n$none = null'
        assert plain(genui.render(src, 40)).splitlines() == ["a", "b"]

    def test_the_table_covers_every_builtin(self):
        assert set(_SAMPLES) == set(genui_functions._FUNCTIONS)

    def test_every_sample_is_a_live_call(self):
        dead = [
            name
            for name, args in _SAMPLES.items()
            if name not in _NON_DET and genui_functions._FUNCTIONS[name](list(args)) is None
        ]
        assert dead == []

    def test_no_builtin_paints_a_repr_in_any_text_position(self):
        # The sweep: every builtin, in a Text, a Stat value, a ``+`` operand
        # and an @Join item. A container's repr must never reach the rows.
        for name, args in _SAMPLES.items():
            call = _call(name, args)
            text = plain(genui.render(_text_positions(call), 60))
            assert not set(text) & set(_REPR_CHARS), f"@{name} painted {text!r}"
            if name in _NON_DET:
                continue
            value = genui_functions._FUNCTIONS[name]([item for item in args])
            for container in _containers(value):
                assert repr(container) not in text, f"@{name} painted {container!r}"
