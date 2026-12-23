"""The transcript row and code panel for ``run_python``."""

from __future__ import annotations

from ctx.code.tui import blocks
from ctx.code.tui.app_helpers import _make_tool_status_block, _populate_tool_block_args
from ctx.term import ansi

PROGRAM = (
    "import re\n"
    "counts = {}\n"
    "for path in ['app.py', 'api.py']:\n"
    "    text = await read(path=path)\n"
    "    counts[path] = len(re.findall(r'^def ', text, re.M))\n"
    "counts\n"
)


def rows(block: blocks.Block, width: int = 88) -> list[str]:
    return [ansi.strip_ansi(row) for row in block.rows(width)]


def test_factory_picks_the_python_row_and_takes_its_arguments():
    block = _make_tool_status_block("run_python")
    assert isinstance(block, blocks.RunPythonToolStatus)
    _populate_tool_block_args(
        block, "run_python", {"code": PROGRAM, "commentary": "count defs per file"}
    )
    assert block.code == PROGRAM
    assert block.commentary == "count defs per file"


def test_row_reads_as_a_sentence_not_a_tool_name():
    block = blocks.RunPythonToolStatus(
        status="running", commentary="count defs per file", code=PROGRAM
    )
    assert rows(block) == ["● Running code count defs per file"]

    block.status, block.elapsed, block.chars = "ok", 0.42, 136
    line = rows(block)[0]
    assert line.startswith("● Ran code count defs per file · 136 chars")
    assert line.endswith("0.4s ✓")


def test_a_failed_run_keeps_the_failure_phrase_and_the_reason():
    block = blocks.RunPythonToolStatus(
        status="error",
        commentary="count defs",
        reason="line 2: match statements are not supported",
        elapsed=0.1,
    )
    line = rows(block)[0]
    assert line.startswith("● Couldn't run count defs")
    assert "match statements are not supported" in line


def test_the_program_prints_as_a_code_panel():
    block = blocks.CodeOutput(code=PROGRAM)
    out = rows(block, width=60)
    assert out[0].startswith("─ python ")
    assert any("text = await read(path=path)" in row for row in out)
    assert out[-1].startswith("──")


def test_a_long_program_folds_and_says_how_much_is_left():
    program = "\n".join(f"value_{index} = {index}" for index in range(35))
    out = rows(blocks.CodeOutput(code=program, show_lines=10), width=60)
    assert any("value_9 = 9" in row for row in out)
    assert not any("value_20 = 20" in row for row in out)
    assert out[-1].strip() == "… 25 more lines"


def test_the_panel_sits_under_its_row_inside_a_group():
    row = blocks.RunPythonToolStatus(status="ok", commentary="count defs", code=PROGRAM, chars=136)
    group = blocks.ToolGroup(calls=[row])
    group.details.append((row, blocks.CodeOutput(code=PROGRAM)))
    out = rows(group, width=70)
    assert out[0].startswith("● Ran code count defs")
    assert out[1].startswith("─ python ")


def test_an_empty_program_draws_no_panel():
    assert rows(blocks.CodeOutput(code="  \n\n")) == []


def test_the_row_carries_the_session_cell_and_live_name_count():
    block = blocks.RunPythonToolStatus(
        status="ok", commentary="count defs", code=PROGRAM, chars=73, cell=3, names=4, elapsed=1.2
    )
    line = rows(block)[0]
    assert "· c3" in line
    assert "4 names" in line
    assert line.endswith("1.2s ✓")


def test_a_single_live_name_is_not_pluralised():
    block = blocks.RunPythonToolStatus(status="ok", commentary="one", chars=4, cell=1, names=1)
    assert "1 name" in rows(block)[0]
    assert "1 names" not in rows(block)[0]
