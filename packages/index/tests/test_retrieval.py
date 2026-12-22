"""Retrieval modes: a budget that holds, a focus filter, and source windows."""

from __future__ import annotations

import textwrap

import pytest
from ctxindex import estimate_tokens, index_source
from ctxindex.cli import main
from ctxindex.retrieve import (
    at_view,
    budget_view,
    focus_view,
    item_at,
    matcher,
    rank,
    rows,
    window_view,
)

SOURCE = textwrap.dedent(
    """\
    import os


    class Server:
        \"\"\"A server.\"\"\"

        def __init__(self, port: int) -> None:
            self.port = port

        async def handle(self, request):
            if request.method == "GET":
                return await self._read(request)
            return None

        def _read(self, request):
            def inner():
                return 1

            return inner


    class Cache:
        def get(self, key):
            return None

        def _evict(self):
            return None


    def main(argv):
        return Server(8080)


    def _secret_helper(n):
        return n
    """
)


def skeleton():
    return index_source(SOURCE, "server.py")


def test_rows_carry_depth_and_ancestors():
    found = {(row.item.name, row.depth) for row in rows(skeleton())}
    assert ("Server", 0) in found
    assert ("handle", 1) in found
    assert ("inner", 2) in found
    nested = next(row for row in rows(skeleton()) if row.item.name == "inner")
    assert [item.name for item in nested.ancestors] == ["Server", "_read"]


def test_rank_puts_types_then_public_functions_then_methods():
    by_name = {row.item.name: rank(row) for row in rows(skeleton())}
    assert by_name["Server"] < by_name["main"] < by_name["handle"] < by_name["inner"]
    assert by_name["_secret_helper"] < by_name["handle"]


def test_budget_is_never_exceeded():
    skel = skeleton()
    for budget in [*range(1, 400, 7), 1, 2, 3, 5, 10, 40]:
        text = budget_view(skel, budget)
        assert estimate_tokens(text + "\n") <= budget, (budget, text)


def test_tiny_budget_stays_under_one_line():
    skel = skeleton()
    assert estimate_tokens(budget_view(skel, 1) + "\n") <= 1
    assert estimate_tokens(budget_view(skel, 6) + "\n") <= 6


def test_budget_orders_by_value_and_reports_the_remainder():
    text = budget_view(skeleton(), 40)
    body = text.splitlines()[1:]
    assert body[0] == "  c 4-19 Server"
    assert body[1] == "  c 22-27 Cache"
    assert body[2].startswith("  f 30-31 main")
    assert body[-1].startswith("… +6 items (") and body[-1].endswith(
        "— narrow with --focus or raise --budget"
    )


def test_budget_footer_counts_the_items_left_out():
    skel = skeleton()
    total = skel.count()
    text = budget_view(skel, 40)
    shown = [line for line in text.splitlines()[1:] if not line.startswith("…")]
    left = int(text.splitlines()[-1].split()[1].lstrip("+"))
    assert shown and left == total - len(shown)


def test_focus_keeps_ancestors_and_the_span():
    text = focus_view(skeleton(), "handle")
    lines = text.splitlines()
    assert any(line.startswith("  c 4-19 Server") for line in lines)
    assert any(line.startswith("    fa 10-13 handle") for line in lines)
    assert lines[2].startswith("    fa 10-13 handle")
    assert "inner" not in text
    assert lines[-1] == "focus 'handle': 1 of 10 items"


def test_focus_is_case_insensitive_and_takes_regex():
    assert "_read" in focus_view(skeleton(), "READ")
    assert "_read" in focus_view(skeleton(), r"_re.d$")
    assert "main" in focus_view(skeleton(), "mai|secr")


def test_focus_falls_back_to_a_literal_pattern():
    pattern = matcher("handle(")
    assert pattern.search("async def handle(self, request)")
    text = focus_view(skeleton(), "Cache.get")
    assert "no items match" in text


def test_focus_reports_no_match():
    assert "no items match 'zzz'" in focus_view(skeleton(), "zzz")


def test_budget_with_focus_is_a_small_targeted_index():
    text = budget_view(skeleton(), 400, pattern="handle")
    assert "10-13 handle" in text
    assert estimate_tokens(text + "\n") <= 400
    assert "inner" not in text


def test_budget_with_focus_says_raise_budget_not_narrow():
    text = budget_view(index_source(SOURCE, "server.py"), 60, pattern=".")
    assert "raise --budget" in text
    assert "narrow with --focus" not in text


def test_item_at_resolves_the_innermost_item():
    skel = skeleton()
    row_12, row_16, row_4 = item_at(skel, 12), item_at(skel, 16), item_at(skel, 4)
    assert row_12 is not None and row_12.item.name == "handle"
    assert row_16 is not None and row_16.item.name == "inner"
    assert row_4 is not None and row_4.item.name == "Server"
    assert item_at(skel, 20) is None
    assert item_at(skel, 1) is None


def test_at_view_prints_the_body_with_the_item_title():
    text = at_view(SOURCE, skeleton(), 12)
    assert text is not None
    lines = text.splitlines()
    assert lines[0] == "server.py · 36 lines"
    assert lines[1] == "def handle @ L10-13"
    assert lines[2] == "  10      async def handle(self, request):"
    assert '  11          if request.method == "GET":' in text


def test_at_view_windows_around_a_line_deep_in_a_big_item():
    text = at_view(SOURCE, skeleton(), 18, limit=3)
    assert text is not None
    lines = text.splitlines()
    assert lines[1] == "def _read @ L15-19 · showing L17-19 of 5 lines"
    assert lines[2].startswith("  17 ")


def test_window_view_numbers_lines_to_the_right_width():
    text = window_view(SOURCE, skeleton(), 4, 6)
    lines = text.splitlines()
    assert lines[0] == "server.py · 36 lines"
    assert lines[1] == "   4  class Server:"
    assert lines[2] == '   5      """A server."""'


def test_cli_budget_never_exceeds(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    for budget in (1, 5, 20, 60, 200):
        assert main([str(target), "--budget", str(budget)]) == 0
        out = capsys.readouterr().out
        assert estimate_tokens(out) <= budget, budget


def test_cli_focus_prints_only_matches(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    assert main([str(target), "--focus", "handle"]) == 0
    out = capsys.readouterr().out
    assert "10-13 handle" in out and "inner" not in out


def test_cli_at_and_window(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    assert main([str(target), "--at", "16"]) == 0
    assert "def inner @ L16-17" in capsys.readouterr().out
    assert main([str(target), "--window", "18-19"]) == 0
    assert "  19          return inner" in capsys.readouterr().out
    assert main([str(target), "--window", "4"]) == 0
    assert "   4  class Server:" in capsys.readouterr().out


def test_cli_focus_with_window_is_one_call(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    assert main([str(target), "--focus", "handle", "--window", "10-12"]) == 0
    out = capsys.readouterr().out
    assert "focus 'handle': 1 of 10 items" in out
    assert "  10      async def handle(self, request):" in out


def test_cli_reports_a_line_no_item_contains(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    assert main([str(target), "--at", "1"]) == 1
    assert "no item contains line 1" in capsys.readouterr().err


def test_cli_rejects_bad_ranges(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    assert main([str(target), "--window", "nope"]) == 2
    assert "--window wants START-END" in capsys.readouterr().err
    assert main([str(target), "--window", "20-10"]) == 2
    assert main([str(target), "--window", "1-2", "--at", "3"]) == 2
    assert main([str(target), "--budget", "0"]) == 2
    assert target.exists()


def test_cli_without_new_flags_is_byte_identical(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    assert main([str(target)]) == 0
    printed = capsys.readouterr().out
    plain = index_source(SOURCE, str(target)).render()
    assert printed == plain + "\n\n"


@pytest.mark.parametrize("flag", ["--budget", "--focus"])
def test_cli_views_fill_json_rows(tmp_path, capsys, flag):
    target = tmp_path / "mod.py"
    target.write_text(SOURCE)
    extra = ["200"] if flag == "--budget" else ["handle"]
    assert main([str(target), "--json", flag, *extra]) == 0
    row = __import__("json").loads(capsys.readouterr().out)[0]
    assert row["skeleton_tokens"] > 0
    assert "server.py" not in row["skeleton"]
