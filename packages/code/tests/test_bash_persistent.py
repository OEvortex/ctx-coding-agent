"""Bash tool foreground runs share one persistent shell (wait_ms=0)."""

import os

import pytest
import pytest_asyncio
from ctx.code.tools.bash import BashParams, BashTool


@pytest_asyncio.fixture
async def tool():
    bash_tool = BashTool()
    yield bash_tool
    await bash_tool.aclose()


class TestPersistentForeground:
    @pytest.mark.asyncio
    async def test_export_persists_between_calls(self, tool: BashTool):
        first = await tool.execute(BashParams(command="export CTX_TOOL_MARKER=kept42", wait_ms=0))
        assert first.success
        second = await tool.execute(
            BashParams(command='printf "%s" "$CTX_TOOL_MARKER"', wait_ms=0)
        )
        assert second.success
        assert "kept42" in (second.result or "")

    @pytest.mark.asyncio
    async def test_a_plain_cd_persists_between_calls(self, tool: BashTool, tmp_path):
        moved = await tool.execute(BashParams(command=f"cd {tmp_path}", wait_ms=0))
        assert moved.success
        here = await tool.execute(BashParams(command="pwd", wait_ms=0))
        assert here.success
        assert os.path.realpath(str(tmp_path)) in (here.result or "")

    @pytest.mark.asyncio
    async def test_an_explicit_cwd_still_wins(self, tool: BashTool, tmp_path):
        result = await tool.execute(BashParams(command="pwd", wait_ms=0, cwd=str(tmp_path)))
        assert result.success
        assert os.path.realpath(str(tmp_path)) in (result.result or "")

    @pytest.mark.asyncio
    async def test_stderr_exit_code_and_output_shape_match_fresh_runs(self, tool: BashTool):
        ok = await tool.execute(BashParams(command="printf out; printf err >&2", wait_ms=0))
        assert ok.success
        assert "out" in (ok.result or "")
        assert "[stderr]" in (ok.result or "")
        assert "err" in (ok.result or "")

        bad = await tool.execute(BashParams(command="exit 7", wait_ms=0))
        assert not bad.success
        assert "7" in (bad.ui_summary or "")

        # ``exit`` ended that shell; the tool respawns and keeps working.
        back = await tool.execute(BashParams(command="printf back", wait_ms=0))
        assert back.success
        assert "back" in (back.result or "")

    @pytest.mark.asyncio
    async def test_a_background_job_inherits_the_shells_env_and_cwd(
        self, tool: BashTool, tmp_path
    ):
        moved = await tool.execute(
            BashParams(command=f"export CTX_JOB_MARK=bg42; cd {tmp_path}", wait_ms=0)
        )
        assert moved.success
        result = await tool.execute(
            BashParams(command='printf "%s|%s" "$CTX_JOB_MARK" "$PWD"', wait_ms=200)
        )
        assert result.success
        assert "bg42" in (result.result or "")
        assert os.path.realpath(str(tmp_path)) in (result.result or "")

    @pytest.mark.asyncio
    async def test_persistent_can_be_disabled(self, tool: BashTool, monkeypatch):
        monkeypatch.setenv("CTX_BASH_PERSISTENT", "0")
        await tool.execute(BashParams(command="export CTX_TOOL_MARKER=freshonly", wait_ms=0))
        second = await tool.execute(
            BashParams(command='printf "%s" "$CTX_TOOL_MARKER"', wait_ms=0)
        )
        assert "freshonly" not in (second.result or "")
