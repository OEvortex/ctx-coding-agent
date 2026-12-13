"""bash actions and agy-shaped output: status, list, send_input, kill."""

import asyncio
import time
from typing import Any, cast

import pytest
import pytest_asyncio
from ctx.code.jobs import REGISTRY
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


class TestOutputShape:
    @pytest.mark.asyncio
    async def test_a_successful_run_reads_like_agy(self):
        result = await BashTool().execute(BashParams(command="printf hello"))
        assert result.success
        assert (result.result or "").startswith("The command exited with code 0.\nOutput:\n")
        assert "hello" in (result.result or "")

    @pytest.mark.asyncio
    async def test_a_failure_carries_the_code(self):
        result = await BashTool().execute(BashParams(command="exit 4"))
        assert not result.success
        assert "exited with code 4" in (result.result or "")
        assert "Exit code 4" in (result.ui_summary or "")

    @pytest.mark.asyncio
    async def test_stderr_is_kept_but_not_separated(self):
        """One pty merges the streams, so both are kept and neither is tagged."""
        result = await BashTool().execute(BashParams(command="echo out; echo err >&2"))
        assert "out" in (result.result or "")
        assert "err" in (result.result or "")

    def test_long_output_is_cut_with_agy_marker(self):
        from ctx.code.tools.bash import _agy_body

        text = "\n".join(f"line{i}" for i in range(5000))
        body, cut = _agy_body(text)
        assert cut
        assert body.startswith("<truncated ")
        assert "line4999" in body


class TestActions:
    @pytest.mark.asyncio
    async def test_list_is_empty_before_anything_runs(self):
        result = await BashTool().execute(BashParams(action="list"))
        assert result.success
        assert "No running tasks." in (result.result or "")

    @pytest.mark.asyncio
    async def test_an_unknown_task_says_so_and_lists_the_known_ones(self):
        result = await BashTool().execute(BashParams(action="status", task_id="j9"))
        assert not result.success
        assert "No task" in (result.result or "")

    @pytest.mark.asyncio
    async def test_a_slow_run_becomes_a_task_with_a_log(self):
        result = await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        assert result.success
        assert "Task: j1" in (result.result or "")
        assert "Log:" in (result.result or "")

    @pytest.mark.asyncio
    async def test_status_reports_agy_shape(self):
        await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        result = await BashTool().execute(BashParams(action="status", task_id="j1"))
        text = result.result or ""
        assert text.startswith("Task: j1")
        assert "Status: RUNNING" in text
        assert "Log: " in text

    @pytest.mark.asyncio
    async def test_list_reports_the_running_task(self):
        await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        result = await BashTool().execute(BashParams(action="list"))
        assert "Task: j1" in (result.result or "")

    @pytest.mark.asyncio
    async def test_kill_uses_agy_wording_and_stops_it(self):
        await BashTool().execute(BashParams(command="sleep 30", wait_ms=100))
        result = await BashTool().execute(BashParams(action="kill", task_id="j1"))
        assert 'Task "j1" cancelled.' in (result.result or "")
        job = REGISTRY.get("j1")
        assert job is not None and job.status == "stopped"

    @pytest.mark.asyncio
    async def test_send_input_reaches_a_task_waiting_on_stdin(self):
        await BashTool().execute(BashParams(command="read answer; echo got:$answer", wait_ms=100))
        await asyncio.sleep(0.3)
        result = await BashTool().execute(
            BashParams(action="send_input", task_id="j1", command="yes")
        )
        assert result.success
        assert 'Input sent to task "j1".' in (result.result or "")
        await asyncio.sleep(0.3)
        read = await BashTool().execute(BashParams(action="status", task_id="j1"))
        assert "got:yes" in (read.result or "")

    @pytest.mark.asyncio
    async def test_send_input_needs_text(self):
        await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        result = await BashTool().execute(BashParams(action="send_input", task_id="j1"))
        assert not result.success
        assert "needs input" in (result.result or "")

    @pytest.mark.asyncio
    async def test_status_and_kill_actions(self):
        await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        status = await BashTool().execute(BashParams(action="status", task_id="j1"))
        assert "Task: j1" in (status.result or "")
        killed = await BashTool().execute(BashParams(action="kill", task_id="j1"))
        assert "cancelled" in (killed.result or "")

    @pytest.mark.asyncio
    async def test_status_without_task_id_reads_the_latest_running(self):
        await BashTool().execute(BashParams(command="sleep 5", wait_ms=100))
        result = await BashTool().execute(BashParams(action="status"))
        assert (result.result or "").startswith("Task: j1")
        assert "Status: RUNNING" in (result.result or "")

    @pytest.mark.asyncio
    async def test_kill_without_task_id_stops_the_latest_running(self):
        await BashTool().execute(BashParams(command="sleep 30", wait_ms=100))
        result = await BashTool().execute(BashParams(action="kill"))
        assert 'Task "j1" cancelled.' in (result.result or "")
        job = REGISTRY.get("j1")
        assert job is not None
        assert job.status == "stopped"

    @pytest.mark.asyncio
    async def test_status_without_a_running_task_says_to_pass_an_id(self):
        # A finished job stays in the registry, but it is not the latest *running*.
        await BashTool().execute(BashParams(command="echo quick", wait_ms=5000))
        result = await BashTool().execute(BashParams(action="status"))
        assert not result.success
        assert "No running task" in (result.result or "")

    @pytest.mark.asyncio
    async def test_an_unknown_action_is_refused(self):
        result = await BashTool().execute(BashParams(action="explode"))
        assert not result.success
        assert "Unknown action" in (result.result or "")


class TestPromotion:
    @pytest.mark.asyncio
    async def test_a_command_that_outlives_the_wait_becomes_a_task(self):
        started = time.monotonic()
        result = await BashTool().execute(BashParams(command="sleep 30", wait_ms=600))
        assert time.monotonic() - started < 5
        assert result.success
        assert "still running after 1s" in (result.result or "")
        assert "Task: j1" in (result.result or "")
        assert result.ui_data == {"background_task_id": "j1"}
        # Auto-backgrounded, not timed out/killed: the job is still running.
        job = REGISTRY.get("j1")
        assert job is not None and job.status == "running"

    @pytest.mark.asyncio
    async def test_a_command_that_finishes_inside_the_wait_reads_like_a_run(self):
        result = await BashTool().execute(BashParams(command="echo quick", wait_ms=5000))
        assert result.success
        assert (result.result or "").startswith("The command exited with code 0.")
        assert "quick" in (result.result or "")

    @pytest.mark.asyncio
    async def test_a_failure_inside_the_wait_keeps_the_code(self):
        result = await BashTool().execute(BashParams(command="exit 9", wait_ms=5000))
        assert not result.success
        assert "exited with code 9" in (result.result or "")


class TestNotices:
    @pytest.mark.asyncio
    async def test_a_finished_task_can_be_collected_for_resume(self, monkeypatch):
        import ctx.code.app as app_module

        monkeypatch.setattr(app_module, "asyncio", asyncio)
        app_class = app_module.VxApp
        await BashTool().execute(BashParams(command="sleep 0.1; echo done-now", wait_ms=50))
        await asyncio.sleep(0.5)
        app = object.__new__(app_class)
        app._events = asyncio.Queue()
        app._waiting_for_jobs = True
        app._waiting_job_ids = {"j1"}
        app._input_woken_job_ids = set()
        app._is_running = False
        app._exiting = False
        resumed = []
        app._enqueue_or_run = lambda prompt, images=None: resumed.append(prompt)
        app.viewport = cast(Any, type("Viewport", (), {"touch": lambda self: None})())

        app._drain_events()

        assert len(resumed) == 1
        assert "Task j1: COMPLETED" in resumed[0]
        assert "done-now" in resumed[0]
        assert REGISTRY.get("j1") is None

    @pytest.mark.asyncio
    async def test_resume_waits_for_every_background_task(self, monkeypatch):
        import ctx.code.app as app_module

        monkeypatch.setattr(app_module, "asyncio", asyncio)
        app_class = app_module.VxApp
        await BashTool().execute(BashParams(command="sleep 0.1; echo first", wait_ms=50))
        await BashTool().execute(BashParams(command="sleep 0.5; echo second", wait_ms=50))
        await asyncio.sleep(0.25)
        first = REGISTRY.get("j1")
        second = REGISTRY.get("j2")
        assert first is not None and first.status == "done"
        assert second is not None and second.status == "running"
        app = object.__new__(app_class)
        app._events = asyncio.Queue()
        app._waiting_for_jobs = True
        app._waiting_job_ids = {"j1", "j2"}
        app._input_woken_job_ids = set()
        app._is_running = False
        app._exiting = False
        resumed = []
        app._enqueue_or_run = lambda prompt, images=None: resumed.append(prompt)
        app.viewport = cast(Any, type("Viewport", (), {"touch": lambda self: None})())

        app._drain_events()
        assert resumed == []

        await asyncio.sleep(0.4)
        app._drain_events()
        assert len(resumed) == 1
        assert "first" in resumed[0] and "second" in resumed[0]

    @pytest.mark.asyncio
    async def test_waiting_task_input_wakes_agent_once(self, monkeypatch):
        import ctx.code.app as app_module

        monkeypatch.setattr(app_module, "asyncio", asyncio)
        app_class = app_module.VxApp
        await BashTool().execute(
            BashParams(command="printf 'Password: '; read answer", wait_ms=50)
        )
        await asyncio.sleep(0.2)
        app = object.__new__(app_class)
        app._events = asyncio.Queue()
        app._waiting_for_jobs = True
        app._waiting_job_ids = {"j1"}
        app._input_woken_job_ids = set()
        app._is_running = False
        app._exiting = False
        resumed = []
        app._enqueue_or_run = lambda prompt, images=None: resumed.append(prompt)
        app.viewport = cast(Any, type("Viewport", (), {"touch": lambda self: None})())

        app._drain_events()
        app._drain_events()

        assert len(resumed) == 1
        assert "waiting for input: Password:" in resumed[0]

    def test_completed_job_prompt_summarizes_task_output(self):
        from ctx.code.app import _completed_job_prompt
        from ctx.code.jobs import Job

        job = Job(
            id="j4", command="make test", proc=None, group=None, status="failed", exit_code=2
        )
        job.write("out", "assertion failed\n")
        prompt = _completed_job_prompt([job])
        assert "Task j4: FAILED (exit 2)" in prompt
        assert "make test" in prompt
        assert "assertion failed" in prompt
