"""A foreground ``bash`` run as a row on the shell page: live, finished, and prunable."""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from ctx.code.jobs import REGISTRY
from ctx.code.live import FOREGROUND_OWNER, KEEP_FOREGROUND
from ctx.code.notifications import NOTICES
from ctx.code.tools.bash import BashParams, BashTool


@pytest_asyncio.fixture(autouse=True)
async def clean_state():
    NOTICES.clear()
    REGISTRY.jobs.clear()
    REGISTRY._next = 0
    yield
    await REGISTRY.kill_all()
    REGISTRY.jobs.clear()
    REGISTRY._next = 0
    NOTICES.clear()


def foreground_jobs():
    return [job for job in REGISTRY.all() if job.owner == FOREGROUND_OWNER]


class TestTheRow:
    @pytest.mark.asyncio
    async def test_a_foreground_run_leaves_a_finished_row_with_its_output(self):
        result = await BashTool().execute(BashParams(command="echo hi", wait_ms=0))
        assert result.success
        rows = foreground_jobs()
        assert len(rows) == 1
        job = rows[0]
        assert job.owner == "bash"
        assert job.proc is None
        assert job.command == "echo hi"
        assert job.status == "done"
        assert job.exit_code == 0
        assert "hi" in job.tail(20)
        assert job.ended is not None
        assert job.drained.is_set()
        assert job.settled.is_set()

    @pytest.mark.asyncio
    async def test_the_commentary_names_the_row_when_it_is_given(self):
        await BashTool().execute(BashParams(command="echo hi", commentary="say hi", wait_ms=0))
        assert foreground_jobs()[0].command == "say hi"

    @pytest.mark.asyncio
    async def test_a_failure_shows_its_exit_code(self):
        result = await BashTool().execute(BashParams(command="exit 4", wait_ms=0))
        assert not result.success
        job = foreground_jobs()[0]
        assert job.status == "failed"
        assert job.exit_code == 4

    @pytest.mark.asyncio
    async def test_the_real_on_output_still_fires_while_the_row_gets_the_lines(self):
        seen: list[str] = []
        await BashTool().execute(
            BashParams(command="echo streamed", wait_ms=0), on_output=seen.append
        )
        assert any("streamed" in text for text in seen)
        assert "streamed" in foreground_jobs()[0].tail(20)

    @pytest.mark.asyncio
    async def test_a_run_that_never_starts_leaves_no_row_claiming_work(self):
        result = await BashTool().execute(BashParams(command="   ", wait_ms=0))
        assert not result.success
        assert foreground_jobs() == []

    @pytest.mark.asyncio
    async def test_the_fresh_process_path_publishes_the_row_too(self, monkeypatch):
        monkeypatch.setenv("CTX_BASH_PERSISTENT", "0")
        seen: list[str] = []
        result = await BashTool().execute(
            BashParams(command="echo fresh", wait_ms=0), on_output=seen.append
        )
        assert result.success
        job = foreground_jobs()[0]
        assert job.status == "done"
        assert job.exit_code == 0
        assert "fresh" in job.tail(20)
        assert any("fresh" in text for text in seen)

    @pytest.mark.asyncio
    async def test_the_fresh_process_path_marks_a_failure(self, monkeypatch):
        monkeypatch.setenv("CTX_BASH_PERSISTENT", "0")
        await BashTool().execute(BashParams(command="exit 7", wait_ms=0))
        job = foreground_jobs()[0]
        assert job.status == "failed"
        assert job.exit_code == 7


class TestThePage:
    @pytest.mark.asyncio
    async def test_the_snapshot_carries_the_foreground_row(self):
        from ctx.code.tui.shell import snapshot_from_registry

        await BashTool().execute(BashParams(command="echo visible", wait_ms=0))
        job = foreground_jobs()[0]
        row = snapshot_from_registry().job(job.id)
        assert row is not None
        assert row.owner == "bash"
        assert row.status == "done"
        assert row.state_word() == "exited 0"
        assert "visible" in row.lines

    @pytest.mark.asyncio
    async def test_the_board_shows_the_row_and_opens_its_output(self):
        from ctx.code.tui import panels
        from ctx.code.tui.shell import ShellBoard, snapshot_from_registry
        from ctx.term import ansi

        await BashTool().execute(BashParams(command="echo board-visible", wait_ms=0))
        job = foreground_jobs()[0]
        board = ShellBoard(view=snapshot_from_registry())
        page = "\n".join(ansi.strip_ansi(row) for row in board.render(100, 30))
        assert job.id in page
        assert "echo board-visible" in page
        # Enter hands the host the id the drawer opens, and its output is there.
        assert board.key("enter") == f"open:{job.id}"
        drawer = "\n".join(
            ansi.strip_ansi(row) for row in panels.TerminalPanel(job=job).rows(80, 12)
        )
        assert "board-visible" in drawer

    @pytest.mark.asyncio
    async def test_the_row_is_running_while_the_command_runs(self):
        from ctx.code.tui.shell import snapshot_from_registry

        task = asyncio.create_task(BashTool().execute(BashParams(command="sleep 3", wait_ms=0)))
        for _ in range(500):
            if foreground_jobs():
                break
            await asyncio.sleep(0.01)
        job = foreground_jobs()[0]
        row = snapshot_from_registry().job(job.id)
        assert row is not None
        assert row.status == "running"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestNoticesAndTasks:
    @pytest.mark.asyncio
    async def test_a_foreground_row_posts_no_notices(self):
        await BashTool().execute(BashParams(command="echo quiet", wait_ms=0))
        assert NOTICES.peek() == []

    @pytest.mark.asyncio
    async def test_a_prompt_in_a_foreground_run_is_not_a_notice(self):
        await BashTool().execute(BashParams(command="printf 'Password: '; exit 1", wait_ms=0))
        assert NOTICES.peek() == []
        assert foreground_jobs()[0].asked_for_input is None

    @pytest.mark.asyncio
    async def test_a_finished_foreground_row_is_not_a_task_the_model_lists(self):
        await BashTool().execute(BashParams(command="echo quick", wait_ms=0))
        listed = await BashTool().execute(BashParams(action="list"))
        assert "No running tasks." in (listed.result or "")
        status = await BashTool().execute(BashParams(action="status"))
        assert not status.success
        assert "No running task" in (status.result or "")

    @pytest.mark.asyncio
    async def test_a_running_foreground_row_does_not_shadow_the_latest_background_task(self):
        background = await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        assert background.success
        task = asyncio.create_task(BashTool().execute(BashParams(command="sleep 3", wait_ms=0)))
        for _ in range(500):
            if any(job.status == "running" for job in foreground_jobs()):
                break
            await asyncio.sleep(0.01)
        status = await BashTool().execute(BashParams(action="status"))
        assert "Status: RUNNING" in (status.result or "")
        assert "Task: j1" in (status.result or "")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestStopping:
    @pytest.mark.asyncio
    async def test_kill_from_the_page_aborts_the_run_through_its_cancel_event(self):
        cancel = asyncio.Event()
        task = asyncio.create_task(
            BashTool().execute(BashParams(command="sleep 5", wait_ms=0), cancel_event=cancel)
        )
        for _ in range(500):
            if foreground_jobs():
                break
            await asyncio.sleep(0.01)
        job = foreground_jobs()[0]
        await REGISTRY.kill(job)
        assert cancel.is_set()
        assert job.status == "stopped"
        result = await asyncio.wait_for(task, 5)
        assert not result.success
        assert "aborted" in (result.result or "").lower()

    @pytest.mark.asyncio
    async def test_kill_without_a_cancel_event_degrades_harmlessly(self):
        from ctx.code.live import ForegroundRun

        run = ForegroundRun("sleep 5")
        await REGISTRY.kill(run.job)
        assert run.job.status == "stopped"
        assert run.job.stop_hook is None


class TestAQuickRunWithTheDefaultWait:
    @pytest.mark.asyncio
    async def test_a_command_that_finishes_inside_the_wait_leaves_a_done_row(self):
        from ctx.code.tui.shell import snapshot_from_registry

        result = await BashTool().execute(BashParams(command="echo quick", wait_ms=100))
        assert result.success
        rows = foreground_jobs()
        assert len(rows) == 1
        job = rows[0]
        assert job.owner == "bash"
        assert job.transient
        assert job.status == "done"
        assert job.exit_code == 0
        assert "quick" in job.tail(20)
        row = snapshot_from_registry().job(job.id)
        assert row is not None
        assert row.owner == "bash"
        assert row.status == "done"
        assert any("quick" in line for line in row.lines)

    @pytest.mark.asyncio
    async def test_a_failing_quick_command_shows_its_exit_code(self):
        result = await BashTool().execute(BashParams(command="exit 4", wait_ms=100))
        assert not result.success
        job = foreground_jobs()[0]
        assert job.transient
        assert job.status == "failed"
        assert job.exit_code == 4

    @pytest.mark.asyncio
    async def test_the_finished_row_is_not_a_task_and_posts_no_notice(self):
        await BashTool().execute(BashParams(command="echo quiet", wait_ms=100))
        assert NOTICES.peek() == []
        listed = await BashTool().execute(BashParams(action="list"))
        assert "No running tasks." in (listed.result or "")
        assert foreground_jobs()[0].id not in (listed.result or "")

    @pytest.mark.asyncio
    async def test_a_command_that_outlives_the_wait_stays_a_background_task(self):
        result = await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        assert result.success
        assert result.ui_data == {"background_task_id": "j1"}
        job = REGISTRY.get("j1")
        assert job is not None
        assert not job.transient
        assert job.owner == ""
        status = await BashTool().execute(BashParams(action="status", task_id="j1"))
        assert status.success
        assert "Status: RUNNING" in (status.result or "")
        listed = await BashTool().execute(BashParams(action="list"))
        assert "Task: j1" in (listed.result or "")


class TestPruning:
    @pytest.mark.asyncio
    async def test_finished_foreground_rows_are_bounded(self):
        for _ in range(KEEP_FOREGROUND + 4):
            await BashTool().execute(BashParams(command="true", wait_ms=0))
        assert len(foreground_jobs()) == KEEP_FOREGROUND

    @pytest.mark.asyncio
    async def test_pruning_keeps_the_row_that_just_finished(self):
        for index in range(KEEP_FOREGROUND + 2):
            await BashTool().execute(BashParams(command=f"echo row-{index}", wait_ms=0))
        ids = {job.id for job in foreground_jobs()}
        assert REGISTRY.get(sorted(ids)[-1]) is not None
        assert any("row-" in line for job in foreground_jobs() for line in job.tail(5))

    @pytest.mark.asyncio
    async def test_pruning_leaves_background_jobs_alone(self):
        background = await BashTool().execute(BashParams(command="sleep 10", wait_ms=100))
        assert background.success
        for _ in range(KEEP_FOREGROUND + 3):
            await BashTool().execute(BashParams(command="true", wait_ms=0))
        assert any(job.owner == "" for job in REGISTRY.all())
