"""``index``: skeletons, focus, at, budgets, directories, and the aliases models reach for."""

from __future__ import annotations

import asyncio
import textwrap

from ctx.code.tools import DEFAULT_TOOLS, get_tools
from ctx.code.tools.index import IndexParams, IndexTool
from ctxindex import estimate_tokens

SOURCE = textwrap.dedent(
    """\
    import os

    MAX_TOOL_CHARS = 30_000


    class Server:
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


    def main(argv):
        return Server(8080)
    """
)


def run(tool: IndexTool, **kwargs):
    return asyncio.run(tool.execute(IndexParams(**kwargs)))


def write(tmp_path, name: str = "server.py") -> str:
    path = tmp_path / name
    path.write_text(SOURCE)
    return str(path)


def test_index_is_in_the_catalog():
    assert "index" in DEFAULT_TOOLS
    [tool] = get_tools(["index"])
    assert tool.name == "index"
    assert tool.mutating is False and tool.parallel_safe is True


def test_file_skeleton_lists_items_with_spans(tmp_path):
    result = run(IndexTool(), path=write(tmp_path))
    assert result.success
    assert "c 6-19 Server" in result.result
    assert "fa 10-13 handle" in result.result
    assert "f 22-23 main" in result.result
    assert result.ui_summary is not None and "items" in result.ui_summary


def test_constants_are_items(tmp_path):
    result = run(IndexTool(), path=write(tmp_path))
    assert "v 3 MAX_TOOL_CHARS" in result.result


def test_focus_returns_only_the_match_and_its_parent(tmp_path):
    result = run(IndexTool(), path=write(tmp_path), focus="handle")
    assert result.success
    assert "handle" in result.result and "inner" not in result.result
    assert "Server" in result.result


def test_at_prints_the_body_of_the_item(tmp_path):
    result = run(IndexTool(), path=write(tmp_path), at=11)
    assert result.success
    assert "async def handle" in result.result
    assert " 11  " in result.result


def test_at_on_module_level_code_explains_itself(tmp_path):
    result = run(IndexTool(), path=write(tmp_path), at=1)
    assert not result.success
    assert "no definition contains line 1" in result.result


def test_at_past_the_end(tmp_path):
    result = run(IndexTool(), path=write(tmp_path), at=999)
    assert not result.success
    assert "past the end" in result.result


def test_budget_caps_the_view(tmp_path):
    result = run(IndexTool(), path=write(tmp_path), budget=200)
    assert result.success
    assert estimate_tokens(result.result) <= 200


def test_directory_overview_is_budgeted(tmp_path):
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text(SOURCE)
    result = run(IndexTool(), path=str(tmp_path), budget=400)
    assert result.success
    assert "files ·" in result.result.splitlines()[0] or "of 3 files" in result.result
    assert estimate_tokens(result.result) <= 400


def test_directory_focus_skips_files_that_do_not_match(tmp_path):
    (tmp_path / "a.py").write_text(SOURCE)
    (tmp_path / "b.py").write_text("def other():\n    return 2\n")
    result = run(IndexTool(), path=str(tmp_path), focus="handle")
    assert result.success
    assert "b.py" not in result.result


def test_directory_without_matches_fails_clearly(tmp_path):
    (tmp_path / "a.py").write_text(SOURCE)
    result = run(IndexTool(), path=str(tmp_path), focus="zzz_nothing")
    assert not result.success
    assert "matches" in result.result


def test_missing_path(tmp_path):
    result = run(IndexTool(), path=str(tmp_path / "nope.py"))
    assert not result.success
    assert "does not exist" in result.result


def test_aliases_models_actually_use(tmp_path):
    params = IndexParams.model_validate({"file_path": write(tmp_path), "query": "main"})
    assert params.path.endswith("server.py")
    assert params.focus == "main"
    params = IndexParams.model_validate({"file": "/tmp/x.py", "line": 12, "max_tokens": 800})
    assert params.path == "/tmp/x.py" and params.at == 12 and params.budget == 800


def test_outline_only_language_degrades_to_a_skeleton(tmp_path):
    target = tmp_path / "notes.md"
    target.write_text("# Title\n\ntext\n\n## Section\n\nmore\n")
    result = run(IndexTool(), path=str(target))
    assert result.success
    assert "Title" in result.result


def test_unreadable_language_is_reported_not_raised(tmp_path):
    target = tmp_path / "blob.unknownext"
    target.write_text("nothing here")
    result = run(IndexTool(), path=str(target))
    assert not result.success
    assert "no grammar for" in result.result


def test_format_call_is_short(tmp_path):
    tool = IndexTool()
    assert tool.format_call(IndexParams(path=str(tmp_path / "server.py"))).endswith("server.py")
    assert "~ handle" in tool.format_call(
        IndexParams(path=str(tmp_path / "server.py"), focus="handle")
    )
