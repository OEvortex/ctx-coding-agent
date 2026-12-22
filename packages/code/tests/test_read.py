"""Read tool: numbered output, ranges, and path formatting."""

import pytest
from ctx.code.tools.read import PREVIEW_LINES, ReadParams, ReadTool, _strip_line_number


class TestStripLineNumber:
    def test_strips_gutter(self):
        assert _strip_line_number("     1\thello") == "hello"

    def test_no_tab_untouched(self):
        assert _strip_line_number("plain") == "plain"


class TestFormatCall:
    def test_plain_path(self, tmp_path):
        tool = ReadTool()
        assert tool.format_call(ReadParams(path=str(tmp_path / "a.py"))) == str(tmp_path / "a.py")

    def test_range_shows_bounds(self, tmp_path):
        tool = ReadTool()
        out = tool.format_call(ReadParams(path=str(tmp_path / "a.py"), start_line=5, end_line=14))
        assert ":5-14" in out


class TestAliases:
    #: Models trained on another editor reach for `file_path` and an
    #: `offset`/`limit` window; both name the same read.
    def test_file_path_becomes_path(self):
        assert ReadParams.model_validate({"file_path": "a.py"}).path == "a.py"

    def test_offset_and_limit_become_a_line_range(self):
        params = ReadParams.model_validate({"path": "a.py", "offset": 10, "limit": 5})
        assert (params.start_line, params.end_line) == (11, 15)

    def test_limit_without_offset_starts_at_the_top(self):
        params = ReadParams.model_validate({"path": "a.py", "limit": 20})
        assert (params.start_line, params.end_line) == (1, 20)

    def test_explicit_range_wins_over_the_window(self):
        params = ReadParams.model_validate(
            {"path": "a.py", "start_line": 3, "end_line": 4, "offset": 10, "limit": 5}
        )
        assert (params.start_line, params.end_line) == (3, 4)


class TestReadFile:
    @pytest.mark.asyncio
    async def test_numbers_lines(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("one\ntwo\nthree\n")
        tool = ReadTool()
        content = await tool.read_file(f, None, None)
        assert "     1\tone" in content
        assert "     3\tthree" in content

    @pytest.mark.asyncio
    async def test_start_and_end_lines(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("\n".join(f"l{i}" for i in range(20)) + "\n")
        tool = ReadTool()
        content = await tool.read_file(f, 5, 7)
        # Lines 5-7 (1-based): l4, l5, l6.
        assert "l3" not in content
        assert "     5\tl4" in content
        assert "     7\tl6" in content
        assert "l7" not in content

    @pytest.mark.asyncio
    async def test_end_line_without_start(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("\n".join(f"l{i}" for i in range(20)) + "\n")
        tool = ReadTool()
        content = await tool.read_file(f, None, 3)
        assert "     3\tl2" in content
        assert "l3" not in content

    @pytest.mark.asyncio
    async def test_long_line_truncated(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("x" * 3000 + "\n")
        tool = ReadTool()
        content = await tool.read_file(f, None, None)
        assert "truncated" in content


class TestExecute:
    @pytest.mark.asyncio
    async def test_missing_path(self, tmp_path):
        result = await ReadTool().execute(ReadParams(path=str(tmp_path / "nope")))
        assert not result.success

    @pytest.mark.asyncio
    async def test_reads_file(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("hello\n")
        result = await ReadTool().execute(ReadParams(path=str(f)))
        assert result.success
        assert "hello" in (result.result or "")
        ui = result.ui_data or {}
        assert ui["preview"] == "hello"

    @pytest.mark.asyncio
    async def test_paged_shows_all_as_preview(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("\n".join(f"l{i}" for i in range(PREVIEW_LINES + 5)) + "\n")
        result = await ReadTool().execute(ReadParams(path=str(f), start_line=1, end_line=50))
        assert result.success
        ui = result.ui_data or {}
        assert ui["paged"] is True

    @pytest.mark.asyncio
    async def test_inverted_range_is_an_error(self, tmp_path):
        f = tmp_path / "a.txt"
        f.write_text("hello\n")
        result = await ReadTool().execute(ReadParams(path=str(f), start_line=10, end_line=5))
        assert not result.success
        assert "Invalid line range" in (result.result or "")
        assert "end_line (5)" in (result.result or "")
        assert "start_line (10)" in (result.result or "")
        assert (result.ui_summary or "").startswith("[red]")
